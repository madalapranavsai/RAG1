import io
import re
import uuid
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


def _iter_docx_blocks_in_order(doc: Any) -> List[str]:
    """
    Extracts DOCX paragraphs and tables in exact document reading order
    instead of dumping all tables after all body paragraphs.
    """
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    blocks: List[str] = []
    body = doc.element.body
    for child in body.iterchildren():
        if isinstance(child, CT_P):
            para = Paragraph(child, doc)
            text = para.text.strip()
            if text:
                blocks.append(text)
        elif isinstance(child, CT_Tbl):
            table = Table(child, doc)
            table_rows: List[str] = []
            for row in table.rows:
                row_cells = [cell.text.strip().replace("\n", " ") for cell in row.cells if cell.text.strip()]
                if row_cells:
                    table_rows.append(" | ".join(row_cells))
            if table_rows:
                blocks.append("\n".join(table_rows))
    return blocks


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

    # Reject legacy binary .xls explicitly (openpyxl only parses OOXML .xlsx)
    if fn_lower.endswith(".xls") and not fn_lower.endswith(".xlsx"):
        raise ValueError(
            "Legacy binary .xls spreadsheets are not supported. Please convert to .xlsx or .csv and re-upload."
        )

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

    # 2. Microsoft Word Documents (.docx) — preserves interleaved paragraph & table reading order
    elif "wordprocessingml" in mime_type or fn_lower.endswith(".docx"):
        validate_zip_archive_bytes(file_bytes)
        import docx

        doc = docx.Document(io.BytesIO(file_bytes))
        blocks = _iter_docx_blocks_in_order(doc)
        combined = _normalize_whitespace("\n\n".join(blocks))
        if combined:
            sections.append({"text": combined, "source_page": None, "source_label": "Document"})

    # 3. Excel Spreadsheets (.xlsx) — sheet-indexed with sticky header row
    elif "spreadsheetml" in mime_type or fn_lower.endswith(".xlsx"):
        validate_zip_archive_bytes(file_bytes)
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True, read_only=True)
        try:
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
                            "header_prefix": (
                                f"[Sheet: {sheetname}] {header_row}"
                                if header_row
                                else f"[Sheet: {sheetname}]"
                            ),
                        }
                    )
        finally:
            wb.close()

    # 4. PowerPoint Presentations (.pptx) — text shapes, embedded tables, AND speaker notes
    elif "presentationml" in mime_type or fn_lower.endswith(".pptx"):
        validate_zip_archive_bytes(file_bytes)
        import pptx

        prs = pptx.Presentation(io.BytesIO(file_bytes))
        for s_idx, slide in enumerate(prs.slides, 1):
            slide_parts: List[str] = []
            for shape in slide.shapes:
                if getattr(shape, "has_table", False):
                    table_rows: List[str] = []
                    for row in shape.table.rows:
                        cells = [cell.text.strip().replace("\n", " ") for cell in row.cells if cell.text.strip()]
                        if cells:
                            table_rows.append(" | ".join(cells))
                    if table_rows:
                        slide_parts.append("\n".join(table_rows))
                elif hasattr(shape, "text") and shape.text.strip():
                    slide_parts.append(shape.text.strip())

            # Include speaker notes when present
            if getattr(slide, "has_notes_slide", False) and slide.notes_slide and slide.notes_slide.notes_text_frame:
                notes_text = slide.notes_slide.notes_text_frame.text.strip()
                if notes_text:
                    slide_parts.append(f"[Speaker Notes] {notes_text}")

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
    embed them in batches, and swap chunks safely (insert new batch before deleting old
    chunks so mid-batch failures never leave a document partially empty).
    """
    supabase = get_admin_client()
    ingestion_run_id = str(uuid.uuid4())
    inserted_ids: List[str] = []
    document: Dict[str, Any] | None = None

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

        # 6. Generate dense vector embeddings in bounded batches
        chunk_contents = [c["content"] for c in chunks]
        embeddings = generate_embeddings(chunk_contents)

        # 7. Snapshot existing chunk IDs before inserting the new generation
        existing_resp = (
            supabase.table("document_chunks")
            .select("id")
            .eq("document_id", document["id"])
            .eq("workspace_id", document["workspace_id"])
            .execute()
        )
        old_chunk_ids = [
            str(r["id"])
            for r in (existing_resp.data if isinstance(existing_resp.data, list) else [])
            if isinstance(r, dict) and r.get("id")
        ]

        # 8. Insert new chunks first (with pre-generated UUIDs so partial failure rolls back cleanly)
        chunk_rows: List[Dict[str, Any]] = []
        for idx, chunk in enumerate(chunks):
            cid = str(uuid.uuid4())
            inserted_ids.append(cid)
            chunk_rows.append(
                {
                    "id": cid,
                    "workspace_id": document["workspace_id"],
                    "document_id": document["id"],
                    "chunk_index": chunk["chunk_index"],
                    "content": chunk["content"],
                    "source_page": chunk.get("source_page"),
                    "source_label": chunk.get("source_label"),
                    "embedding": embeddings[idx],
                    "metadata": {"ingestion_run_id": ingestion_run_id},
                }
            )

        batch_size = 50
        for i in range(0, len(chunk_rows), batch_size):
            batch = chunk_rows[i : i + batch_size]
            supabase.table("document_chunks").insert(batch).execute()

        # 9. Only remove superseded old chunks AFTER all new batches succeeded
        if old_chunk_ids:
            for i in range(0, len(old_chunk_ids), 100):
                supabase.table("document_chunks").delete().eq(
                    "workspace_id", document["workspace_id"]
                ).in_("id", old_chunk_ids[i : i + 100]).execute()

        # 10. Mark document ready
        supabase.table("documents").update({"status": "ready"}).eq("id", document_id).execute()

        # 11. Record usage events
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
        # Roll back any partially inserted chunks from this failed run so old index remains intact
        if inserted_ids and document is not None:
            try:
                for i in range(0, len(inserted_ids), 100):
                    supabase.table("document_chunks").delete().eq(
                        "workspace_id", document["workspace_id"]
                    ).in_("id", inserted_ids[i : i + 100]).execute()
            except Exception:
                pass

        print(f"[Ingestion] Failed to process document {document_id}: {e}")
        supabase.table("documents").update(
            {
                "status": "failed",
                "error_message": str(e) or "An unexpected processing error occurred.",
            }
        ).eq("id", document_id).execute()
