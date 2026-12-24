import io
import re
import zipfile
from typing import Any, Dict, List
from pypdf import PdfReader

from app.core.config import settings
from app.core.supabase import get_admin_client
from app.services.chunker import chunk_sections
from app.services.embeddings import generate_embeddings

MAX_ZIP_ENTRIES = 1000
MAX_ZIP_UNCOMPRESSED_BYTES = 50 * 1024 * 1024  # 50MB decompression ceiling against zip bombs


def validate_zip_archive_bytes(file_bytes: bytes) -> None:
    """Validates OOXML ZIP archives against decompression bombs and corrupt entries."""
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes), "r") as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise ValueError("Archive exceeds maximum permitted entry count.")
            total_uncompressed = sum(info.file_size for info in infos)
            if total_uncompressed > MAX_ZIP_UNCOMPRESSED_BYTES:
                raise ValueError("Archive uncompressed size exceeds 50MB safety limit.")
    except zipfile.BadZipFile as e:
        raise ValueError("Corrupted or invalid Office archive.") from e


def _normalize_whitespace(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_sections_from_bytes(
    file_bytes: bytes,
    mime_type: str,
    filename: str = "",
) -> List[Dict[str, Any]]:
    """
    Extracts structured sections with page/slide/sheet provenance metadata
    from PDF, DOCX, XLSX, PPTX, CSV, JSON, HTML, and text/markdown files.
    """
    fn_lower = filename.lower()
    sections: List[Dict[str, Any]] = []

    # 1. PDF Documents (page-indexed)
    if mime_type == "application/pdf" or fn_lower.endswith(".pdf"):
        reader = PdfReader(io.BytesIO(file_bytes))
        for page_idx, page in enumerate(reader.pages, 1):
            page_text = _normalize_whitespace(page.extract_text() or "")
            if page_text:
                sections.append(
                    {
                        "text": page_text,
                        "source_page": page_idx,
                        "source_label": f"Page {page_idx}",
                    }
                )

    # 2. Microsoft Word Documents (.docx)
    elif "wordprocessingml" in mime_type or fn_lower.endswith(".docx"):
        validate_zip_archive_bytes(file_bytes)
        import docx

        doc = docx.Document(io.BytesIO(file_bytes))
        blocks: List[str] = []
        for p in doc.paragraphs:
            if p.text.strip():
                blocks.append(p.text.strip())
        for table in doc.tables:
            table_rows: List[str] = []
            for row in table.rows:
                row_cells = [cell.text.strip().replace("\n", " ") for cell in row.cells if cell.text.strip()]
                if row_cells:
                    table_rows.append(" | ".join(row_cells))
            if table_rows:
                blocks.append("\n".join(table_rows))
        combined = _normalize_whitespace("\n\n".join(blocks))
        if combined:
            sections.append({"text": combined, "source_page": None, "source_label": "Document"})

    # 3. Excel Spreadsheets (.xlsx, .xls) — sheet-indexed with sticky header row
    elif "spreadsheetml" in mime_type or "excel" in mime_type or fn_lower.endswith((".xlsx", ".xls")):
        if file_bytes.startswith(b"PK"):
            validate_zip_archive_bytes(file_bytes)
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
        for sheet_idx, sheetname in enumerate(wb.sheetnames, 1):
            ws = wb[sheetname]
            sheet_rows: List[str] = []
            for row in ws.iter_rows(values_only=True):
                non_empty = [str(cell).strip() for cell in row if cell is not None and str(cell).strip()]
                if non_empty:
                    sheet_rows.append(" | ".join(non_empty))
            if sheet_rows:
                header_row = sheet_rows[0] if len(sheet_rows) > 1 else ""
                sections.append(
                    {
                        "text": _normalize_whitespace("\n".join(sheet_rows)),
                        "source_page": sheet_idx,
                        "source_label": f"Sheet: {sheetname}",
                        "header_prefix": f"[Sheet: {sheetname}] {header_row}" if header_row else f"[Sheet: {sheetname}]",
                    }
                )

    # 4. PowerPoint Presentations (.pptx) — slide-indexed
    elif "presentationml" in mime_type or fn_lower.endswith(".pptx"):
        validate_zip_archive_bytes(file_bytes)
        import pptx

        prs = pptx.Presentation(io.BytesIO(file_bytes))
        for s_idx, slide in enumerate(prs.slides, 1):
            slide_parts: List[str] = []
            for shape in slide.shapes:
                if hasattr(shape, "text") and shape.text.strip():
                    slide_parts.append(shape.text.strip())
            if slide_parts:
                sections.append(
                    {
                        "text": _normalize_whitespace("\n".join(slide_parts)),
                        "source_page": s_idx,
                        "source_label": f"Slide {s_idx}",
                    }
                )

    # 5. CSV Files — sticky column header across chunks
    elif mime_type == "text/csv" or fn_lower.endswith(".csv"):
        import csv

        decoded = file_bytes.decode("utf-8", errors="replace")
        csv_reader = csv.reader(io.StringIO(decoded))
        rows = [" | ".join(cell.strip() for cell in row) for row in csv_reader if any(cell.strip() for cell in row)]
        if rows:
            header_row = rows[0] if len(rows) > 1 else ""
            sections.append(
                {
                    "text": _normalize_whitespace("\n".join(rows)),
                    "source_page": 1,
                    "source_label": "CSV Table",
                    "header_prefix": header_row,
                }
            )

    # 6. JSON Data Files
    elif mime_type == "application/json" or fn_lower.endswith(".json"):
        import json

        decoded = file_bytes.decode("utf-8", errors="replace")
        try:
            parsed = json.loads(decoded)
            raw_text = json.dumps(parsed, indent=2)
        except Exception:
            raw_text = decoded
        cleaned = _normalize_whitespace(raw_text)
        if cleaned:
            sections.append({"text": cleaned, "source_page": None, "source_label": "JSON"})

    # 7. HTML Files
    elif "html" in mime_type or fn_lower.endswith((".html", ".htm")):
        decoded = file_bytes.decode("utf-8", errors="replace")
        clean_html = re.sub(r"<(script|style).*?</\1>", "", decoded, flags=re.DOTALL | re.IGNORECASE)
        clean_html = re.sub(r"<[^>]+>", " ", clean_html)
        cleaned = _normalize_whitespace(clean_html)
        if cleaned:
            sections.append({"text": cleaned, "source_page": None, "source_label": "HTML"})

    # 8. Plain Text & Markdown Fallback
    else:
        cleaned = _normalize_whitespace(file_bytes.decode("utf-8", errors="replace"))
        if cleaned:
            sections.append({"text": cleaned, "source_page": None, "source_label": None})

    return sections


def extract_text_from_bytes(file_bytes: bytes, mime_type: str, filename: str = "") -> str:
    """
    Backwards-compatible helper returning flattened extracted text across all sections.
    """
    sections = extract_sections_from_bytes(file_bytes, mime_type, filename=filename)
    parts: List[str] = []
    for sec in sections:
        label = sec.get("source_label")
        text = sec.get("text", "")
        if label:
            parts.append(f"--- {label} ---\n{text}")
        else:
            parts.append(text)
    return "\n\n".join(parts).strip()


def process_document(document_id: str) -> None:
    """
    Background worker function to download an uploaded file, extract section-aware text,
    split into embedding-aligned overlapping chunks with page/slide/sheet metadata,
    embed them, and persist into Postgres pgvector.
    """
    supabase = get_admin_client()

    try:
        # 1. Update status to 'processing'
        supabase.table("documents").update(
            {
                "status": "processing",
                "error_message": None,
            }
        ).eq("id", document_id).execute()

        # 2. Retrieve document record
        doc_resp = supabase.table("documents").select("*").eq("id", document_id).single().execute()
        document = doc_resp.data if isinstance(doc_resp.data, dict) else None
        if not document:
            raise ValueError(f"Document with ID {document_id} not found.")

        # 3. Download file from Supabase Storage
        file_path = str(document["file_path"])
        download_resp = supabase.storage.from_("documents").download(file_path)
        if not download_resp:
            raise ValueError(f"Failed to download file from storage path: {file_path}")

        # 4. Extract structured sections with page/slide/sheet provenance
        sections = extract_sections_from_bytes(
            download_resp,
            str(document.get("mime_type", "")),
            filename=str(document.get("title", "")),
        )
        if not sections:
            raise ValueError("No readable text could be extracted from the uploaded document.")

        # 5. Chunk sections sized to embedding model's token window
        chunks = chunk_sections(
            sections,
            chunk_size=settings.CHUNK_SIZE,
            chunk_overlap=settings.CHUNK_OVERLAP,
        )
        if not chunks:
            raise ValueError("Document chunking produced 0 segments.")

        # 6. Generate dense vector embeddings
        chunk_contents = [c["content"] for c in chunks]
        embeddings = generate_embeddings(chunk_contents)

        # 7. Clear any prior partial chunks (idempotent re-indexing) and bulk insert
        supabase.table("document_chunks").delete().eq("document_id", document["id"]).eq(
            "workspace_id", document["workspace_id"]
        ).execute()

        chunk_rows: List[Dict[str, Any]] = []
        for idx, chunk in enumerate(chunks):
            chunk_rows.append(
                {
                    "workspace_id": document["workspace_id"],
                    "document_id": document["id"],
                    "chunk_index": chunk["chunk_index"],
                    "content": chunk["content"],
                    "source_page": chunk.get("source_page"),
                    "source_label": chunk.get("source_label"),
                    "embedding": embeddings[idx],
                }
            )

        batch_size = 50
        for i in range(0, len(chunk_rows), batch_size):
            batch = chunk_rows[i : i + batch_size]
            supabase.table("document_chunks").insert(batch).execute()

        # 8. Mark document ready
        supabase.table("documents").update({"status": "ready"}).eq("id", document_id).execute()

        # 9. Record usage events
        supabase.table("usage_events").insert(
            [
                {
                    "workspace_id": document["workspace_id"],
                    "event_type": "chunk_created",
                    "quantity": len(chunks),
                    "metadata": {"document_id": document_id, "chunk_size": settings.CHUNK_SIZE},
                },
                {
                    "workspace_id": document["workspace_id"],
                    "event_type": "embedding_generated",
                    "quantity": len(chunks),
                    "metadata": {"document_id": document_id, "model": settings.EMBEDDING_MODEL},
                },
            ]
        ).execute()

        print(f"[Ingestion] Successfully processed document {document_id} ({len(chunks)} chunks).")

    except Exception as e:
        print(f"[Ingestion] Failed to process document {document_id}: {e}")
        supabase.table("documents").update(
            {
                "status": "failed",
                "error_message": str(e) or "An unexpected processing error occurred.",
            }
        ).eq("id", document_id).execute()
