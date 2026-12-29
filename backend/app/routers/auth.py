"""Local authentication and admin-only account management."""

from typing import Annotated, Literal

from app.security.audit import append_event
from app.security.auth import (
    PASSWORDS,
    TOKEN_MINUTES,
    LoginRateLimited,
    Principal,
    authenticate,
    create_user,
    get_current_user,
    issue_token,
    require_roles,
)
from app.security.storage import connect
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field

router = APIRouter()


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=1024)


class LoginResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class UserCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=12, max_length=1024)
    role: Literal["admin", "analyst", "viewer"]


class UserUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["admin", "analyst", "viewer"] | None = None
    enabled: bool | None = None


class PasswordResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: str = Field(min_length=12, max_length=1024)


class UserResponse(BaseModel):
    user_id: str
    username: str
    role: Literal["admin", "analyst", "viewer"]
    enabled: bool


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, request: Request) -> LoginResponse:
    client_ip = request.client.host if request.client else None
    try:
        principal = authenticate(payload.username, payload.password, client_ip)
    except LoginRateLimited as exc:
        raise HTTPException(
            status_code=429,
            detail="Login temporarily rate limited",
            headers={"Retry-After": "300"},
        ) from exc
    if principal is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return LoginResponse(
        access_token=issue_token(principal),
        expires_in=TOKEN_MINUTES * 60,
    )


@router.get("/me", response_model=UserResponse)
def me(principal: Annotated[Principal, Depends(get_current_user)]) -> UserResponse:
    return UserResponse(
        user_id=principal.user_id,
        username=principal.username,
        role=principal.role,
        enabled=True,
    )


@router.get("/users", response_model=list[UserResponse])
def list_users(
    _: Annotated[Principal, Depends(require_roles("admin"))],
) -> list[UserResponse]:
    with connect() as connection:
        rows = connection.execute(
            "SELECT user_id, username, role, enabled FROM users ORDER BY username"
        ).fetchall()
    return [UserResponse(**{**dict(row), "enabled": bool(row["enabled"])}) for row in rows]


@router.post("/users", response_model=UserResponse, status_code=201)
def add_user(
    payload: UserCreateRequest,
    principal: Annotated[Principal, Depends(require_roles("admin"))],
) -> UserResponse:
    try:
        created = create_user(
            payload.username,
            payload.password,
            payload.role,
            actor_id=principal.user_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return UserResponse(
        user_id=created.user_id,
        username=created.username,
        role=created.role,
        enabled=True,
    )


@router.patch("/users/{user_id}", response_model=UserResponse)
def update_user(
    user_id: str,
    payload: UserUpdateRequest,
    principal: Annotated[Principal, Depends(require_roles("admin"))],
) -> UserResponse:
    updates = payload.model_dump(exclude_unset=True)
    if not updates or all(value is None for value in updates.values()):
        raise HTTPException(status_code=422, detail="At least one field is required")
    if user_id == principal.user_id and updates.get("enabled") is False:
        raise HTTPException(status_code=400, detail="Cannot disable the current account")
    role = updates.get("role")
    enabled = int(updates["enabled"]) if updates.get("enabled") is not None else None
    with connect() as connection:
        cursor = connection.execute(
            "UPDATE users SET role = COALESCE(?, role), "
            "enabled = COALESCE(?, enabled) WHERE user_id = ?",
            (role, enabled, user_id),
        )
        if cursor.rowcount != 1:
            raise HTTPException(status_code=404, detail="User not found")
        row = connection.execute(
            "SELECT user_id, username, role, enabled FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        append_event(
            "auth.user_updated",
            actor_id=principal.user_id,
            target_ref=user_id,
            connection=connection,
        )
    return UserResponse(**{**dict(row), "enabled": bool(row["enabled"])})


@router.put("/users/{user_id}/password", status_code=204)
def reset_user_password(
    user_id: str,
    payload: PasswordResetRequest,
    principal: Annotated[Principal, Depends(require_roles("admin"))],
) -> None:
    with connect() as connection:
        cursor = connection.execute(
            "UPDATE users SET password_hash = ?, failed_attempts = 0, locked_until = NULL "
            "WHERE user_id = ?",
            (PASSWORDS.hash(payload.password), user_id),
        )
        if cursor.rowcount != 1:
            raise HTTPException(status_code=404, detail="User not found")
        append_event(
            "auth.user_password_reset",
            actor_id=principal.user_id,
            target_ref=user_id,
            connection=connection,
        )
