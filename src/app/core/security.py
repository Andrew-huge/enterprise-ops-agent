"""Lightweight API token authentication and role extraction for RBAC demos."""

from __future__ import annotations

from fastapi import Depends, Header, HTTPException, status

from app.core.config import Settings, get_settings


def verify_api_token(
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> None:
    """Enforce Bearer token auth only when API_ACCESS_TOKEN is configured."""
    expected = settings.api_access_token.strip()
    if not expected:
        return
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Bearer token.",
        )
    provided = authorization.removeprefix("Bearer ").strip()
    if provided != expected:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid API access token.",
        )


def resolve_user_role(
    x_user_role: str | None = Header(default=None, alias="X-User-Role"),
    settings: Settings = Depends(get_settings),
) -> str:
    """Resolve and validate the caller's simulated enterprise role from `X-User-Role`."""
    policy = settings.load_policy()
    rbac = policy.get("rbac", {})
    default_role = str(rbac.get("default_role", "support_agent"))
    valid_roles = set(rbac.get("roles", {}).keys()) or {"viewer", "support_agent", "ops_admin"}
    candidate = (x_user_role or default_role).strip()
    if candidate not in valid_roles:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported X-User-Role '{candidate}'. Allowed: {sorted(valid_roles)}",
        )
    return candidate
