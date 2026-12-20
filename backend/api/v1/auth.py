import os
from typing import Optional
from fastapi import APIRouter, Body, Cookie, Depends, HTTPException, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from backend.db.session import AsyncSessionLocal
from backend.db.models.schema import DBUser
from backend.repositories.user_repository import UserRepository
from backend.services.security import verify_password, create_access_token
from backend.core.security import (
    create_refresh_token,
    verify_refresh_token,
    get_current_user,
    revoke_refresh_jti,
    is_refresh_jti_revoked,
    DEMO_ACCOUNT_EMAILS,
    is_demo_auth_enabled,
)
from backend.schemas.auth_model import SignupRequest, LoginRequest
from pydantic import BaseModel

router = APIRouter()
_optional_bearer = HTTPBearer(auto_error=False)


async def get_db():
    async with AsyncSessionLocal() as session:
        yield session


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: Optional[str] = None
    token_type: str
    user: dict


class RefreshRequest(BaseModel):
    refresh_token: Optional[str] = None


def _set_refresh_cookie(response: Response, refresh_token: str) -> None:
    response.set_cookie(
        key="refresh_token",
        value=refresh_token,
        httponly=True,
        samesite="lax",
        max_age=7 * 24 * 3600,
    )


@router.post("/register", response_model=TokenResponse)
@router.post("/signup", response_model=TokenResponse)
async def register(request: SignupRequest, response: Response, db: AsyncSession = Depends(get_db)):
    repo = UserRepository(db)
    if await repo.get_by_email(request.email):
        raise HTTPException(status_code=400, detail="Email already registered")

    user = await repo.create(request)
    token = await create_access_token({"sub": user.id, "role": user.role})
    refresh_token = await create_refresh_token({"sub": user.id, "role": user.role})
    _set_refresh_cookie(response, str(refresh_token))
    return {
        "access_token": token,
        "refresh_token": str(refresh_token),
        "token_type": "bearer",
        "user": {
            "id": user.id,
            "email": user.email,
            "role": user.role,
            "full_name": user.full_name,
            "name": user.full_name,
            "buyer_persona": getattr(request, "buyer_persona", "food_processing"),
            "business_name": getattr(request, "business_name", user.full_name),
            "fssai_license": getattr(request, "fssai_license", ""),
            "gstin": getattr(request, "gstin", ""),
            "mandi_license": getattr(request, "mandi_license", ""),
            "processing_capacity": getattr(request, "processing_capacity", "")
        }
    }


@router.get("/config")
async def auth_config():
    return {
        "demo_auth_enabled": is_demo_auth_enabled(),
        "environment": os.getenv("ENVIRONMENT", "development"),
    }


@router.post("/login", response_model=TokenResponse)
async def login(request: LoginRequest, response: Response, db: AsyncSession = Depends(get_db)):
    email_norm = (request.email or "").strip().lower()
    if email_norm in DEMO_ACCOUNT_EMAILS and not is_demo_auth_enabled():
        raise HTTPException(
            status_code=403,
            detail="Demo sign-in accounts are disabled in production. Use a registered account or set ALLOW_DEMO_AUTH=true for non-production testing.",
        )

    repo = UserRepository(db)
    user = await repo.get_by_email(request.email)

    pwd_hash = getattr(user, "password", None) or getattr(user, "hashed_password", "")
    if not user or not await verify_password(request.password, pwd_hash):
        raise HTTPException(status_code=400, detail="Invalid email or password")

    token = await create_access_token({"sub": user.id, "role": user.role})
    refresh_token = await create_refresh_token({"sub": user.id, "role": user.role})
    _set_refresh_cookie(response, str(refresh_token))
    return {
        "access_token": token,
        "refresh_token": str(refresh_token),
        "token_type": "bearer",
        "user": {
            "id": user.id,
            "user_id": user.id,
            "email": user.email,
            "role": user.role,
            "full_name": user.full_name or "Buyer",
            "name": user.full_name or "Buyer",
            "buyer_persona": "food_processing",
            "business_name": user.full_name or "Agro Business",
            "fssai_license": "",
            "gstin": "",
            "mandi_license": "",
            "processing_capacity": ""
        }
    }


@router.post("/refresh")
async def refresh_token(
    response: Response,
    body: Optional[RefreshRequest] = Body(default=None),
    refresh_cookie: Optional[str] = Cookie(default=None, alias="refresh_token"),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_optional_bearer),
    db: AsyncSession = Depends(get_db),
):
    raw_token = (
        (body.refresh_token if body and body.refresh_token else None)
        or refresh_cookie
        or (credentials.credentials if credentials and credentials.credentials else None)
    )
    payload = await verify_refresh_token(raw_token)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token",
        )

    jti = payload.get("jti")
    if jti and await is_refresh_jti_revoked(jti):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has been revoked",
        )

    user_id = payload["sub"]
    res = await db.execute(select(DBUser).where(DBUser.user_id == user_id))
    db_user = res.scalars().first()
    if not db_user or getattr(db_user, "verification_status", "") == "DEACTIVATED":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or deactivated",
        )

    if jti:
        await revoke_refresh_jti(jti, payload.get("exp"))

    new_access = await create_access_token({"sub": db_user.user_id, "role": db_user.role})
    new_refresh = await create_refresh_token({"sub": db_user.user_id, "role": db_user.role})
    _set_refresh_cookie(response, str(new_refresh))
    return {
        "access_token": new_access,
        "refresh_token": str(new_refresh),
        "token_type": "bearer",
    }


@router.post("/logout")
async def logout(
    response: Response,
    body: Optional[RefreshRequest] = Body(default=None),
    refresh_cookie: Optional[str] = Cookie(default=None, alias="refresh_token"),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_optional_bearer),
):
    raw_token = (
        (body.refresh_token if body and body.refresh_token else None)
        or refresh_cookie
        or (credentials.credentials if credentials and credentials.credentials else None)
    )
    if raw_token:
        payload = await verify_refresh_token(raw_token)
        if payload and payload.get("jti"):
            await revoke_refresh_jti(payload["jti"], payload.get("exp"))
    response.delete_cookie("refresh_token")
    return {"status": "success", "message": "Logged out successfully"}


@router.get("/me")
async def get_me(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    user_id = current_user.get("sub") or current_user.get("user_id")
    res = await db.execute(select(DBUser).where(DBUser.user_id == user_id))
    db_user = res.scalars().first()
    if not db_user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    return {
        "id": db_user.user_id,
        "user_id": db_user.user_id,
        "email": db_user.email,
        "name": db_user.name,
        "role": db_user.role,
        "verification_status": db_user.verification_status,
    }


