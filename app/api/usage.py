from typing import Dict, Any, List
from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool

from app.api.auth import get_current_user
from app.core.config import settings
from app.core.supabase import get_admin_client

router = APIRouter(prefix="/api/usage", tags=["Usage"])

# Free-tier workspace quotas (sourced from Settings so UI and enforcement match)
MAX_DOCUMENTS = settings.MAX_DOCUMENTS
MAX_CHUNKS = settings.MAX_CHUNKS
MAX_TOKENS = settings.MAX_TOKENS


def _fetch_usage_stats_sync(workspace_id: str, workspace_name: str) -> Dict[str, Any]:
    supabase = get_admin_client()

    # 1. Workspace metadata
    ws_created_at = ""
    try:
        ws_resp = (
            supabase.table("workspaces")
            .select("id, name, created_at")
            .eq("id", workspace_id)
            .single()
            .execute()
        )
        if isinstance(ws_resp.data, dict):
            workspace_name = str(ws_resp.data.get("name") or workspace_name)
            ws_created_at = str(ws_resp.data.get("created_at") or "")
    except Exception:
        pass

    # 2. Total documents count (tenant-isolated)
    docs_resp = (
        supabase.table("documents")
        .select("id", count="exact")
        .eq("workspace_id", workspace_id)
        .execute()
    )
    document_count = docs_resp.count if docs_resp.count is not None else len(docs_resp.data or [])

    # 3. Total chunks count (tenant-isolated)
    chunks_resp = (
        supabase.table("document_chunks")
        .select("id", count="exact")
        .eq("workspace_id", workspace_id)
        .execute()
    )
    chunk_count = chunks_resp.count if chunks_resp.count is not None else len(chunks_resp.data or [])

    # 4. Aggregate ALL token_used events for this workspace (not just last 50)
    token_events_resp = (
        supabase.table("usage_events")
        .select("quantity, metadata")
        .eq("workspace_id", workspace_id)
        .eq("event_type", "token_used")
        .execute()
    )
    raw_token_events = token_events_resp.data if isinstance(token_events_resp.data, list) else []

    prompt_tokens = 0
    completion_tokens = 0
    total_tokens_used = 0
    for evt in raw_token_events:
        if not isinstance(evt, dict):
            continue
        qty = int(evt.get("quantity") or 0)
        total_tokens_used += qty
        meta = evt.get("metadata")
        if isinstance(meta, dict):
            token_type = meta.get("type")
            if token_type == "prompt":
                prompt_tokens += qty
            elif token_type == "completion":
                completion_tokens += qty

    # 5. Fetch 50 most recent audit events for ledger table
    recent_resp = (
        supabase.table("usage_events")
        .select("*")
        .eq("workspace_id", workspace_id)
        .order("created_at", desc=True)
        .limit(50)
        .execute()
    )
    raw_recent = recent_resp.data if isinstance(recent_resp.data, list) else []
    recent_events: List[Dict[str, Any]] = [e for e in raw_recent if isinstance(e, dict)]

    return {
        "workspace": {
            "id": workspace_id,
            "name": workspace_name,
            "created_at": ws_created_at,
        },
        "metrics": {
            "total_documents": document_count,
            "total_chunks": chunk_count,
            "total_tokens_used": total_tokens_used,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
        },
        "limits": {
            "max_documents": MAX_DOCUMENTS,
            "max_chunks": MAX_CHUNKS,
            "max_tokens": MAX_TOKENS,
        },
        "recent_events": recent_events,
    }


@router.get("")
@router.get("/stats")
async def get_usage_metrics(user: Dict[str, Any] = Depends(get_current_user)):
    """
    Returns workspace capacity utilization, aggregated token metrics, and recent audit events.
    """
    workspace_id = user.get("workspace_id")
    if not workspace_id:
        raise HTTPException(status_code=400, detail="No active workspace found.")

    return await run_in_threadpool(
        _fetch_usage_stats_sync,
        str(workspace_id),
        str(user.get("workspace_name") or "Personal Workspace"),
    )
