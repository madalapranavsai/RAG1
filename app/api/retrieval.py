import logging
import re
import time
from typing import Dict, Any, List, Optional, Tuple
from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool

from app.api.auth import get_current_user
from app.core.config import settings
from app.core.supabase import get_admin_client
from app.services.embeddings import generate_embedding
from app.services.reranker import rerank_chunks

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/retrieval", tags=["Retrieval"])

# Short-lived fallback backoff so applying the hybrid SQL migration takes effect quickly without restart
_hybrid_rpc_retry_after: float = 0.0


class SearchRequest(BaseModel):
    query: str = Field(max_length=1000)
    match_threshold: float = Field(default=0.15, ge=0.0, le=1.0)
    match_count: int = Field(default=5, ge=1, le=20)
    use_reranker: bool = True
    document_ids: Optional[List[str]] = Field(default=None, max_length=50)


def _lexical_overlap_score(query: str, text: str) -> float:
    """Lightweight fallback lexical overlap score when Postgres FTS RPC is not yet installed."""
    query_terms = {t for t in re.findall(r"[a-zA-Z0-9]{2,}", query.lower())}
    if not query_terms:
        return 0.0
    text_lower = text.lower()
    hits = sum(1 for t in query_terms if t in text_lower)
    return hits / len(query_terms)


def search_workspace_chunks_with_meta(
    workspace_id: str,
    query: str,
    match_threshold: float = 0.15,
    match_count: int = 5,
    use_reranker: bool = True,
    document_ids: Optional[List[str]] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Executes workspace-scoped Hybrid Search (pgvector cosine + Postgres FTS via RRF)
    returning document_title directly from SQL (zero extra DB round-trip when migrated),
    with SQL-side document_ids filtering, blended lexical fallback sorting, and local
    ONNX cross-encoder reranking.
    """
    global _hybrid_rpc_retry_after

    cleaned_query = query.strip()
    meta: Dict[str, Any] = {
        "retrieval_mode": "vector",
        "reranked": False,
        "candidates_fetched": 0,
    }
    if not cleaned_query or not workspace_id:
        return [], meta

    supabase = get_admin_client()
    query_embedding = generate_embedding(cleaned_query)

    rerank_active = bool(use_reranker and settings.ENABLE_RERANKER)
    candidate_k = max(match_count, settings.RETRIEVAL_CANDIDATE_K) if rerank_active else match_count

    raw_matches: List[Dict[str, Any]] = []
    used_hybrid = False

    if time.monotonic() >= _hybrid_rpc_retry_after:
        try:
            rpc_params: Dict[str, Any] = {
                "query_text": cleaned_query,
                "query_embedding": query_embedding,
                "match_threshold": match_threshold,
                "match_count": candidate_k,
                "filter_workspace_id": workspace_id,
            }
            if document_ids:
                rpc_params["filter_document_ids"] = document_ids

            rpc_resp = supabase.rpc("match_chunks_hybrid", rpc_params).execute()
            if isinstance(rpc_resp.data, list):
                raw_matches = [m for m in rpc_resp.data if isinstance(m, dict)]
                used_hybrid = True
        except Exception as e:
            logger.info(f"match_chunks_hybrid unavailable, falling back to match_chunks: {e}")
            _hybrid_rpc_retry_after = time.monotonic() + 60.0

    if not used_hybrid:
        # Try SQL-side filter_document_ids first; fall back to wider candidate pool if legacy 4-arg RPC is installed
        used_sql_doc_filter = False
        if document_ids:
            try:
                rpc_resp = supabase.rpc(
                    "match_chunks",
                    {
                        "query_embedding": query_embedding,
                        "match_threshold": match_threshold,
                        "match_count": candidate_k,
                        "filter_workspace_id": workspace_id,
                        "filter_document_ids": document_ids,
                    },
                ).execute()
                if isinstance(rpc_resp.data, list):
                    raw_matches = [m for m in rpc_resp.data if isinstance(m, dict)]
                    used_sql_doc_filter = True
            except Exception:
                used_sql_doc_filter = False

        if not used_sql_doc_filter:
            fallback_k = min(max(candidate_k * 4, 40), 50) if document_ids else candidate_k
            rpc_resp = supabase.rpc(
                "match_chunks",
                {
                    "query_embedding": query_embedding,
                    "match_threshold": match_threshold,
                    "match_count": fallback_k,
                    "filter_workspace_id": workspace_id,
                },
            ).execute()
            if isinstance(rpc_resp.data, list):
                raw_matches = [m for m in rpc_resp.data if isinstance(m, dict)]
            if document_ids:
                allowed_docs = set(document_ids)
                raw_matches = [m for m in raw_matches if str(m.get("document_id")) in allowed_docs]

    meta["retrieval_mode"] = "hybrid" if used_hybrid else "vector"
    meta["candidates_fetched"] = len(raw_matches)

    if not raw_matches:
        return [], meta

    # Only execute fallback documents title query if the SQL RPC did not already return document_title
    missing_title_doc_ids = list(
        {
            str(m["document_id"])
            for m in raw_matches
            if m.get("document_id") and not m.get("document_title")
        }
    )
    title_map: Dict[str, str] = {}
    if missing_title_doc_ids:
        docs_resp = (
            supabase.table("documents")
            .select("id, title")
            .eq("workspace_id", workspace_id)
            .in_("id", missing_title_doc_ids)
            .execute()
        )
        raw_docs = docs_resp.data if isinstance(docs_resp.data, list) else []
        for d in raw_docs:
            if isinstance(d, dict) and d.get("id") and d.get("title"):
                title_map[str(d["id"])] = str(d["title"])

    candidates: List[Dict[str, Any]] = []
    for m in raw_matches:
        doc_id = str(m.get("document_id")) if m.get("document_id") else ""
        content = str(m.get("content", ""))
        sim = float(m.get("similarity", 0.0) or 0.0)
        doc_title = str(m.get("document_title") or title_map.get(doc_id) or "Unknown Document")
        entry: Dict[str, Any] = {
            "id": str(m.get("id")) if m.get("id") else "",
            "document_id": doc_id,
            "document_title": doc_title,
            "content": content,
            "source_page": m.get("source_page"),
            "source_label": m.get("source_label"),
            "similarity": round(sim, 4),
            "retrieval_mode": meta["retrieval_mode"],
        }
        if used_hybrid:
            entry["fts_rank"] = round(float(m.get("fts_rank", 0.0) or 0.0), 4)
            entry["rrf_score"] = round(float(m.get("rrf_score", 0.0) or 0.0), 5)
        else:
            lex = _lexical_overlap_score(cleaned_query, content)
            entry["lexical_overlap"] = round(lex, 4)
            entry["blended_score"] = round(0.75 * sim + 0.25 * lex, 4)
        candidates.append(entry)

    # In vector-fallback mode, sort by blended dense + lexical overlap score before reranking/slicing
    if not used_hybrid:
        candidates.sort(key=lambda c: (c.get("blended_score", 0.0), c.get("similarity", 0.0)), reverse=True)
        candidates = candidates[:candidate_k]

    final_chunks = rerank_chunks(
        cleaned_query,
        candidates,
        top_k=match_count,
        enabled=rerank_active,
    )
    meta["reranked"] = any("rerank_score" in c for c in final_chunks)

    return final_chunks, meta


def search_workspace_chunks(
    workspace_id: str,
    query: str,
    match_threshold: float = 0.15,
    match_count: int = 5,
    use_reranker: bool = True,
    document_ids: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    chunks, _ = search_workspace_chunks_with_meta(
        workspace_id=workspace_id,
        query=query,
        match_threshold=match_threshold,
        match_count=match_count,
        use_reranker=use_reranker,
        document_ids=document_ids,
    )
    return chunks


@router.post("/sandbox")
async def test_retrieval(
    payload: SearchRequest,
    user: Dict[str, Any] = Depends(get_current_user),
):
    """
    Directly tests hybrid vector + full-text search and cross-encoder reranking
    over workspace chunks. Used by the Retrieval Sandbox UI.
    """
    workspace_id = user.get("workspace_id")
    if not workspace_id:
        raise HTTPException(status_code=400, detail="No active workspace found.")

    query = payload.query.strip()
    if not query:
        return {
            "query": "",
            "total_matches": 0,
            "retrieval_mode": "vector",
            "reranked": False,
            "chunks": [],
            "matches": [],
        }

    chunks, meta = await run_in_threadpool(
        search_workspace_chunks_with_meta,
        str(workspace_id),
        query,
        payload.match_threshold,
        payload.match_count,
        payload.use_reranker,
        payload.document_ids,
    )
    return {
        "query": query,
        "total_matches": len(chunks),
        "retrieval_mode": meta["retrieval_mode"],
        "reranked": meta["reranked"],
        "chunks": chunks,
        "matches": chunks,
    }
