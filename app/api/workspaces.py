from typing import Any, Dict, List
from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool

from app.api.auth import get_current_user, _is_secure_request
from app.core.limits import workspace_rate_limiter
from app.core.supabase import get_admin_client

router = APIRouter(prefix="/api/workspaces", tags=["Workspaces"])


class CreateWorkspaceRequest(BaseModel):
    name: str = Field(min_length=2, max_length=80)


class AddMemberRequest(BaseModel):
    email: str
    role: str = Field(default="member", pattern="^(owner|member)$")


def _create_workspace_sync(user_id: str, name: str) -> Dict[str, Any]:
    supabase = get_admin_client()
    ws_resp = (
        supabase.table("workspaces")
        .insert({"name": name.strip(), "owner_id": user_id})
        .execute()
    )
    rows = ws_resp.data if isinstance(ws_resp.data, list) else []
    if not rows or not isinstance(rows[0], dict):
        raise HTTPException(status_code=500, detail="Failed to create workspace.")

    ws = rows[0]
    ws_id = str(ws["id"])

    supabase.table("workspace_members").insert(
        {"workspace_id": ws_id, "user_id": user_id, "role": "owner"}
    ).execute()

    return {"id": ws_id, "name": str(ws.get("name", name)), "role": "owner"}


def _add_member_sync(workspace_id: str, owner_id: str, email: str, role: str) -> Dict[str, Any]:
    supabase = get_admin_client()

    # Verify requester is workspace owner
    owner_check = (
        supabase.table("workspace_members")
        .select("role")
        .eq("workspace_id", workspace_id)
        .eq("user_id", owner_id)
        .execute()
    )
    owner_rows = owner_check.data if isinstance(owner_check.data, list) else []
    if not owner_rows or not isinstance(owner_rows[0], dict) or owner_rows[0].get("role") != "owner":
        raise HTTPException(status_code=403, detail="Only workspace owners can add members.")

    # Resolve target user by email in profiles
    prof_resp = (
        supabase.table("profiles")
        .select("user_id, email")
        .eq("email", email.strip().lower())
        .execute()
    )
    prof_rows = prof_resp.data if isinstance(prof_resp.data, list) else []
    if not prof_rows or not isinstance(prof_rows[0], dict):
        raise HTTPException(
            status_code=404,
            detail="No registered DocuMind user found with that email address.",
        )

    target_user_id = str(prof_rows[0]["user_id"])
    if target_user_id == owner_id:
        raise HTTPException(status_code=400, detail="Cannot modify your own workspace membership role.")
    supabase.table("workspace_members").upsert(
        {"workspace_id": workspace_id, "user_id": target_user_id, "role": role},
        on_conflict="workspace_id,user_id",
    ).execute()

    return {"success": True, "user_id": target_user_id, "email": email.strip().lower(), "role": role}


@router.get("")
async def list_workspaces(user: Dict[str, Any] = Depends(get_current_user)):
    """Lists all workspaces the authenticated user belongs to."""
    return {
        "active_workspace_id": user.get("workspace_id"),
        "workspaces": user.get("workspaces", []),
    }


@router.post("")
async def create_workspace(
    payload: CreateWorkspaceRequest,
    request: Request,
    response: Response,
    user: Dict[str, Any] = Depends(get_current_user),
):
    """Creates a new tenant workspace owned by the current user and activates it."""
    workspace_rate_limiter.check(f"ws:create:{user['id']}")
    ws = await run_in_threadpool(_create_workspace_sync, str(user["id"]), payload.name)
    response.set_cookie(
        key="dm_workspace_id",
        value=ws["id"],
        httponly=True,
        secure=_is_secure_request(request),
        samesite="lax",
        max_age=60 * 60 * 24 * 30,
    )
    return {"success": True, "workspace": ws}


@router.post("/{workspace_id}/switch")
async def switch_workspace(
    workspace_id: str,
    request: Request,
    response: Response,
    user: Dict[str, Any] = Depends(get_current_user),
):
    """Switches the user's active tenant workspace after verifying membership."""
    workspaces: List[Dict[str, Any]] = user.get("workspaces", [])
    target = next((w for w in workspaces if str(w.get("id")) == workspace_id), None)
    if not target:
        raise HTTPException(status_code=403, detail="You do not belong to the requested workspace.")

    response.set_cookie(
        key="dm_workspace_id",
        value=workspace_id,
        httponly=True,
        secure=_is_secure_request(request),
        samesite="lax",
        max_age=60 * 60 * 24 * 30,
    )
    return {"success": True, "workspace": target}


@router.post("/{workspace_id}/members")
async def add_workspace_member(
    workspace_id: str,
    payload: AddMemberRequest,
    user: Dict[str, Any] = Depends(get_current_user),
):
    """Adds an existing DocuMind user to a workspace (owner only)."""
    workspace_rate_limiter.check(f"ws:member:{user['id']}")
    return await run_in_threadpool(
        _add_member_sync,
        workspace_id,
        str(user["id"]),
        payload.email,
        payload.role,
    )
