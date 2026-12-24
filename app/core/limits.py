import threading
import time
from collections import defaultdict, deque
from typing import Deque, Dict
from fastapi import HTTPException, status

from app.core.config import settings
from app.core.supabase import get_admin_client


class SlidingWindowRateLimiter:
    """
    Thread-safe in-memory sliding-window rate limiter.
    Designed for single-instance free-tier deployments without requiring Redis.
    """

    def __init__(self, max_requests: int, window_seconds: int):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str) -> None:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._hits[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                retry_after = max(1, int(self.window_seconds - (now - bucket[0])))
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Rate limit exceeded. Please retry in {retry_after}s.",
                    headers={"Retry-After": str(retry_after)},
                )
            bucket.append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


chat_rate_limiter = SlidingWindowRateLimiter(max_requests=20, window_seconds=60)
upload_rate_limiter = SlidingWindowRateLimiter(max_requests=10, window_seconds=60)
eval_rate_limiter = SlidingWindowRateLimiter(max_requests=3, window_seconds=600)
auth_rate_limiter = SlidingWindowRateLimiter(max_requests=10, window_seconds=60)
workspace_rate_limiter = SlidingWindowRateLimiter(max_requests=10, window_seconds=60)


def enforce_document_quota(workspace_id: str) -> None:
    """Rejects uploads when the workspace has reached MAX_DOCUMENTS."""
    if not settings.ENFORCE_QUOTAS:
        return

    supabase = get_admin_client()
    docs_resp = (
        supabase.table("documents")
        .select("id", count="exact")
        .eq("workspace_id", workspace_id)
        .execute()
    )
    count = docs_resp.count if docs_resp.count is not None else len(docs_resp.data or [])
    if count >= settings.MAX_DOCUMENTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                f"Workspace document limit reached ({count}/{settings.MAX_DOCUMENTS}). "
                "Delete unused documents or upgrade your workspace tier."
            ),
        )


def enforce_token_quota(workspace_id: str) -> None:
    """Rejects new chat turns when the workspace has exhausted MAX_TOKENS."""
    if not settings.ENFORCE_QUOTAS:
        return

    supabase = get_admin_client()
    resp = (
        supabase.table("usage_events")
        .select("quantity")
        .eq("workspace_id", workspace_id)
        .eq("event_type", "token_used")
        .execute()
    )
    rows = resp.data if isinstance(resp.data, list) else []
    total_tokens = sum(int(r.get("quantity") or 0) for r in rows if isinstance(r, dict))
    if total_tokens >= settings.MAX_TOKENS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                f"Workspace token quota reached ({total_tokens:,}/{settings.MAX_TOKENS:,} tokens). "
                "Please raise MAX_TOKENS or switch workspaces."
            ),
        )
