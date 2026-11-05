import jwt
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_token
from app.db.database import get_db
from app.db.models import Role, User

ACCESS_COOKIE = "access_token"
REFRESH_COOKIE = "refresh_token"


def _unauthorized(detail: str = "Not authenticated") -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail)


async def get_current_user(request: Request, db: AsyncSession = Depends(get_db)) -> User:
    """
    Reads the access token from the httpOnly cookie (browser) or an
    'Authorization: Bearer ...' header (API tools), then loads the user.
    """
    token = request.cookies.get(ACCESS_COOKIE)
    auth_header = request.headers.get("Authorization", "")
    if not token and auth_header.lower().startswith("bearer "):
        token = auth_header[7:]
    if not token:
        raise _unauthorized()

    try:
        payload = decode_token(token, "access")
    except jwt.PyJWTError:
        raise _unauthorized("Invalid or expired token")

    user = await db.get(User, int(payload["sub"]))
    if not user or not user.is_active or user.token_version != payload.get("ver"):
        raise _unauthorized("Session is no longer valid")
    return user


def require_roles(*roles: Role):
    """Dependency factory: only let users with one of these roles through."""
    allowed = {r.value for r in roles}

    async def checker(user: User = Depends(get_current_user)) -> User:
        if user.role not in allowed:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not allowed for your role")
        return user

    return checker


require_admin = require_roles(Role.ADMIN)
