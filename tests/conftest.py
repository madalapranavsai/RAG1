import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.api.auth import get_current_user
from app.core.limits import (
    chat_rate_limiter,
    upload_rate_limiter,
    eval_rate_limiter,
    auth_rate_limiter,
    workspace_rate_limiter,
)


def _reset_all_limiters():
    chat_rate_limiter.reset()
    upload_rate_limiter.reset()
    eval_rate_limiter.reset()
    auth_rate_limiter.reset()
    workspace_rate_limiter.reset()


@pytest.fixture
def client():
    """Returns a FastAPI TestClient and resets overrides & rate limiters cleanly."""
    _reset_all_limiters()
    yield TestClient(app)
    app.dependency_overrides.clear()
    _reset_all_limiters()


@pytest.fixture
def fake_user():
    return {
        "id": "user-1",
        "email": "tester@documind.ai",
        "workspace_id": "ws-alpha",
        "workspace_name": "Alpha Workspace",
        "role": "owner",
        "workspaces": [
            {"id": "ws-alpha", "name": "Alpha Workspace", "role": "owner"},
            {"id": "ws-beta", "name": "Beta Workspace", "role": "member"},
        ],
        "access_token": "mock-jwt-token",
    }


@pytest.fixture
def authed_client(client, fake_user):
    app.dependency_overrides[get_current_user] = lambda: fake_user
    return client
