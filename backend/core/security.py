import hashlib
import hmac
import json
import os
import time
import uuid
from backend.repositories.user_repository import UserRepository
from datetime import datetime, timedelta, timezone
from typing import Optional, List, Tuple
from jose import jwt, JWTError
import bcrypt
from config.settings import settings
from fastapi import Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

_REVOKED_REFRESH_JTIS: set[str] = set()

DEMO_ACCOUNT_EMAILS = frozenset({
    "buyer@agrinegotiator.com",
    "farmer@agrinegotiator.com",
    "transport@agrinegotiator.com",
    "warehouse@agrinegotiator.com",
    "processor@agrinegotiator.com",
    "admin@agrinegotiator.com",
})


def is_production_env() -> bool:
    return os.getenv("ENVIRONMENT", getattr(settings, "ENVIRONMENT", "development")).strip().lower() == "production"


def is_demo_auth_enabled() -> bool:
    """Allow demo sign-in in non-production environments, or only if explicitly opted in."""
    allow_flag = os.getenv("ALLOW_DEMO_AUTH", str(getattr(settings, "ALLOW_DEMO_AUTH", False))).strip().lower() in {"1", "true", "yes"}
    if allow_flag:
        return True
    return not is_production_env()

# Setup Bearer security scheme
security_bearer = HTTPBearer()
security_bearer_optional = HTTPBearer(auto_error=False)


class AwaitableStr(str):
    def __await__(self):
        async def _resolve():
            return str(self)
        return _resolve().__await__()


class AwaitableBool:
    def __init__(self, val: bool):
        self._val = bool(val)
    def __bool__(self):
        return self._val
    def __eq__(self, other):
        return self._val == bool(other)
    def __await__(self):
        async def _resolve():
            return self._val
        return _resolve().__await__()


def hash_password(password: str) -> AwaitableStr:
    """Encrypt password string using Bcrypt. Supports both sync and await."""
    salt = bcrypt.gensalt()
    hashed = bcrypt.hashpw(password.encode('utf-8'), salt).decode('utf-8')
    return AwaitableStr(hashed)


def verify_password(plain_password: str, hashed_password: str) -> AwaitableBool:
    """Check plain password against stored hash. Supports both sync and await."""
    try:
        res = bcrypt.checkpw(plain_password.encode('utf-8'), hashed_password.encode('utf-8'))
    except Exception:
        res = False
    return AwaitableBool(res)


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> AwaitableStr:
    """Sign JWT access token payload with secret signing key. Supports both sync and await."""
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire, "token_type": "access"})
    encoded_jwt = jwt.encode(to_encode, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    return AwaitableStr(encoded_jwt)


def create_refresh_token(data: dict, expires_delta: Optional[timedelta] = None) -> AwaitableStr:
    """Sign JWT refresh token payload with secret signing key and unique jti."""
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(days=7)
    to_encode.update({"exp": expire, "token_type": "refresh", "jti": uuid.uuid4().hex})
    encoded_jwt = jwt.encode(to_encode, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    return AwaitableStr(encoded_jwt)


async def revoke_refresh_jti(jti: Optional[str], exp: Optional[int] = None) -> None:
    """Record a refresh token jti as revoked (Redis + local process fallback)."""
    if not jti:
        return
    _REVOKED_REFRESH_JTIS.add(jti)
    try:
        from backend.core.redis import redis_manager
        if redis_manager.client:
            ttl = max(60, int(exp - time.time())) if exp else 7 * 86400
            await redis_manager.client.setex(f"revoked:refresh:{jti}", ttl, "1")
    except Exception:
        pass


async def is_refresh_jti_revoked(jti: Optional[str]) -> bool:
    """Return True if a refresh token jti has been revoked."""
    if not jti:
        return False
    if jti in _REVOKED_REFRESH_JTIS:
        return True
    try:
        from backend.core.redis import redis_manager
        if redis_manager.client:
            val = await redis_manager.client.get(f"revoked:refresh:{jti}")
            return bool(val)
    except Exception:
        pass
    return False


def _contract_signing_key() -> bytes:
    secret = os.getenv("CONTRACT_SIGNING_SECRET") or settings.JWT_SECRET_KEY
    return str(secret).encode("utf-8")


def sign_contract_payload(contract_data: dict) -> Tuple[str, str]:
    """Compute canonical SHA-256 contract_hash and keyed HMAC-SHA256 contract_signature."""
    canonical_bytes = json.dumps(contract_data, sort_keys=True, default=str).encode("utf-8")
    contract_hash = hashlib.sha256(canonical_bytes).hexdigest()
    sig_hex = hmac.new(_contract_signing_key(), canonical_bytes, hashlib.sha256).hexdigest()
    return contract_hash, f"0x{sig_hex}"


def verify_contract_signature(
    contract_data: dict,
    contract_hash: Optional[str],
    contract_signature: Optional[str] = None,
) -> bool:
    """Verify canonical SHA-256 hash and optional HMAC-SHA256 signature against contract_data."""
    if not isinstance(contract_data, dict) or not contract_hash:
        return False
    expected_hash, expected_sig = sign_contract_payload(contract_data)
    actual_hash = str(contract_hash).lower()
    if actual_hash.startswith("0x"):
        actual_hash = actual_hash[2:]
    if not hmac.compare_digest(expected_hash.lower(), actual_hash):
        return False
    if contract_signature is not None:
        return hmac.compare_digest(expected_sig, str(contract_signature))
    return True


async def verify_token(token: str) -> Optional[dict]:
    """Parse and validate JWT access token signature and expiration."""
    try:
        if token == "mock_token":
            # Strictly forbid mock tokens in production regardless of flags
            if is_production_env():
                return None
            # Guarded mock token allowed only when ALLOW_MOCK_AUTH is explicitly set in non-production
            allow_mock = os.getenv("ALLOW_MOCK_AUTH", str(getattr(settings, "ALLOW_MOCK_AUTH", False))).strip().lower() in {"1", "true", "yes"}
            if allow_mock:
                return {"sub": "U_0000", "role": "buyer", "email": "demo@farmgenai.com"}
            return None
        payload = jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
        if payload.get("token_type") == "refresh":
            return None
        return payload
    except JWTError:
        return None


async def verify_refresh_token(token: str) -> Optional[dict]:
    """Parse and validate a JWT refresh token (rejects access or malformed tokens)."""
    if not token:
        return None
    try:
        payload = jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
        if payload.get("token_type") != "refresh" or not payload.get("sub"):
            return None
        return payload
    except JWTError:
        return None


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security_bearer),
) -> dict:
    """FastAPI Dependency to retrieve the currently authenticated user payload from JWT.
    Enriches the payload with role from the database."""
    token = credentials.credentials
    payload = await verify_token(token)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token.")

    # Enrich with DB role if not already present in token
    if "role" not in payload or not payload.get("role"):
        try:
            from database.db import Database
            user = await UserRepository.get_by_id(payload.get("sub", ""))
            if user:
                payload["role"] = user.get("role", "farmer")
        except Exception:
            pass

    if "user_id" not in payload and "sub" in payload:
        payload["user_id"] = payload["sub"]

    return payload


async def get_current_user_optional(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security_bearer_optional),
) -> Optional[dict]:
    """FastAPI Dependency for optional authentication. Returns None if credentials missing/invalid."""
    if not credentials or not credentials.credentials:
        return None
    try:
        return await verify_token(credentials.credentials)
    except Exception:
        return None


def require_role(*allowed_roles: str):
    """
    FastAPI dependency factory for Role-Based Access Control (RBAC).

    Usage:
        @router.get("/admin")
        async def admin_endpoint(user: dict = Depends(require_role("admin"))):
            ...
    """
    async def _check(current_user: dict = Depends(get_current_user)) -> dict:
        user_role = current_user.get("role", "")
        if user_role not in allowed_roles:
            raise HTTPException(
                status_code=403,
                detail=f"Access denied. Required roles: {list(allowed_roles)}. Your role: {user_role}.",
            )
        return current_user
    return _check


def require_any_role(roles: List[str]):
    """Alias for require_role that accepts a list."""
    return require_role(*roles)


