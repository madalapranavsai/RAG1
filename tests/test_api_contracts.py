import json
from unittest.mock import MagicMock, patch

from app.core.limits import SlidingWindowRateLimiter


def test_health_check_and_observability_headers(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert "X-Request-ID" in resp.headers
    assert "X-Process-Time-Ms" in resp.headers


def test_protected_endpoints_reject_unauthenticated(client):
    protected = [
        ("GET", "/api/auth/me"),
        ("GET", "/api/documents"),
        ("GET", "/api/usage"),
        ("GET", "/api/usage/stats"),
        ("GET", "/api/chat/sessions"),
        ("GET", "/api/workspaces"),
        ("GET", "/api/evals/latest"),
        ("GET", "/api/evals/history"),
        ("GET", "/api/evals/status"),
        ("POST", "/api/evals/trigger"),
    ]
    for method, path in protected:
        resp = client.request(method, path)
        assert resp.status_code == 401, f"{method} {path} returned {resp.status_code}"


def test_usage_stats_contract_on_both_aliases(authed_client):
    mock_usage = {
        "workspace": {"id": "ws-alpha", "name": "Alpha Workspace", "created_at": ""},
        "metrics": {
            "total_documents": 3,
            "total_chunks": 27,
            "total_tokens_used": 4200,
            "prompt_tokens": 3000,
            "completion_tokens": 1200,
        },
        "limits": {"max_documents": 50, "max_chunks": 2500, "max_tokens": 500000},
        "recent_events": [],
    }
    with patch("app.api.usage._fetch_usage_stats_sync", return_value=mock_usage):
        for endpoint in ("/api/usage/stats", "/api/usage"):
            resp = authed_client.get(endpoint)
            assert resp.status_code == 200
            data = resp.json()
            assert data["metrics"]["total_tokens_used"] == 4200
            assert data["limits"]["max_documents"] == 50


def test_documents_search_contract_and_validation(authed_client):
    mock_matches = [
        {
            "id": "chunk-1",
            "document_id": "doc-1",
            "document_title": "Architecture.pdf",
            "content": "DocuMind uses pgvector HNSW.",
            "source_page": 2,
            "source_label": "Page 2",
            "similarity": 0.87,
            "rerank_confidence": 0.94,
        }
    ]
    mock_meta = {"retrieval_mode": "hybrid", "reranked": True, "candidates_fetched": 1}

    with patch("app.api.documents.search_workspace_chunks_with_meta", return_value=(mock_matches, mock_meta)):
        resp = authed_client.post(
            "/api/documents/search",
            json={"query": "pgvector", "match_threshold": 0.2, "match_count": 5, "use_reranker": True},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["total_matches"] == 1
        assert body["retrieval_mode"] == "hybrid"
        assert body["reranked"] is True
        assert body["matches"][0]["source_label"] == "Page 2"

    # Out-of-range match_count must fail Pydantic validation
    bad_resp = authed_client.post(
        "/api/documents/search",
        json={"query": "pgvector", "match_threshold": 0.2, "match_count": 999},
    )
    assert bad_resp.status_code == 422


def test_cross_tenant_chat_isolation_returns_404(authed_client):
    mock_sb = MagicMock()
    mock_sb.table.return_value.select.return_value.eq.return_value.eq.return_value.eq.return_value.execute.return_value.data = []
    with patch("app.api.chat.get_admin_client", return_value=mock_sb), \
         patch("app.api.chat.enforce_token_quota", return_value=None):
        resp_post = authed_client.post("/api/chat/sessions/foreign-chat/messages", json={"content": "hi"})
        assert resp_post.status_code == 404

        resp_get = authed_client.get("/api/chat/sessions/foreign-chat/messages")
        assert resp_get.status_code == 404


def test_workspace_switch_authorization_and_cookie(authed_client):
    resp_list = authed_client.get("/api/workspaces")
    assert resp_list.status_code == 200
    assert len(resp_list.json()["workspaces"]) == 2

    resp_ok = authed_client.post("/api/workspaces/ws-beta/switch")
    assert resp_ok.status_code == 200
    assert "dm_workspace_id=ws-beta" in resp_ok.headers.get("set-cookie", "")

    resp_forbidden = authed_client.post("/api/workspaces/ws-unauthorized/switch")
    assert resp_forbidden.status_code == 403


def test_evals_sample_size_bounds(authed_client):
    resp = authed_client.post("/api/evals/trigger?sample_size=500")
    assert resp.status_code == 422


def test_sse_streaming_endpoint_order_and_doc_scope(authed_client):
    class FakeChunk:
        def __init__(self, text: str):
            self.content = text
            self.usage_metadata = {"input_tokens": 30, "output_tokens": 10}

    class FakeLLM:
        async def astream(self, _messages):
            yield FakeChunk("Grounded answer [1].\n\nFollow-up Questions:\n")
            yield FakeChunk("1. Next question?\n2. Second question?")

    captured_scope = {}

    def fake_search(**kwargs):
        captured_scope["document_ids"] = kwargs.get("document_ids")
        return (
            [
                {
                    "id": "c1",
                    "document_id": "doc-42",
                    "document_title": "Q4.xlsx",
                    "content": "Revenue grew 30%",
                    "source_page": 1,
                    "source_label": "Sheet: Summary",
                    "similarity": 0.9,
                    "rerank_confidence": 0.96,
                }
            ],
            {"retrieval_mode": "hybrid", "reranked": True, "candidates_fetched": 1},
        )

    with patch("app.api.chat.enforce_token_quota", return_value=None), \
         patch("app.api.chat._prepare_chat_turn_sync", return_value=[]), \
         patch("app.graphs.rag_graph.search_workspace_chunks_with_meta", side_effect=fake_search), \
         patch(
             "app.graphs.rag_graph.grade_documents_node",
             return_value={
                 "filtered_chunks": [
                     {
                         "id": "c1",
                         "document_id": "doc-42",
                         "document_title": "Q4.xlsx",
                         "content": "Revenue grew 30%",
                         "source_page": 1,
                         "source_label": "Sheet: Summary",
                         "similarity": 0.9,
                     }
                 ],
                 "retrieval_grade": "relevant",
                 "crag_status": {
                     "grade": "relevant",
                     "retrieval_mode": "hybrid",
                     "reranked": True,
                     "chunks_retrieved": 1,
                     "chunks_retained": 1,
                     "rewritten": False,
                 },
             },
         ), \
         patch("app.graphs.rag_graph.get_gemini_llm", return_value=FakeLLM()), \
         patch("app.graphs.rag_graph.track_and_save_node", return_value={}):
        with authed_client.stream(
            "POST",
            "/api/chat/sessions/chat-1/messages/stream",
            json={"content": "Summarize Q4", "document_ids": ["doc-42"]},
        ) as resp:
            assert resp.status_code == 200
            assert "text/event-stream" in resp.headers.get("content-type", "")
            events = [json.loads(line[6:]) for line in resp.iter_lines() if line.startswith("data: ")]

    types = [e["type"] for e in events]
    assert types[0] == "stage"
    assert "citations" in types
    assert "token" in types
    assert types[-1] == "done"
    assert captured_scope["document_ids"] == ["doc-42"]


def test_rate_limiter_enforces_429():
    limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=60)
    limiter.check("k1")
    limiter.check("k1")
    try:
        limiter.check("k1")
        assert False, "Expected HTTPException 429"
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 429
