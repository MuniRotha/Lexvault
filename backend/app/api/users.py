from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import CreateUserRequest, UpdateUserRequest, UserOut
from app.core.deps import get_current_user, require_admin
from app.core.security import hash_password
from app.db.database import get_db
from app.db.models import Matter, Role, User
from app.services import audit

router = APIRouter(prefix="/users", tags=["users"])


async def _get_firm_user(db: AsyncSession, firm_id: int, user_id: int) -> User:
    user = await db.get(User, user_id)
    if not user or user.firm_id != firm_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return user


@router.get("", response_model=list[UserOut])
async def list_users(current: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Everyone in the firm can see the staff directory (needed to build matter teams)."""
    result = await db.execute(select(User).where(User.firm_id == current.firm_id).order_by(User.full_name))
    return result.scalars().all()


@router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def create_user(
    body: CreateUserRequest,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Admin adds a colleague with a temporary password (email invites come in a later phase)."""
    taken = await db.execute(select(User.id).where(func.lower(User.email) == body.email.lower()))
    if taken.first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email is already registered")

    user = User(
        firm_id=admin.firm_id,
        email=body.email.lower(),
        full_name=body.full_name.strip(),
        password_hash=hash_password(body.temporary_password),
        role=body.role.value,
        is_active=True,
        token_version=0,
    )
    db.add(user)
    await db.flush()
    await audit.record(db, admin, "user.created", "user", user.id, email=user.email, role=user.role)
    return user


@router.patch("/{user_id}", response_model=UserOut)
async def update_user(
    user_id: int,
    body: UpdateUserRequest,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    user = await _get_firm_user(db, admin.firm_id, user_id)

    if user.id == admin.id and (body.role is not None or body.is_active is False):
        # Prevents a firm from accidentally locking itself out.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You can't change your own role or deactivate yourself",
        )

    changes: dict = {}
    if body.full_name is not None:
        user.full_name = body.full_name.strip()
        changes["full_name"] = user.full_name
    if body.role is not None and body.role.value != user.role:
        if user.role == Role.PARTNER.value:
            leads = await db.execute(select(Matter.id).where(Matter.lead_partner_id == user.id))
            if leads.first():
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="This partner leads matters. Assign a new lead partner first.",
                )
        changes["role"] = {"from": user.role, "to": body.role.value}
        user.role = body.role.value  # no re-login needed: roles are read from the DB on every request
    if body.is_active is not None and body.is_active != user.is_active:
        changes["is_active"] = body.is_active
        user.is_active = body.is_active
        user.token_version += 1  # a deactivated user is logged out everywhere

    if changes:
        await db.flush()
        await audit.record(db, admin, "user.updated", "user", user.id, **changes)
    return user
