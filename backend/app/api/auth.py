import re

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import (
    ChangePasswordRequest,
    FirmOut,
    LoginRequest,
    MeOut,
    RegisterFirmRequest,
    UserOut,
)
from app.core.config import settings
from app.core.deps import ACCESS_COOKIE, REFRESH_COOKIE, get_current_user
from app.core.security import create_token, decode_token, hash_password, verify_password
from app.db.database import get_db
from app.db.models import Firm, Role, User
from app.services import audit

router = APIRouter(prefix="/auth", tags=["auth"])


# ── Helpers ───────────────────────────────────────────────────────────────────

def _set_auth_cookies(response: Response, user: User) -> None:
    common = dict(httponly=True, secure=settings.COOKIE_SECURE, samesite=settings.COOKIE_SAMESITE)
    response.set_cookie(
        ACCESS_COOKIE,
        create_token(user.id, user.token_version, "access"),
        max_age=settings.ACCESS_TOKEN_MINUTES * 60,
        path="/",
        **common,
    )
    # The refresh cookie is only sent to the refresh endpoint.
    response.set_cookie(
        REFRESH_COOKIE,
        create_token(user.id, user.token_version, "refresh"),
        max_age=settings.REFRESH_TOKEN_DAYS * 24 * 3600,
        path="/api/auth/refresh",
        **common,
    )


def _clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(ACCESS_COOKIE, path="/")
    response.delete_cookie(REFRESH_COOKIE, path="/api/auth/refresh")


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:80] or "firm"


async def _unique_slug(db: AsyncSession, name: str) -> str:
    base = _slugify(name)
    slug, n = base, 2
    while (await db.execute(select(Firm.id).where(Firm.slug == slug))).first():
        slug, n = f"{base}-{n}", n + 1
    return slug


async def _email_taken(db: AsyncSession, email: str) -> bool:
    result = await db.execute(select(User.id).where(func.lower(User.email) == email.lower()))
    return result.first() is not None


async def _me(db: AsyncSession, user: User) -> MeOut:
    firm = await db.get(Firm, user.firm_id)
    return MeOut(user=UserOut.model_validate(user), firm=FirmOut.model_validate(firm))


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.post("/register-firm", response_model=MeOut, status_code=status.HTTP_201_CREATED)
async def register_firm(body: RegisterFirmRequest, response: Response, db: AsyncSession = Depends(get_db)):
    """Create a new firm. The person who signs up becomes its first admin."""
    if await _email_taken(db, body.email):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email is already registered")

    firm = Firm(name=body.firm_name.strip(), slug=await _unique_slug(db, body.firm_name))
    db.add(firm)
    await db.flush()

    admin = User(
        firm_id=firm.id,
        email=body.email.lower(),
        full_name=body.full_name.strip(),
        password_hash=hash_password(body.password),
        role=Role.ADMIN.value,
        is_active=True,
        token_version=0,
    )
    db.add(admin)
    await db.flush()
    await audit.record(db, admin, "firm.created", "firm", firm.id, name=firm.name)

    _set_auth_cookies(response, admin)
    return await _me(db, admin)


@router.post("/login", response_model=MeOut)
async def login(body: LoginRequest, response: Response, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(func.lower(User.email) == body.email.lower()))
    user = result.scalar_one_or_none()

    # Same message for "no such user" and "wrong password" so emails can't be probed.
    if not user or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Incorrect email or password")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is deactivated")

    _set_auth_cookies(response, user)
    return await _me(db, user)


@router.post("/refresh", response_model=MeOut)
async def refresh(request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    """Swap a valid refresh cookie for a fresh pair of cookies."""
    token = request.cookies.get(REFRESH_COOKIE)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="No refresh token")
    try:
        payload = decode_token(token, "refresh")
    except jwt.PyJWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")

    user = await db.get(User, int(payload["sub"]))
    if not user or not user.is_active or user.token_version != payload.get("ver"):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session is no longer valid")

    _set_auth_cookies(response, user)
    return await _me(db, user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response):
    _clear_auth_cookies(response)


@router.get("/me", response_model=MeOut)
async def me(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await _me(db, user)


@router.post("/change-password", response_model=MeOut)
async def change_password(
    body: ChangePasswordRequest,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect")

    user.password_hash = hash_password(body.new_password)
    user.token_version += 1  # logs out every other device
    await db.flush()
    await audit.record(db, user, "user.password_changed", "user", user.id)

    _set_auth_cookies(response, user)  # keep this device logged in
    return await _me(db, user)
