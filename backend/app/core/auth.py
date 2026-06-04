"""Auth0 JWT validation."""

from typing import Any

import httpx
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt

from app.core.config import Settings, get_settings
from app.core.logging_config import get_logger

logger = get_logger(__name__)
security = HTTPBearer(auto_error=False)

_jwks_cache: dict[str, Any] | None = None


async def _fetch_jwks(settings: Settings) -> dict[str, Any]:
    global _jwks_cache
    if _jwks_cache is not None:
        return _jwks_cache

    if not settings.auth0_domain:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Auth0 domain not configured",
        )

    url = f"https://{settings.auth0_domain}/.well-known/jwks.json"
    async with httpx.AsyncClient() as client:
        response = await client.get(url, timeout=10.0)
        response.raise_for_status()
        _jwks_cache = response.json()
        return _jwks_cache


def _get_rsa_key(token: str, jwks: dict[str, Any]) -> dict[str, str]:
    try:
        unverified_header = jwt.get_unverified_header(token)
    except JWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token header",
        ) from exc

    kid = unverified_header.get("kid")
    for key in jwks.get("keys", []):
        if key.get("kid") == kid:
            return {
                "kty": key["kty"],
                "kid": key["kid"],
                "use": key["use"],
                "n": key["n"],
                "e": key["e"],
            }

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Unable to find appropriate key",
    )


async def verify_token(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    if settings.auth0_skip_verification:
        return {"sub": "dev-user", "email": "dev@localhost"}

    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization header missing",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = credentials.credentials

    if not settings.auth0_domain or not settings.auth0_api_audience:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Auth0 not configured. Set AUTH0_DOMAIN and AUTH0_API_AUDIENCE.",
        )

    try:
        jwks = await _fetch_jwks(settings)
        rsa_key = _get_rsa_key(token, jwks)
        payload = jwt.decode(
            token,
            rsa_key,
            algorithms=[settings.auth0_algorithms],
            audience=settings.auth0_api_audience,
            issuer=settings.auth0_issuer_url,
        )
        return payload
    except JWTError as exc:
        logger.warning("token_validation_failed", error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token. Ensure Auth0 Identifier matches backend Audience.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


async def get_current_user(
    token_payload: dict[str, Any] = Depends(verify_token),
) -> dict[str, Any]:
    return {
        "user_id": token_payload.get("sub", "unknown"),
        "email": token_payload.get("email") or token_payload.get("https://email") or "",
        "permissions": token_payload.get("permissions", []),
    }
