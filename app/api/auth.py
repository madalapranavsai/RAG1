import logging
from typing import Optional, Dict, Any
from pydantic import BaseModel
from fastapi import APIRouter, Request, HTTPException, Depends, status, Form, Response
from fastapi.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.limits import auth_rate_limiter
from app.core.supabase import get_admin_client, get_supabase_client

logger = logging.getLogger("documind.auth")

router = APIRouter(prefix="/api/auth", tags=["Auth"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    return (request.client.host if request.client else "unknown")[:64]


class AuthCredentials(BaseModel):
    email: str
    password: str


def _is_secure_request(request: Request) -> bool:
    """Returns True when cookies should be marked Secure (HTTPS or production)."""
    forwarded_proto = request.headers.get("x-forwarded-proto", "").lower()
    return (
        settings.ENVIRONMENT.lower() == "production"
        or request.url.scheme == "https"
        or forwarded_proto == "https"
    )


def _resolve_user_from_token(token: str, preferred_workspace_id: Optional[str] = None) -> Dict[str, Any]:
    """Synchronously validates a Supabase JWT and resolves active + available workspaces."""
    supabase = get_supabase_client(access_token=token)
    user_resp = supabase.auth.get_user(token)
    if not user_resp or not user_resp.user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session token.")

    user = user_resp.user

    admin = get_admin_client()
    memberships_resp = admin.table("workspace_members").select(
        "workspace_id, role, workspaces(id, name)"
    ).eq("user_id", user.id).execute()

    raw_memberships = memberships_resp.data if isinstance(memberships_resp.data, list) else []
    memberships = [m for m in raw_memberships if isinstance(m, dict)]

    workspaces_list = []
    for m in memberships:
        ws_info = m.get("workspaces")
        ws_name = str(ws_info.get("name", "Personal Workspace")) if isinstance(ws_info, dict) else "Personal Workspace"
        if m.get("workspace_id"):
            workspaces_list.append(
                {
                    "id": str(m["workspace_id"]),
                    "name": ws_name,
                    "role": str(m.get("role", "member")),
                }
            )

    active_membership = None
    if preferred_workspace_id:
        active_membership = next(
            (m for m in memberships if str(m.get("workspace_id")) == preferred_workspace_id),
            None,
        )
    if active_membership is None and memberships:
        active_membership = memberships[0]

    workspace_id = str(active_membership["workspace_id"]) if (active_membership and active_membership.get("workspace_id")) else None
    ws_info = active_membership.get("workspaces") if active_membership else None
    workspace_name = (
        str(ws_info.get("name", "Personal Workspace"))
        if isinstance(ws_info, dict)
        else "Personal Workspace"
    )

    return {
        "id": user.id,
        "email": user.email,
        "workspace_id": workspace_id,
        "workspace_name": workspace_name,
        "role": active_membership.get("role", "member") if active_membership else "member",
        "workspaces": workspaces_list,
        "access_token": token,
    }


async def get_current_user(request: Request) -> Dict[str, Any]:
    """
    Dependency that extracts the logged-in user from Bearer header or cookies
    and resolves the active workspace (validated against workspace_members).
    """
    token = None
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        token = auth_header.split(" ", 1)[1].strip()
    elif "sb_access_token" in request.cookies:
        token = request.cookies.get("sb_access_token")

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated. Please log in.",
        )

    preferred_ws = (
        request.headers.get("X-Workspace-Id")
        or request.cookies.get("dm_workspace_id")
        or None
    )

    try:
        return await run_in_threadpool(_resolve_user_from_token, token, preferred_ws)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Authentication error: {str(e)}",
        )


@router.get("/me")
async def get_me(user: Dict[str, Any] = Depends(get_current_user)):
    return {
        "id": user["id"],
        "email": user["email"],
        "workspace_id": user["workspace_id"],
        "workspace_name": user["workspace_name"],
        "role": user["role"],
        "workspaces": user.get("workspaces", []),
    }


def _sign_in_sync(email: str, password: str) -> Any:
    supabase = get_supabase_client()
    return supabase.auth.sign_in_with_password({"email": email, "password": password})


def _sign_up_sync(email: str, password: str) -> Any:
    supabase = get_supabase_client()
    return supabase.auth.sign_up({"email": email, "password": password})


@router.post("/login")
async def login(
    response: Response,
    request: Request,
    email: Optional[str] = Form(None),
    password: Optional[str] = Form(None),
):
    req_email = email
    req_password = password
    if not req_email or not req_password:
        try:
            body = await request.json()
            if isinstance(body, dict):
                req_email = body.get("email")
                req_password = body.get("password")
        except Exception:
            pass

    if not req_email or not req_password:
        raise HTTPException(status_code=400, detail="Email and password are required.")

    normalized_email = req_email.strip().lower()
    auth_rate_limiter.check(f"login:ip:{_client_ip(request)}")
    auth_rate_limiter.check(f"login:email:{normalized_email}")

    try:
        auth_resp = await run_in_threadpool(_sign_in_sync, normalized_email, req_password)
        if not auth_resp or not auth_resp.session:
            raise HTTPException(status_code=401, detail="Invalid email or password.")

        token = auth_resp.session.access_token
        response.set_cookie(
            key="sb_access_token",
            value=token,
            httponly=True,
            secure=_is_secure_request(request),
            samesite="lax",
            max_age=60 * 60 * 24 * 7,
        )
        return {"success": True}
    except HTTPException:
        raise
    except Exception as e:
        logger.warning("Login failed for %s: %s", normalized_email, e)
        raise HTTPException(status_code=401, detail="Invalid email or password.")


@router.post("/signup")
async def signup(
    response: Response,
    request: Request,
    email: Optional[str] = Form(None),
    password: Optional[str] = Form(None),
):
    req_email = email
    req_password = password
    if not req_email or not req_password:
        try:
            body = await request.json()
            if isinstance(body, dict):
                req_email = body.get("email")
                req_password = body.get("password")
        except Exception:
            pass

    if not req_email or not req_password:
        raise HTTPException(status_code=400, detail="Email and password are required.")
    if len(req_password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters.")

    normalized_email = req_email.strip().lower()
    auth_rate_limiter.check(f"signup:ip:{_client_ip(request)}")

    try:
        auth_resp = await run_in_threadpool(_sign_up_sync, normalized_email, req_password)

        if not auth_resp or not auth_resp.user:
            raise HTTPException(status_code=400, detail="Registration failed.")

        token = auth_resp.session.access_token if auth_resp.session else None
        if token:
            response.set_cookie(
                key="sb_access_token",
                value=token,
                httponly=True,
                secure=_is_secure_request(request),
                samesite="lax",
                max_age=60 * 60 * 24 * 7,
            )
        return {
            "success": True,
            "message": "Account registered successfully!",
            "session_active": bool(token),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.warning("Signup failed for %s: %s", normalized_email, e)
        raise HTTPException(status_code=400, detail="Registration could not be completed.")


@router.post("/logout")
async def logout(request: Request, response: Response):
    is_secure = _is_secure_request(request)
    response.delete_cookie(
        key="sb_access_token",
        httponly=True,
        secure=is_secure,
        samesite="lax",
    )
    response.delete_cookie(
        key="dm_workspace_id",
        httponly=True,
        secure=is_secure,
        samesite="lax",
    )
    return {"success": True}
