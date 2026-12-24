import re
import sys
import json
import math
import time
import argparse
import asyncio
from pathlib import Path
from typing import Dict, Any, List, Optional

# Ensure parent directory is in sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.config import settings
from app.services.chunker import chunk_sections
from app.services.embeddings import generate_embeddings, generate_embedding
from app.services.reranker import rerank_chunks
from evals.dataset_registry import (
    CORE_DATASET_PATH,
    SUITE_REGISTRY,
    list_datasets,
    load_dataset,
)
from app.graphs.rag_graph import (
    rewrite_query_node,
    grade_documents_node,
    transform_query_node,
    decide_to_generate,
    format_context_node,
    generate_node,
)
from app.services.evaluator import (
    evaluate_rag_triad,
    evaluate_fact_recall,
)

REPORTS_DIR = Path(__file__).resolve().parent / "reports"
DEFAULT_DATASET = CORE_DATASET_PATH


def _cosine_similarity(a: List[float], b: List[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _tokenize(text: str) -> List[str]:
    return re.findall(r"[a-zA-Z0-9]{2,}", text.lower())


class InMemoryHybridCorpus:
    """
    Mirrors DocuMind's production ingestion + hybrid retrieval (dense cosine + BM25 RRF)
    + cross-encoder reranking over the full benchmark dataset so evals test real retrieval,
    not mocked oracle chunks.
    """

    def __init__(self, dataset: List[Dict[str, Any]]):
        self.chunks: List[Dict[str, Any]] = []
        self.doc_freq: Dict[str, int] = {}
        self.avg_doc_len: float = 1.0

        all_sections: List[Dict[str, Any]] = []
        for item in dataset:
            tc_id = str(item.get("id", "unknown"))
            category = str(item.get("category", "document"))
            for idx, doc_text in enumerate(item.get("context_documents", []), 1):
                if not str(doc_text).strip():
                    continue
                all_sections.append(
                    {
                        "text": str(doc_text),
                        "source_page": idx,
                        "source_label": f"{tc_id} · Passage {idx}",
                        "tc_id": tc_id,
                        "category": category,
                    }
                )
            # Index explicit hard-negative distractors under distinct IDs so retrieval must beat decoys
            for d_idx, dist_text in enumerate(item.get("distractor_documents", []), 1):
                if not str(dist_text).strip():
                    continue
                all_sections.append(
                    {
                        "text": str(dist_text),
                        "source_page": d_idx,
                        "source_label": f"{tc_id} · Distractor {d_idx}",
                        "tc_id": f"{tc_id}-distractor-{d_idx}",
                        "category": f"{category}_distractor",
                    }
                )

        # Chunk using real production chunk_sections
        chunk_counter = 0
        for sec in all_sections:
            split_chunks = chunk_sections(
                [sec],
                chunk_size=settings.CHUNK_SIZE,
                chunk_overlap=settings.CHUNK_OVERLAP,
            )
            for sc in split_chunks:
                tokens = _tokenize(sc["content"])
                self.chunks.append(
                    {
                        "id": f"corpus-{chunk_counter}",
                        "document_id": sec["tc_id"],
                        "document_title": f"{sec['category']} ({sec['tc_id']})",
                        "content": sc["content"],
                        "source_page": sc.get("source_page"),
                        "source_label": sc.get("source_label"),
                        "tokens": tokens,
                    }
                )
                for term in set(tokens):
                    self.doc_freq[term] = self.doc_freq.get(term, 0) + 1
                chunk_counter += 1

        if self.chunks:
            self.avg_doc_len = sum(len(c["tokens"]) for c in self.chunks) / len(self.chunks)
            embeddings = generate_embeddings([c["content"] for c in self.chunks])
            for chunk, emb in zip(self.chunks, embeddings):
                chunk["embedding"] = emb

    def _bm25_score(self, query_tokens: List[str], chunk_tokens: List[str], k1: float = 1.5, b: float = 0.75) -> float:
        if not query_tokens or not chunk_tokens:
            return 0.0
        n_docs = len(self.chunks)
        doc_len = len(chunk_tokens)
        tf_map: Dict[str, int] = {}
        for t in chunk_tokens:
            tf_map[t] = tf_map.get(t, 0) + 1

        score = 0.0
        for term in set(query_tokens):
            tf = tf_map.get(term, 0)
            if tf == 0:
                continue
            df = self.doc_freq.get(term, 0)
            idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
            denom = tf + k1 * (1.0 - b + b * (doc_len / max(self.avg_doc_len, 1.0)))
            score += idf * ((tf * (k1 + 1.0)) / denom)
        return score

    def retrieve(
        self,
        query: str,
        match_threshold: float = 0.15,
        top_k: int = 5,
        candidate_k: int = 15,
        use_reranker: bool = True,
    ) -> List[Dict[str, Any]]:
        if not self.chunks or not query.strip():
            return []

        q_emb = generate_embedding(query)
        q_tokens = _tokenize(query)

        # Dense semantic ranking
        sem_scored = []
        for idx, c in enumerate(self.chunks):
            sim = _cosine_similarity(q_emb, c["embedding"])
            if sim > match_threshold:
                sem_scored.append((idx, sim))
        sem_scored.sort(key=lambda x: x[1], reverse=True)
        sem_rank_map = {idx: rank for rank, (idx, _) in enumerate(sem_scored[: max(candidate_k * 2, 20)], 1)}
        sim_map = {idx: sim for idx, sim in sem_scored}

        # BM25 lexical ranking
        bm25_scored = []
        for idx, c in enumerate(self.chunks):
            b_score = self._bm25_score(q_tokens, c["tokens"])
            if b_score > 0:
                bm25_scored.append((idx, b_score))
        bm25_scored.sort(key=lambda x: x[1], reverse=True)
        bm25_rank_map = {idx: rank for rank, (idx, _) in enumerate(bm25_scored[: max(candidate_k * 2, 20)], 1)}

        # Reciprocal Rank Fusion (RRF)
        rrf_k = 60
        candidate_indices = set(sem_rank_map.keys()) | set(bm25_rank_map.keys())
        fused = []
        for idx in candidate_indices:
            rrf = (1.0 / (rrf_k + sem_rank_map[idx]) if idx in sem_rank_map else 0.0) + (
                1.0 / (rrf_k + bm25_rank_map[idx]) if idx in bm25_rank_map else 0.0
            )
            c = self.chunks[idx]
            fused.append(
                {
                    "id": c["id"],
                    "document_id": c["document_id"],
                    "document_title": c["document_title"],
                    "content": c["content"],
                    "source_page": c["source_page"],
                    "source_label": c["source_label"],
                    "similarity": round(sim_map.get(idx, 0.0), 4),
                    "rrf_score": round(rrf, 5),
                    "retrieval_mode": "hybrid",
                }
            )

        fused.sort(key=lambda x: (x["rrf_score"], x["similarity"]), reverse=True)
        top_candidates = fused[:candidate_k]

        return rerank_chunks(query, top_candidates, top_k=top_k, enabled=use_reranker)


def _mean_valid(values: List[Optional[float]]) -> float:
    valid = [v for v in values if v is not None]
    if not valid:
        return 0.0
    return sum(valid) / len(valid)


async def evaluate_single_sample(
    item: Dict[str, Any],
    corpus: Optional[InMemoryHybridCorpus] = None,
) -> Dict[str, Any]:
    """
    Runs a single golden benchmark test case through the CRAG pipeline and scores it.
    When `corpus` is provided (e2e mode), executes real hybrid retrieval + reranking
    across the entire multi-document benchmark corpus instead of injecting oracle chunks.
    """
    start_time = time.perf_counter()
    tc_id = str(item.get("id", "unknown"))
    question = item["question"]
    history = item.get("chat_history", [])
    gold_docs = item.get("context_documents", [])
    expected_crag = item.get("expected_crag_action", "relevant")
    ground_truth = item.get("ground_truth_answer", "")
    key_facts = item.get("key_facts", [])

    state: Dict[str, Any] = {
        "query": question,
        "chat_history": history,
        "rewrite_count": 0,
        "workspace_id": "eval-workspace",
        "chat_id": "eval-chat",
        "retrieval_mode": "hybrid" if corpus is not None else "oracle",
        "reranked": bool(corpus is not None and settings.ENABLE_RERANKER),
    }

    # 1. Conversational Query Rewriting
    state.update(rewrite_query_node(state))

    # 2. Retrieve (real hybrid + rerank in e2e mode; oracle chunks in oracle mode)
    def _do_retrieve(search_q: str) -> List[Dict[str, Any]]:
        if corpus is not None:
            return corpus.retrieve(
                search_q,
                match_threshold=0.15,
                top_k=settings.RETRIEVAL_FINAL_K,
                candidate_k=settings.RETRIEVAL_CANDIDATE_K,
                use_reranker=settings.ENABLE_RERANKER,
            )
        return [
            {
                "id": f"oracle-{i}",
                "document_id": tc_id,
                "document_title": f"{item.get('category', 'doc')} ({tc_id})",
                "content": doc,
                "similarity": 0.88,
            }
            for i, doc in enumerate(gold_docs)
        ]

    state["retrieved_chunks"] = _do_retrieve(state.get("search_query", question))

    # 3. Grade Retrieval (CRAG) + optional transform_query retry loop
    state.update(grade_documents_node(state))
    if decide_to_generate(state) == "transform_query":
        state.update(transform_query_node(state))
        state["retrieved_chunks"] = _do_retrieve(state.get("search_query", question))
        state.update(grade_documents_node(state))

    actual_grade = state.get("retrieval_grade", "relevant")
    used_chunks = state.get("filtered_chunks") if state.get("filtered_chunks") is not None else state.get("retrieved_chunks", [])
    used_contexts = [str(c.get("content", "")) for c in used_chunks]

    # Compute Retrieval Recall@k (did retrieval surface at least one passage from this test case?)
    if expected_crag == "fallback" or not gold_docs:
        retrieval_recall = 1.0
    else:
        retrieved_doc_ids = {str(c.get("document_id")) for c in state.get("retrieved_chunks", [])}
        retrieval_recall = 1.0 if tc_id in retrieved_doc_ids else 0.0

    # 4. Format Context & Generate Response
    state.update(format_context_node(state))
    state.update(generate_node(state))

    answer = state.get("response_text", "")
    latency_ms = round((time.perf_counter() - start_time) * 1000, 2)

    # 5. Strict LLM-as-a-Judge RAG Triad Evaluation (1 combined structured call)
    eval_context = used_contexts if used_contexts else gold_docs
    triad = await evaluate_rag_triad(question, eval_context, ground_truth, answer)
    faithfulness_res = triad["faithfulness"]
    relevance_res = triad["answer_relevance"]
    context_rel_res = triad["context_relevance"]
    if not used_contexts:
        context_rel_res = {"score": 0.0, "reasoning": "No context passages retained.", "error": None}
    fact_recall = evaluate_fact_recall(key_facts, answer)

    judge_errors = [
        err
        for err in (
            faithfulness_res.get("error"),
            relevance_res.get("error"),
            context_rel_res.get("error"),
        )
        if err
    ]

    crag_matched = (
        (expected_crag == "relevant" and actual_grade == "relevant")
        or (expected_crag == "rewrite" and (state.get("rewrite_count", 0) > 0 or state.get("search_query") != question))
        or (expected_crag == "fallback" and actual_grade == "not_relevant")
    )

    return {
        "id": tc_id,
        "suite": item.get("suite", "core"),
        "category": item.get("category"),
        "difficulty": item.get("difficulty", "medium"),
        "question": question,
        "search_query": state.get("search_query", question),
        "actual_answer": answer,
        "ground_truth": ground_truth,
        "crag_grade": actual_grade,
        "expected_crag": expected_crag,
        "crag_correct": crag_matched,
        "latency_ms": latency_ms,
        "judge_errors": judge_errors,
        "scores": {
            "faithfulness": faithfulness_res["score"],
            "answer_relevance": relevance_res["score"],
            "context_relevance": context_rel_res["score"],
            "fact_recall": fact_recall,
            "retrieval_recall": retrieval_recall,
        },
        "reasoning": {
            "faithfulness": faithfulness_res.get("reasoning", ""),
            "answer_relevance": relevance_res.get("reasoning", ""),
        },
    }


def _stratified_sample(dataset: List[Dict[str, Any]], sample_size: int) -> List[Dict[str, Any]]:
    """Selects cases round-robin across suites so partial runs cover every domain."""
    if sample_size >= len(dataset):
        return dataset

    buckets: Dict[str, List[Dict[str, Any]]] = {}
    for item in dataset:
        key = str(item.get("suite", "core"))
        buckets.setdefault(key, []).append(item)

    selected: List[Dict[str, Any]] = []
    suite_keys = list(buckets.keys())
    idx = 0
    while len(selected) < sample_size:
        added_any = False
        for key in suite_keys:
            if idx < len(buckets[key]) and len(selected) < sample_size:
                selected.append(buckets[key][idx])
                added_any = True
        if not added_any:
            break
        idx += 1
    return selected


async def run_evaluation(
    dataset_path: Optional[Path] = None,
    sample_size: Optional[int] = None,
    fail_under: float = 0.75,
    mode: str = "e2e",
    suite: str = "all",
):
    """Executes the evaluation suite across the selected benchmark dataset(s) and writes report."""
    print("\n========================================================")
    print(f"  DocuMind Production CI RAG Triad Evaluator ({mode.upper()} · SUITE: {suite.upper()})")
    print("========================================================")

    full_dataset = load_dataset(suite=suite, dataset_path=dataset_path)
    if dataset_path is not None:
        print(f"Dataset file: {dataset_path} ({len(full_dataset)} cases)")
    else:
        print(f"Suite: {suite} ({len(full_dataset)} validated benchmark cases)")

    corpus = InMemoryHybridCorpus(full_dataset) if mode == "e2e" else None
    if corpus is not None:
        print(f"Indexed {len(corpus.chunks)} real chunks across {len(full_dataset)} benchmark cases + hard distractors (chunk_size={settings.CHUNK_SIZE}, reranker={settings.ENABLE_RERANKER}).")

    data = _stratified_sample(full_dataset, sample_size) if (sample_size and sample_size < len(full_dataset)) else full_dataset
    print(f"Running evaluation on {len(data)} golden benchmark cases...\n")

    results: List[Dict[str, Any]] = []
    daily_quota_hit = False
    for idx, item in enumerate(data, 1):
        if daily_quota_hit:
            break
        print(f"[{idx}/{len(data)}] Evaluating '{item.get('id')}' ({item.get('category')})...", end="", flush=True)
        sample_eval = None
        for attempt in range(3):
            try:
                sample_eval = await evaluate_single_sample(item, corpus=corpus)
                if any("PerDay" in str(e) for e in sample_eval.get("judge_errors", [])):
                    daily_quota_hit = True
                break
            except Exception as e:
                err_str = str(e)
                if "PerDay" in err_str:
                    print(" [Daily free-tier quota reached — stopping cleanly]")
                    daily_quota_hit = True
                    break
                if ("429" in err_str or "RESOURCE_EXHAUSTED" in err_str) and attempt < 2:
                    delay_match = re.search(r"retryDelay': '(\d+)s'", err_str) or re.search(r"retry in ([\d\.]+)s", err_str)
                    wait_sec = float(delay_match.group(1)) if delay_match else (12 * (attempt + 1))
                    if wait_sec > 65:
                        print(f" [Long quota wait ({int(wait_sec)}s) — stopping cleanly]")
                        daily_quota_hit = True
                        break
                    print(f" [RPM limit, waiting {int(wait_sec)+1}s...]", end="", flush=True)
                    await asyncio.sleep(wait_sec + 1.5)
                else:
                    print(f" FAILED! {e}")
                    break

        if sample_eval:
            results.append(sample_eval)
            s = sample_eval["scores"]
            f_str = f"{s['faithfulness']:.2f}" if s["faithfulness"] is not None else "ERR"
            r_str = f"{s['answer_relevance']:.2f}" if s["answer_relevance"] is not None else "ERR"
            print(
                f" Done! Faithfulness: {f_str} | Relevance: {r_str} | Recall@k: {s['retrieval_recall']:.2f} | Latency: {sample_eval['latency_ms']}ms"
            )

        if not daily_quota_hit:
            await asyncio.sleep(2.0)

    total = len(results)
    if total == 0:
        print("No evaluation samples completed.")
        return 1

    avg_faithfulness = _mean_valid([r["scores"]["faithfulness"] for r in results])
    avg_relevance = _mean_valid([r["scores"]["answer_relevance"] for r in results])
    avg_context_rel = _mean_valid([r["scores"]["context_relevance"] for r in results])
    avg_fact_recall = _mean_valid([r["scores"]["fact_recall"] for r in results])
    avg_retrieval_recall = _mean_valid([r["scores"]["retrieval_recall"] for r in results])
    crag_accuracy = sum(1 for r in results if r["crag_correct"]) / total
    avg_latency = sum(r["latency_ms"] for r in results) / total
    judge_error_count = sum(len(r.get("judge_errors", [])) for r in results)

    composite_score = (avg_faithfulness + avg_relevance + avg_context_rel) / 3.0

    # Compute per-suite summary breakdown
    suite_breakdown: Dict[str, Dict[str, Any]] = {}
    for r in results:
        sk = str(r.get("suite", "core"))
        suite_breakdown.setdefault(sk, {"items": []})["items"].append(r)
    suite_summary: Dict[str, Dict[str, Any]] = {}
    for sk, entry in suite_breakdown.items():
        items = entry["items"]
        suite_summary[sk] = {
            "count": len(items),
            "avg_faithfulness": round(_mean_valid([i["scores"]["faithfulness"] for i in items]), 3),
            "avg_answer_relevance": round(_mean_valid([i["scores"]["answer_relevance"] for i in items]), 3),
            "avg_context_relevance": round(_mean_valid([i["scores"]["context_relevance"] for i in items]), 3),
            "avg_retrieval_recall": round(_mean_valid([i["scores"]["retrieval_recall"] for i in items]), 3),
            "crag_accuracy": round(sum(1 for i in items if i["crag_correct"]) / len(items), 3),
        }

    # Normalize None scores to 0.0 only in UI-facing display? Keep exact values + error count
    report = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
        "suite": suite if dataset_path is None else dataset_path.stem,
        "mode": mode,
        "sample_count": total,
        "corpus_chunks": len(corpus.chunks) if corpus is not None else 0,
        "judge_error_count": judge_error_count,
        "fail_under_threshold": fail_under,
        "passed": composite_score >= fail_under and judge_error_count == 0,
        "metrics": {
            "composite_score": round(composite_score, 3),
            "avg_faithfulness": round(avg_faithfulness, 3),
            "avg_answer_relevance": round(avg_relevance, 3),
            "avg_context_relevance": round(avg_context_rel, 3),
            "avg_fact_recall": round(avg_fact_recall, 3),
            "avg_retrieval_recall": round(avg_retrieval_recall, 3),
            "crag_accuracy": round(crag_accuracy, 3),
            "avg_latency_ms": round(avg_latency, 1),
        },
        "suite_breakdown": suite_summary,
        "results": results,
    }

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    report_file = REPORTS_DIR / "latest_eval.json"
    with open(report_file, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print("\n--------------------------------------------------------")
    print(f"  EVALUATION SUMMARY & CI METRICS ({mode.upper()})")
    print("--------------------------------------------------------")
    print(f"• Total Benchmark Tests : {total}")
    print(f"• Composite Quality     : {composite_score:.3f} (Threshold: {fail_under})")
    print(f"• Faithfulness (Grounded): {avg_faithfulness:.3f}")
    print(f"• Answer Relevance      : {avg_relevance:.3f}")
    print(f"• Context Relevance     : {avg_context_rel:.3f}")
    print(f"• Retrieval Recall@k    : {avg_retrieval_recall:.3f}")
    print(f"• Fact Recall           : {avg_fact_recall:.3f}")
    print(f"• CRAG Routing Accuracy : {crag_accuracy * 100:.1f}%")
    print(f"• Judge Errors          : {judge_error_count}")
    print(f"• Average Latency       : {avg_latency:.1f} ms")
    print("--------------------------------------------------------")
    print(f"Report saved to: {report_file}")

    if report["passed"]:
        print(f" Result: PASSED (Quality meets or exceeds {fail_under})")
        return 0
    print(f" Result: FAILED (Quality {composite_score:.3f}, Judge Errors: {judge_error_count})")
    return 1


def main():
    parser = argparse.ArgumentParser(description="DocuMind Multi-Suite Golden Benchmark & CI Evaluator")
    parser.add_argument(
        "--suite",
        choices=["all", *SUITE_REGISTRY.keys()],
        default="all",
        help="Named benchmark suite to run (default: all)",
    )
    parser.add_argument("--dataset", type=Path, default=None, help="Optional custom JSON dataset path (overrides --suite)")
    parser.add_argument("--sample-size", type=int, default=None, help="Limit number of test samples to run")
    parser.add_argument("--fail-under", type=float, default=0.75, help="Composite metric threshold to pass CI")
    parser.add_argument("--mode", choices=["e2e", "oracle"], default="e2e", help="e2e tests real hybrid retrieval + reranking; oracle injects gold context")
    parser.add_argument("--model", type=str, default=None, help="Override GEMINI_MODEL for this evaluation run")
    parser.add_argument("--list-suites", action="store_true", help="Print available benchmark suites and exit")
    args = parser.parse_args()

    if args.model:
        settings.GEMINI_MODEL = args.model

    if args.list_suites:
        for s in list_datasets():
            print(f"- {s['id']:12s} ({s['case_count']:3d} cases, {s['distractor_count']:2d} distractors): {s['name']}")
        sys.exit(0)

    exit_code = asyncio.run(
        run_evaluation(
            dataset_path=args.dataset,
            sample_size=args.sample_size,
            fail_under=args.fail_under,
            mode=args.mode,
            suite=args.suite,
        )
    )
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
