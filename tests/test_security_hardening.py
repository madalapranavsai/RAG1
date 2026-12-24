import io
import zipfile
from unittest.mock import MagicMock, patch
import pytest

from app.main import _resolve_safe_spa_file
from app.core.supabase import get_supabase_client
from app.services.ingestion import validate_zip_archive_bytes


def test_spa_static_resolver_blocks_path_traversal():
    assert _resolve_safe_spa_file("../../.env") is None
    assert _resolve_safe_spa_file("/etc/passwd") is None
    assert _resolve_safe_spa_file("..\\..\\.env") is None
    assert _resolve_safe_spa_file("index.html\x00.png") is None


def test_security_headers_and_request_id_sanitization(client):
    malicious_req_id = 'abc", "injected": true\nnext'
    resp = client.get("/health", headers={"X-Request-ID": malicious_req_id})
    assert resp.status_code == 200
    assert resp.headers["X-Request-ID"] != malicious_req_id
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in resp.headers.get("Content-Security-Policy", "")
    assert resp.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"


def test_csrf_blocks_cross_site_cookie_mutations(authed_client):
    authed_client.cookies.set("sb_access_token", "dummy-cookie")

    resp_origin = authed_client.post(
        "/api/workspaces/ws-beta/switch",
        headers={"Origin": "https://evil.example"},
    )
    assert resp_origin.status_code == 403

    resp_sec_fetch = authed_client.post(
        "/api/workspaces/ws-beta/switch",
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert resp_sec_fetch.status_code == 403

    # Same-origin request succeeds
    resp_ok = authed_client.post(
        "/api/workspaces/ws-beta/switch",
        headers={"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"},
    )
    assert resp_ok.status_code == 200


def test_supabase_anon_client_fails_closed_without_service_role_escalation():
    with patch("app.core.supabase.settings") as mock_settings:
        mock_settings.SUPABASE_URL = "https://example.supabase.co"
        mock_settings.SUPABASE_ANON_KEY = ""
        mock_settings.SUPABASE_SERVICE_ROLE_KEY = "super-secret-service-role"
        with pytest.raises(ValueError, match="SUPABASE_ANON_KEY"):
            get_supabase_client()


def test_upload_rejects_spoofed_pdf_magic_bytes_and_bad_filenames(authed_client):
    with patch("app.api.documents.enforce_document_quota", return_value=None):
        resp_fake_pdf = authed_client.post(
            "/api/documents/upload",
            files={"file": ("report.pdf", b"<html><script>alert(1)</script></html>", "application/pdf")},
        )
        assert resp_fake_pdf.status_code == 400
        assert "PDF" in resp_fake_pdf.json()["detail"]

        resp_bad_name = authed_client.post(
            "/api/documents/upload",
            files={"file": ("../secret.txt", b"hello world", "text/plain")},
        )
        assert resp_bad_name.status_code == 400


def test_zip_bomb_guard_blocks_oversized_uncompressed_ooxml():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        # 55MB of zeros compresses to ~55KB — classic zip bomb
        zf.writestr("xl/sheet1.xml", b"0" * (55 * 1024 * 1024))

    with pytest.raises(ValueError, match="50MB"):
        validate_zip_archive_bytes(buf.getvalue())


def test_auth_login_rate_limits_and_hides_internal_errors(client):
    with patch("app.api.auth._sign_in_sync", side_effect=RuntimeError("internal pg connection detail")):
        for _ in range(10):
            resp = client.post("/api/auth/login", json={"email": "victim@example.com", "password": "wrong"})
            assert resp.status_code == 401
            assert "internal pg" not in resp.text

        # 11th attempt hits auth_rate_limiter -> 429
        resp_limited = client.post("/api/auth/login", json={"email": "victim@example.com", "password": "wrong"})
        assert resp_limited.status_code == 429


def test_chat_list_and_verify_enforces_user_id_isolation(authed_client):
    mock_sb = MagicMock()
    query = mock_sb.table.return_value.select.return_value
    query.eq.return_value.eq.return_value.order.return_value.execute.return_value.data = []

    with patch("app.api.chat.get_admin_client", return_value=mock_sb):
        resp = authed_client.get("/api/chat/sessions")
        assert resp.status_code == 200

    # Verify BOTH workspace_id and user_id filters were applied
    first_eq = query.eq.call_args_list[0][0]
    second_eq = query.eq.return_value.eq.call_args_list[0][0]
    assert {first_eq, second_eq} == {("workspace_id", "ws-alpha"), ("user_id", "user-1")}
