from app.services.ingestion import extract_sections_from_bytes, extract_text_from_bytes
from app.services.chunker import chunk_sections, chunk_text


def test_csv_extraction_and_sticky_header_chunking():
    rows = ["Division,FY23,FY24"] + [f"Unit_{i},{100 + i},{130 + i}" for i in range(60)]
    csv_bytes = "\n".join(rows).encode("utf-8")

    sections = extract_sections_from_bytes(csv_bytes, "text/csv", "financials.csv")
    assert len(sections) == 1
    assert sections[0]["source_label"] == "CSV Table"
    assert sections[0]["source_page"] == 1

    chunks = chunk_sections(sections, chunk_size=300, chunk_overlap=50)
    assert len(chunks) > 2
    assert all("Division | FY23 | FY24" in c["content"] for c in chunks)
    assert all(c["source_label"] == "CSV Table" for c in chunks)


def test_html_extraction_strips_script_and_style():
    html = b"""
    <html>
      <head><style>body { color: red; }</style></head>
      <body>
        <h1>DocuMind Spec</h1>
        <script>alert('xss')</script>
        <p>Tenant isolation via workspace_id.</p>
      </body>
    </html>
    """
    sections = extract_sections_from_bytes(html, "text/html", "spec.html")
    assert len(sections) == 1
    text = sections[0]["text"]
    assert "DocuMind Spec" in text
    assert "Tenant isolation via workspace_id." in text
    assert "alert" not in text
    assert "color: red" not in text


def test_json_extraction_and_embedding_aligned_default_chunk_size():
    payload = ('{"policy": "' + ("alpha beta gamma " * 120) + '"}').encode("utf-8")
    raw = extract_text_from_bytes(payload, "application/json", "policy.json")
    chunks = chunk_text(raw)
    assert len(chunks) >= 2
    # Default chunk_size=900 ensures zero silent MiniLM 256-token truncation
    assert all(len(c["content"]) <= 950 for c in chunks)
