from evals.dataset_registry import SUITE_REGISTRY, list_datasets, load_dataset
from evals.run_eval import InMemoryHybridCorpus


def test_all_benchmark_suites_schema_valid_and_unique():
    suites = list_datasets()
    suite_map = {s["id"]: s for s in suites}

    assert "all" in suite_map
    for key in SUITE_REGISTRY:
        assert key in suite_map
        assert suite_map[key]["case_count"] >= 15

    all_cases = load_dataset(suite="all")
    assert len(all_cases) == 100
    assert suite_map["all"]["case_count"] == 100
    assert len({c["id"] for c in all_cases}) == 100
    # Verify hard-negative distractors are present across suites
    assert suite_map["all"]["distractor_count"] >= 10


def test_evals_datasets_requires_auth(client):
    assert client.get("/api/evals/datasets").status_code == 401


def test_evals_datasets_api_and_suite_validation(authed_client):
    resp = authed_client.get("/api/evals/datasets")
    assert resp.status_code == 200
    suites = resp.json()["suites"]
    assert len(suites) == len(SUITE_REGISTRY) + 1
    assert suites[0]["id"] == "all"
    assert suites[0]["case_count"] == 100

    # Invalid suite name rejected cleanly with 400
    bad = authed_client.post("/api/evals/trigger?suite=../../etc/passwd&sample_size=3")
    assert bad.status_code == 400


def test_full_100_case_mega_corpus_hybrid_rerank_recall_at_5():
    """
    Indexes ALL 100 cases AND all hard-negative distractors into one shared multi-domain
    haystack, then measures real Hybrid (dense + BM25 RRF) + Cross-Encoder Reranking Recall@5.
    """
    all_cases = load_dataset(suite="all")
    corpus = InMemoryHybridCorpus(all_cases)
    assert len(corpus.chunks) >= 120

    # Evaluate standalone relevant questions (excluding fallback & pronoun-only rewrite queries
    # which require conversational history rewriting before retrieval)
    standalone_relevant = [
        c
        for c in all_cases
        if c["expected_crag_action"] == "relevant" and c["context_documents"]
    ]
    hits = 0
    for tc in standalone_relevant:
        top5 = corpus.retrieve(tc["question"], top_k=5, candidate_k=15, use_reranker=True)
        if any(chunk["document_id"] == tc["id"] for chunk in top5):
            hits += 1

    recall_at_5 = hits / len(standalone_relevant)
    assert recall_at_5 >= 0.92, (
        f"Expected >= 92% Recall@5 across 100-case mega-corpus with hard distractors, "
        f"got {hits}/{len(standalone_relevant)} ({recall_at_5 * 100:.1f}%)"
    )
