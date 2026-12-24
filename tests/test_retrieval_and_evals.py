import asyncio
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.api.retrieval import search_workspace_chunks_with_meta
from app.graphs.rag_graph import track_and_save_node
from app.services.evaluator import evaluate_faithfulness, evaluate_fact_recall
from evals.run_eval import InMemoryHybridCorpus, DEFAULT_DATASET


def test_hybrid_search_falls_back_gracefully_to_vector_rpc():
    mock_sb = MagicMock()

    def fake_rpc(name, _params):
        m = MagicMock()
        if name == "match_chunks_hybrid":
            raise RuntimeError("function match_chunks_hybrid does not exist")
        m.execute.return_value.data = [
            {
                "id": "c1",
                "document_id": "d1",
                "content": "DocuMind stores 384-dim embeddings in Supabase pgvector with HNSW cosine distance.",
                "source_page": 2,
                "source_label": "Page 2",
                "similarity": 0.79,
            },
            {
                "id": "c2",
                "document_id": "d1",
                "content": "Weather forecast predicts sunny skies tomorrow afternoon.",
                "source_page": 9,
                "source_label": "Page 9",
                "similarity": 0.30,
            },
        ]
        return m

    mock_sb.rpc.side_effect = fake_rpc
    mock_sb.table.return_value.select.return_value.eq.return_value.in_.return_value.execute.return_value.data = [
        {"id": "d1", "title": "Architecture.pdf"}
    ]

    with patch("app.api.retrieval.get_admin_client", return_value=mock_sb):
        chunks, meta = search_workspace_chunks_with_meta(
            workspace_id="ws-alpha",
            query="pgvector HNSW cosine distance",
            match_count=2,
            use_reranker=True,
        )

    assert meta["retrieval_mode"] == "vector"
    assert len(chunks) == 2
    assert chunks[0]["id"] == "c1"
    assert chunks[0]["source_label"] == "Page 2"


def test_track_and_save_persists_only_filtered_citations_and_ui_payload():
    mock_sb = MagicMock()
    mock_sb.table.return_value.select.return_value.eq.return_value.eq.return_value.single.return_value.execute.return_value.data = {
        "title": "Existing Dossier"
    }

    with patch("app.graphs.rag_graph.get_admin_client", return_value=mock_sb):
        track_and_save_node(
            {
                "chat_id": "chat-1",
                "workspace_id": "ws-alpha",
                "query": "Explain HNSW",
                "response_text": "HNSW enables fast ANN search [1].",
                "retrieved_chunk_ids": ["c1", "c2-noise"],
                "filtered_chunks": [{"id": "c1"}],
                "crag_status": {"grade": "relevant", "retrieval_mode": "hybrid", "reranked": True},
                "follow_up_questions": ["Q1?", "Q2?"],
                "a2ui_payload": None,
                "prompt_tokens": 120,
                "completion_tokens": 45,
            }
        )

    inserted_msg = mock_sb.table.return_value.insert.call_args_list[0][0][0]
    assert inserted_msg["retrieved_chunk_ids"] == ["c1"]
    assert inserted_msg["ui_payload"]["crag_status"]["retrieval_mode"] == "hybrid"
    assert inserted_msg["ui_payload"]["follow_up_questions"] == ["Q1?", "Q2?"]


def test_strict_evaluator_returns_none_on_judge_error():
    class FailingLLM:
        def with_structured_output(self, _schema):
            raise RuntimeError("schema unsupported")

        async def ainvoke(self, _messages):
            raise RuntimeError("429 quota exceeded")

    with patch("app.services.evaluator.get_eval_llm", return_value=FailingLLM()):
        res = asyncio.run(evaluate_faithfulness("q", ["ctx"], "ans"))

    assert res["score"] is None
    assert "quota exceeded" in (res["error"] or "")
    assert evaluate_fact_recall(["pgvector", "HNSW"], "DocuMind uses pgvector with HNSW.") == 1.0


def test_e2e_hybrid_reranked_corpus_recall_at_5():
    dataset = json.loads(Path(DEFAULT_DATASET).read_text(encoding="utf-8"))
    corpus = InMemoryHybridCorpus(dataset)
    relevant_cases = [
        d for d in dataset if d.get("expected_crag_action") != "fallback" and d.get("context_documents")
    ]
    hits = 0
    for tc in relevant_cases:
        top5 = corpus.retrieve(tc["question"], top_k=5, candidate_k=15, use_reranker=True)
        if any(c["document_id"] == tc["id"] for c in top5):
            hits += 1

    recall = hits / len(relevant_cases)
    assert recall >= 0.90, f"Expected Recall@5 >= 0.90, got {recall:.3f}"
