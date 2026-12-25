from typing import Any, Dict, List, Optional
from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.core.config import settings


def chunk_text(
    text: str,
    chunk_size: Optional[int] = None,
    chunk_overlap: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """
    Splits plain input text into overlapping semantic chunks sized to fit
    the embedding model's token window without silent truncation.
    """
    if not text or not text.strip():
        return []

    return chunk_sections(
        [{"text": text, "source_page": None, "source_label": None}],
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
    )


def chunk_sections(
    sections: List[Dict[str, Any]],
    chunk_size: Optional[int] = None,
    chunk_overlap: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """
    Splits structured document sections (pages, slides, sheets, or blocks) into
    overlapping semantic chunks while preserving source_page and source_label metadata.
    Accounts for sticky tabular header_prefix length BEFORE splitting so combined chunks
    never overflow the embedding model's token budget.
    """
    target_size = chunk_size if chunk_size is not None else settings.CHUNK_SIZE
    target_overlap = chunk_overlap if chunk_overlap is not None else settings.CHUNK_OVERLAP
    if target_overlap >= target_size:
        target_overlap = max(0, target_size // 5)

    default_splitter = RecursiveCharacterTextSplitter(
        chunk_size=target_size,
        chunk_overlap=target_overlap,
        separators=["\n\n", "\n", ". ", "? ", "! ", "; ", ", ", " ", ""],
        length_function=len,
    )

    chunks: List[Dict[str, Any]] = []
    chunk_index = 0

    for section in sections:
        raw_text = str(section.get("text") or "").strip()
        if not raw_text:
            continue

        source_page = section.get("source_page")
        source_label = section.get("source_label")
        header_prefix = str(section.get("header_prefix") or "").strip()

        # Reserve header budget before splitting so prepending header_prefix never overflows target_size
        if header_prefix:
            max_header_len = max(40, target_size // 3)
            if len(header_prefix) > max_header_len:
                header_prefix = header_prefix[: max_header_len - 3].rstrip() + "..."

            effective_size = max(120, target_size - len(header_prefix) - 1)
            effective_overlap = min(target_overlap, max(0, effective_size // 4))
            splitter = RecursiveCharacterTextSplitter(
                chunk_size=effective_size,
                chunk_overlap=effective_overlap,
                separators=["\n\n", "\n", ". ", "? ", "! ", "; ", ", ", " ", ""],
                length_function=len,
            )
        else:
            splitter = default_splitter

        splits = splitter.split_text(raw_text)
        for piece in splits:
            cleaned = piece.strip()
            if not cleaned:
                continue

            if header_prefix and not cleaned.startswith(header_prefix):
                cleaned = f"{header_prefix}\n{cleaned}"

            chunks.append(
                {
                    "chunk_index": chunk_index,
                    "content": cleaned,
                    "source_page": source_page,
                    "source_label": source_label,
                }
            )
            chunk_index += 1

    return chunks
