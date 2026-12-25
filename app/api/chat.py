import json
import logging
import re
from typing import AsyncGenerator, Dict, Any, List, Optional
from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

from app.api.auth import get_current_user
from app.core.limits import chat_rate_limiter, enforce_token_quota
from app.core.supabase import get_admin_client
from app.graphs.rag_graph import RAGState, rag_graph, stream_rag_pipeline

logger = logging.getLogger("documind.chat")

router = APIRouter(prefix="/api/chat", tags=["Chat"])


class SendMessageRequest(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    document_ids: Optional[List[str]] = Field(default=None, max_length=50)


def _list_sessions_sync(workspace_id: str, user_id: str) -> List[Dict[str, Any]]:
    supabase = get_admin_client()
    resp = (
        supabase.table("chats")
        .select("*")
        .eq("workspace_id", workspace_id)
        .eq("user_id", user_id)
        .order("created_at", desc=True)
        .execute()
    )
    raw = resp.data if isinstance(resp.data, list) else []
    return [c for c in raw if isinstance(c, dict)]


def _create_session_sync(workspace_id: str, user_id: str) -> Dict[str, Any]:
    supabase = get_admin_client()
    resp = (
        supabase.table("chats")
        .insert(
            {
                "workspace_id": workspace_id,
                "user_id": user_id,
                "title": "New Chat",
            }
        )
        .execute()
    )
    if not resp.data or not isinstance(resp.data, list) or not isinstance(resp.data[0], dict):
        raise HTTPException(status_code=500, detail="Failed to create chat session.")
    return resp.data[0]


def _delete_session_sync(chat_id: str, workspace_id: str, user_id: str) -> None:
    supabase = get_admin_client()
    supabase.table("chats").delete().eq("id", chat_id).eq("workspace_id", workspace_id).eq("user_id", user_id).execute()


def _verify_chat_ownership_sync(chat_id: str, workspace_id: str, user_id: str) -> None:
    supabase = get_admin_client()
    chat_resp = (
        supabase.table("chats")
        .select("id")
        .eq("id", chat_id)
        .eq("workspace_id", workspace_id)
        .eq("user_id", user_id)
        .execute()
    )
    rows = chat_resp.data if isinstance(chat_resp.data, list) else []
    if not rows:
        raise HTTPException(status_code=404, detail="Chat session not found in active workspace.")


def _get_messages_sync(chat_id: str, workspace_id: str, user_id: str) -> List[Dict[str, Any]]:
    _verify_chat_ownership_sync(chat_id, workspace_id, user_id)
    supabase = get_admin_client()

    resp = (
        supabase.table("chat_messages")
        .select("*")
        .eq("chat_id", chat_id)
        .eq("workspace_id", workspace_id)
        .order("created_at", desc=False)
        .execute()
    )
    raw_messages = resp.data if isinstance(resp.data, list) else []
    messages: List[Dict[str, Any]] = [m for m in raw_messages if isinstance(m, dict)]

    all_chunk_ids: List[str] = []
    for m in messages:
        cids = m.get("retrieved_chunk_ids")
        if isinstance(cids, list):
            all_chunk_ids.extend([str(c) for c in cids])

    chunk_map: Dict[str, Dict[str, Any]] = {}
    if all_chunk_ids:
        chunks_resp = (
            supabase.table("document_chunks")
            .select("id, document_id, content, source_page, source_label, documents(title)")
            .eq("workspace_id", workspace_id)
            .in_("id", list(set(all_chunk_ids)))
            .execute()
        )
        raw_chunks = chunks_resp.data if isinstance(chunks_resp.data, list) else []
        for c in raw_chunks:
            if isinstance(c, dict) and "id" in c:
                doc_info = c.get("documents")
                doc_title = doc_info.get("title", "Document") if isinstance(doc_info, dict) else "Document"
                cid_str = str(c["id"])
                chunk_map[cid_str] = {
                    "id": cid_str,
                    "document_id": str(c.get("document_id")) if c.get("document_id") else None,
                    "document_title": doc_title,
                    "content": str(c.get("content", "")),
                    "source_page": c.get("source_page"),
                    "source_label": c.get("source_label"),
                }

    enriched_messages: List[Dict[str, Any]] = []
    for m in messages:
        citations = []
        raw_cids = m.get("retrieved_chunk_ids")
        if isinstance(raw_cids, list):
            for cid in raw_cids:
                cid_str = str(cid)
                if cid_str in chunk_map:
                    citations.append(chunk_map[cid_str])

        m_copy: Dict[str, Any] = dict(m)
        m_copy["citations"] = citations

        # Prefer persisted ui_payload metadata (Phase 2+) and fall back to content parsing for legacy rows
        stored_ui = m.get("ui_payload") if isinstance(m.get("ui_payload"), dict) else {}
        a2ui_payload = stored_ui.get("a2ui_payload")
        if stored_ui.get("crag_status"):
            m_copy["crag_status"] = stored_ui.get("crag_status")
        if stored_ui.get("follow_up_questions"):
            m_copy["follow_up_questions"] = stored_ui.get("follow_up_questions")

        if not a2ui_payload:
            content = str(m.get("content", ""))
            a2ui_match = re.search(r"```a2ui\s*([\s\S]*?)\s*```", content)
            if a2ui_match:
                try:
                    a2ui_payload = json.loads(a2ui_match.group(1).strip(), strict=False)
                except Exception:
                    pass
            if not a2ui_payload:
                mermaid_match = re.search(r"```mermaid\s*([\s\S]*?)\s*```", content)
                if mermaid_match:
                    a2ui_payload = {
                        "type": "mermaid",
                        "title": "Process Flowchart",
                        "definition": mermaid_match.group(1).strip(),
                    }
        m_copy["a2ui_payload"] = a2ui_payload
        enriched_messages.append(m_copy)

    return enriched_messages


def _prepare_chat_turn_sync(
    chat_id: str,
    workspace_id: str,
    user_id: str,
    content: str,
) -> List[Dict[str, str]]:
    """Verifies chat ownership (workspace + user), fetches 15 most recent turns, and saves user turn."""
    _verify_chat_ownership_sync(chat_id, workspace_id, user_id)
    supabase = get_admin_client()

    history_resp = (
        supabase.table("chat_messages")
        .select("role, content")
        .eq("chat_id", chat_id)
        .eq("workspace_id", workspace_id)
        .order("created_at", desc=True)
        .limit(15)
        .execute()
    )
    raw_history = history_resp.data if isinstance(history_resp.data, list) else []
    history: List[Dict[str, str]] = [
        {
            "role": str(h.get("role", "user")),
            "content": str(h.get("content", "")),
        }
        for h in reversed(raw_history)
        if isinstance(h, dict)
    ]

    supabase.table("chat_messages").insert(
        {
            "chat_id": chat_id,
            "workspace_id": workspace_id,
            "role": "user",
            "content": content,
        }
    ).execute()

    return history


def _execute_chat_turn_sync(
    chat_id: str,
    workspace_id: str,
    user_id: str,
    content: str,
    document_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    history = _prepare_chat_turn_sync(chat_id, workspace_id, user_id, content)

    initial_state: RAGState = {
        "chat_id": chat_id,
        "workspace_id": workspace_id,
        "user_id": user_id,
        "query": content,
        "document_ids": document_ids or None,
        "chat_history": history,
    }
    final_state = rag_graph.invoke(initial_state)

    return {
        "success": True,
        "response": final_state.get("response_text", ""),
        "citations": (
            final_state.get("filtered_chunks")
            if final_state.get("filtered_chunks") is not None
            else final_state.get("retrieved_chunks", [])
        ),
        "follow_up_questions": final_state.get("follow_up_questions", []),
        "a2ui_payload": final_state.get("a2ui_payload"),
        "a2ui_payloads": final_state.get("a2ui_payloads", []),
        "crag_status": final_state.get("crag_status"),
    }


@router.get("/sessions")
async def list_chat_sessions(user: Dict[str, Any] = Depends(get_current_user)):
    """
    Lists all chat sessions owned by the current user in the active workspace.
    """
    workspace_id = user.get("workspace_id")
    if not workspace_id:
        return {"chats": []}

    chats = await run_in_threadpool(_list_sessions_sync, str(workspace_id), str(user["id"]))
    return {"chats": chats}


@router.post("/sessions")
async def create_chat_session(user: Dict[str, Any] = Depends(get_current_user)):
    """
    Creates a new chat session.
    """
    workspace_id = user.get("workspace_id")
    if not workspace_id:
        raise HTTPException(status_code=400, detail="No active workspace found.")

    chat = await run_in_threadpool(_create_session_sync, str(workspace_id), str(user["id"]))
    return {"chat": chat}


@router.delete("/sessions/{chat_id}")
async def delete_chat_session(chat_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    """
    Deletes a chat session owned by the current user (cascades to messages).
    """
    workspace_id = user.get("workspace_id")
    if not workspace_id:
        raise HTTPException(status_code=400, detail="No active workspace found.")

    await run_in_threadpool(_delete_session_sync, chat_id, str(workspace_id), str(user["id"]))
    return {"success": True}


@router.get("/sessions/{chat_id}/messages")
async def get_chat_messages(chat_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    """
    Retrieves message history for a specific chat session owned by the current user in the active workspace.
    """
    workspace_id = user.get("workspace_id")
    if not workspace_id:
        raise HTTPException(status_code=400, detail="No active workspace found.")

    messages = await run_in_threadpool(_get_messages_sync, chat_id, str(workspace_id), str(user["id"]))
    return {"messages": messages}


@router.post("/sessions/{chat_id}/messages")
async def send_message(
    chat_id: str,
    payload: SendMessageRequest,
    user: Dict[str, Any] = Depends(get_current_user),
):
    """
    Sends a message, executes the LangGraph CRAG state machine off the event loop,
    and returns Gemini's grounded response with citations.
    """
    content = payload.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="Message content cannot be empty.")

    workspace_id = user.get("workspace_id")
    if not workspace_id:
        raise HTTPException(status_code=400, detail="No active workspace found.")

    chat_rate_limiter.check(f"chat:{workspace_id}")
    await run_in_threadpool(enforce_token_quota, str(workspace_id))

    try:
        return await run_in_threadpool(
            _execute_chat_turn_sync,
            chat_id,
            str(workspace_id),
            str(user["id"]),
            content,
            payload.document_ids,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Chat execution failed for chat_id=%s: %s", chat_id, e)
        raise HTTPException(status_code=500, detail="Failed to generate response.")


@router.post("/sessions/{chat_id}/messages/stream")
async def send_message_stream(
    chat_id: str,
    payload: SendMessageRequest,
    user: Dict[str, Any] = Depends(get_current_user),
):
    """
    Streams CRAG stage progress, verified citations, and Gemini tokens live over Server-Sent Events (SSE).
    """
    content = payload.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="Message content cannot be empty.")

    workspace_id = user.get("workspace_id")
    if not workspace_id:
        raise HTTPException(status_code=400, detail="No active workspace found.")

    chat_rate_limiter.check(f"chat:{workspace_id}")
    await run_in_threadpool(enforce_token_quota, str(workspace_id))

    history = await run_in_threadpool(
        _prepare_chat_turn_sync,
        chat_id,
        str(workspace_id),
        str(user["id"]),
        content,
    )

    initial_state: RAGState = {
        "chat_id": chat_id,
        "workspace_id": str(workspace_id),
        "user_id": str(user["id"]),
        "query": content,
        "document_ids": payload.document_ids or None,
        "chat_history": history,
    }

    async def event_generator() -> AsyncGenerator[str, None]:
        try:
            async for event in stream_rag_pipeline(initial_state):
                yield f"data: {json.dumps(event, default=str)}\n\n"
        except Exception as e:
            logger.exception("Streaming chat failed for chat_id=%s: %s", chat_id, e)
            yield f"data: {json.dumps({'type': 'error', 'message': 'Failed to generate response.'})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
