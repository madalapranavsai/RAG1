import io
import logging
import re
import uuid
import zipfile
from collections import Counter
from typing import Any, Dict, List
from fastapi import APIRouter, Depends, UploadFile, File, HTTPException, BackgroundTasks
from fastapi.concurrency import run_in_threadpool

from app.api.auth import get_current_user
from app.api.retrieval import SearchRequest, search_workspace_chunks_with_meta
from app.core.limits import upload_rate_limiter, enforce_document_quota
from app.core.supabase import get_admin_client
from app.services.ingestion import process_document, validate_zip_archive_bytes

logger = logging.getLogger("documind.documents")

router = APIRouter(prefix="/api/documents", tags=["Documents"])

MAX_FILE_SIZE = 15 * 1024 * 1024  # 15MB
_READ_CHUNK_BYTES = 64 * 1024  # 64KB streaming upload guard
_OOXML_EXTENSIONS = {".docx", ".xlsx", ".pptx"}

EXTENSION_MIME_MAP = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".csv": "text/csv",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".json": "application/json",
    ".html": "text/html",
    ".htm": "text/html",
}


def _list_documents_sync(workspace_id: str) -> List[Dict[str, Any]]:
    supabase = get_admin_client()
    resp = (
        supabase.table("documents")
        .select("*")
        .eq("workspace_id", workspace_id)
        .order("created_at", desc=True)
        .execute()
    )
    raw_docs = resp.data if isinstance(resp.data, list) else []
    docs: List[Dict[str, Any]] = [d for d in raw_docs if isinstance(d, dict)]

    if not docs:
        return []

    doc_ids = [str(d["id"]) for d in docs if d.get("id")]

    # Count chunks per document (strictly workspace-scoped)
    chunk_counts: Dict[str, int] = {}
    try:
        chunks_resp = (
            supabase.table("document_chunks")
            .select("document_id")
            .eq("workspace_id", workspace_id)
            .in_("document_id", doc_ids)
            .execute()
        )
        raw_chunks = chunks_resp.data if isinstance(chunks_resp.data, list) else []
        chunk_counts = Counter(
            str(r["document_id"])
            for r in raw_chunks
            if isinstance(r, dict) and r.get("document_id")
        )
    except Exception:
        chunk_counts = {}

    # Backfill file_size from document_uploaded usage events when column is absent
    size_by_doc_id: Dict[str, int] = {}
    size_by_filename: Dict[str, int] = {}
    try:
        upload_events_resp = (
            supabase.table("usage_events")
            .select("metadata")
            .eq("workspace_id", workspace_id)
            .eq("event_type", "document_uploaded")
            .order("created_at", desc=True)
            .limit(200)
            .execute()
        )
        raw_events = upload_events_resp.data if isinstance(upload_events_resp.data, list) else []
        for evt in raw_events:
            if not isinstance(evt, dict):
                continue
            meta = evt.get("metadata")
            if not isinstance(meta, dict):
                continue
            size_val = meta.get("size")
            if not isinstance(size_val, (int, float)):
                continue
            if meta.get("document_id"):
                size_by_doc_id[str(meta["document_id"])] = int(size_val)
            if meta.get("filename") and str(meta["filename"]) not in size_by_filename:
                size_by_filename[str(meta["filename"])] = int(size_val)
    except Exception:
        pass

    for doc in docs:
        doc_id = str(doc.get("id", ""))
        title = str(doc.get("title") or "")
        ext = title.rsplit(".", 1)[-1].lower() if "." in title else "file"
        doc["file_name"] = title
        doc["file_type"] = ext
        doc["total_chunks"] = chunk_counts.get(doc_id, 0)
        if not doc.get("file_size"):
            doc["file_size"] = size_by_doc_id.get(doc_id) or size_by_filename.get(title) or 0

    return docs


@router.get("")
async def list_documents(user: Dict[str, Any] = Depends(get_current_user)):
    """
    Lists all documents belonging to the user's active workspace with chunk metrics.
    """
    workspace_id = user.get("workspace_id")
    if not workspace_id:
        return {"documents": []}

    docs = await run_in_threadpool(_list_documents_sync, str(workspace_id))
    return {"documents": docs}


@router.post("/search")
async def search_documents(
    payload: SearchRequest,
    user: Dict[str, Any] = Depends(get_current_user),
):
    """
    Hybrid vector + full-text search with optional local cross-encoder reranking.
    Used by the Retrieval Sandbox tab in the Documents page.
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
            "matches": [],
        }

    matches, meta = await run_in_threadpool(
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
        "total_matches": len(matches),
        "retrieval_mode": meta["retrieval_mode"],
        "reranked": meta["reranked"],
        "matches": matches,
    }


def _persist_upload_sync(
    workspace_id: str,
    user_id: str,
    document_id: str,
    filename: str,
    storage_path: str,
    content_type: str,
    file_bytes: bytes,
) -> None:
    supabase = get_admin_client()

    # 1. Upload to Supabase Storage
    supabase.storage.from_("documents").upload(
        path=storage_path,
        file=file_bytes,
        file_options={"content-type": content_type, "upsert": "true"},
    )

    # 2. Insert document metadata record
    supabase.table("documents").insert(
        {
            "id": document_id,
            "workspace_id": workspace_id,
            "uploaded_by": user_id,
            "title": filename,
            "file_path": storage_path,
            "mime_type": content_type,
            "status": "uploaded",
        }
    ).execute()

    # 3. Log usage event (including document_id and byte size)
    supabase.table("usage_events").insert(
        {
            "workspace_id": workspace_id,
            "user_id": user_id,
            "event_type": "document_uploaded",
            "quantity": 1,
            "metadata": {
                "document_id": document_id,
                "filename": filename,
                "size": len(file_bytes),
            },
        }
    ).execute()


@router.post("/upload")
async def upload_document(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    user: Dict[str, Any] = Depends(get_current_user),
):
    """
    Uploads a document (PDF, DOCX, XLSX, PPTX, CSV, TXT, MD, JSON, HTML) up to 15MB,
    writes to Supabase Storage, creates a document record, and triggers background vector processing.
    """
    workspace_id = user.get("workspace_id")
    if not workspace_id:
        raise HTTPException(status_code=400, detail="No active workspace found for user.")

    upload_rate_limiter.check(f"upload:{workspace_id}")
    await run_in_threadpool(enforce_document_quota, str(workspace_id))

    filename = (file.filename or "").strip()
    if not filename or len(filename) > 255 or "/" in filename or "\\" in filename or "\x00" in filename:
        raise HTTPException(status_code=400, detail="Uploaded file must have a valid filename.")

    fn_lower = filename.lower()
    matched_ext = next((ext for ext in EXTENSION_MIME_MAP if fn_lower.endswith(ext)), None)
    if not matched_ext:
        raise HTTPException(
            status_code=400,
            detail="Unsupported format. Accepted: PDF, DOCX, XLSX, PPTX, CSV, TXT, MD, JSON, HTML.",
        )

    # Stream-read in bounded chunks so oversized uploads fail fast without OOM
    chunks: List[bytes] = []
    total_size = 0
    while True:
        chunk = await file.read(_READ_CHUNK_BYTES)
        if not chunk:
            break
        total_size += len(chunk)
        if total_size > MAX_FILE_SIZE:
            raise HTTPException(status_code=413, detail="File exceeds 15MB limit.")
        chunks.append(chunk)

    if total_size == 0:
        raise HTTPException(status_code=400, detail="File cannot be empty.")

    file_bytes = b"".join(chunks)

    # Magic-byte & archive decompression-bomb validation (never trust client Content-Type)
    if matched_ext == ".pdf" and not file_bytes.lstrip()[:5].startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="Invalid PDF file header.")
    if matched_ext in _OOXML_EXTENSIONS:
        if not file_bytes.startswith(b"PK"):
            raise HTTPException(status_code=400, detail="Invalid Office Open XML archive header.")
        try:
            validate_zip_archive_bytes(file_bytes)
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

    # Always derive content type from server allowlist
    content_type = EXTENSION_MIME_MAP[matched_ext]
    document_id = str(uuid.uuid4())
    clean_filename = re.sub(r"[^a-zA-Z0-9.-]", "_", filename).lstrip(".") or f"file{matched_ext}"
    storage_path = f"workspaces/{workspace_id}/documents/{document_id}/{clean_filename}"

    try:
        await run_in_threadpool(
            _persist_upload_sync,
            str(workspace_id),
            str(user["id"]),
            document_id,
            filename,
            storage_path,
            content_type,
            file_bytes,
        )

        # Enqueue background ingestion worker
        background_tasks.add_task(process_document, document_id)

        return {
            "success": True,
            "document_id": document_id,
            "title": filename,
            "status": "uploaded",
            "file_size": len(file_bytes),
        }
    except Exception as e:
        logger.exception("Document upload failed for workspace=%s: %s", workspace_id, e)
        raise HTTPException(status_code=500, detail="Failed to process document upload.")


def _delete_document_sync(document_id: str, workspace_id: str) -> None:
    supabase = get_admin_client()

    doc_resp = (
        supabase.table("documents")
        .select("id, workspace_id, file_path")
        .eq("id", document_id)
        .eq("workspace_id", workspace_id)
        .execute()
    )
    rows = doc_resp.data if isinstance(doc_resp.data, list) else []
    document = rows[0] if rows and isinstance(rows[0], dict) else None
    if not document:
        raise HTTPException(status_code=404, detail="Document not found or unauthorized.")

    if document.get("file_path"):
        supabase.storage.from_("documents").remove([str(document["file_path"])])

    supabase.table("documents").delete().eq("id", document_id).eq("workspace_id", workspace_id).execute()


@router.delete("/{document_id}")
async def delete_document(
    document_id: str,
    user: Dict[str, Any] = Depends(get_current_user),
):
    """
    Deletes a document, removing its file from Storage and cascading chunks in DB.
    """
    workspace_id = user.get("workspace_id")
    if not workspace_id:
        raise HTTPException(status_code=400, detail="No active workspace found.")

    try:
        await run_in_threadpool(_delete_document_sync, document_id, str(workspace_id))
        return {"success": True}
    except HTTPException:
        raise
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to delete document %s: %s", document_id, e)
        raise HTTPException(status_code=500, detail="Failed to delete document.")
