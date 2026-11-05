from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import (
    AddMemberRequest,
    CreateMatterRequest,
    MatterOut,
    MemberOut,
    UpdateMatterRequest,
)
from app.core.deps import get_current_user, require_roles
from app.db.database import get_db
from app.db.models import Matter, MatterMember, Role, User
from app.services import audit
from app.services.access import (
    ensure_can_manage,
    get_visible_matter,
    is_member,
    is_walled,
    visible_matters_query,
)

router = APIRouter(prefix="/matters", tags=["matters"])


# ── Helpers ───────────────────────────────────────────────────────────────────

async def _get_colleague(db: AsyncSession, firm_id: int, user_id: int) -> User:
    user = await db.get(User, user_id)
    if not user or user.firm_id != firm_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="User is deactivated")
    return user


async def _check_lead_partner(db: AsyncSession, firm_id: int, user_id: int, matter_id: int | None) -> User:
    lead = await _get_colleague(db, firm_id, user_id)
    if lead.role != Role.PARTNER.value:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Lead must be a partner")
    if matter_id is not None and await is_walled(db, lead.id, matter_id):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This partner is walled off from the matter")
    return lead


async def _ensure_member(db: AsyncSession, matter_id: int, user_id: int, added_by: User) -> None:
    if not await is_member(db, user_id, matter_id):
        db.add(MatterMember(matter_id=matter_id, user_id=user_id, added_by_id=added_by.id))
        await db.flush()


# ── Matters ───────────────────────────────────────────────────────────────────

@router.get("", response_model=list[MatterOut])
async def list_matters(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(visible_matters_query(user))
    return result.scalars().all()


@router.post("", response_model=MatterOut, status_code=status.HTTP_201_CREATED)
async def create_matter(
    body: CreateMatterRequest,
    user: User = Depends(require_roles(Role.ADMIN, Role.PARTNER)),
    db: AsyncSession = Depends(get_db),
):
    """Partners open matters (and lead them by default). Admins open them on a partner's behalf."""
    lead_id = body.lead_partner_id
    if lead_id is None:
        if user.role != Role.PARTNER.value:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="lead_partner_id is required")
        lead_id = user.id
    lead = await _check_lead_partner(db, user.firm_id, lead_id, matter_id=None)

    matter = Matter(
        firm_id=user.firm_id,
        matter_number=body.matter_number.strip(),
        name=body.name.strip(),
        client_name=body.client_name.strip(),
        description=body.description,
        lead_partner_id=lead.id,
        created_by_id=user.id,
    )
    db.add(matter)
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Matter number already exists")

    await _ensure_member(db, matter.id, lead.id, added_by=user)  # the lead is always on the team
    await audit.record(db, user, "matter.created", "matter", matter.id,
                       matter_number=matter.matter_number, lead_partner_id=lead.id)
    return matter


@router.get("/{matter_id}", response_model=MatterOut)
async def get_matter(matter_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await get_visible_matter(db, user, matter_id)


@router.patch("/{matter_id}", response_model=MatterOut)
async def update_matter(
    matter_id: int,
    body: UpdateMatterRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    matter = await get_visible_matter(db, user, matter_id)
    ensure_can_manage(user, matter)

    changes = body.model_dump(exclude_unset=True, mode="json")
    if "lead_partner_id" in changes and changes["lead_partner_id"] is not None:
        lead = await _check_lead_partner(db, user.firm_id, changes["lead_partner_id"], matter.id)
        matter.lead_partner_id = lead.id
        await _ensure_member(db, matter.id, lead.id, added_by=user)
    for field in ("name", "client_name", "description", "status"):
        if changes.get(field) is not None:
            setattr(matter, field, changes[field])

    await db.flush()
    await audit.record(db, user, "matter.updated", "matter", matter.id, **changes)
    return matter


# ── Team members ──────────────────────────────────────────────────────────────

@router.get("/{matter_id}/members", response_model=list[MemberOut])
async def list_members(matter_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    matter = await get_visible_matter(db, user, matter_id)
    result = await db.execute(
        select(MatterMember, User)
        .join(User, User.id == MatterMember.user_id)
        .where(MatterMember.matter_id == matter.id)
        .order_by(User.full_name)
    )
    return [
        MemberOut(
            user_id=u.id,
            full_name=u.full_name,
            email=u.email,
            role=u.role,
            is_lead=u.id == matter.lead_partner_id,
            added_at=m.added_at,
        )
        for m, u in result.all()
    ]


@router.post("/{matter_id}/members", response_model=list[MemberOut], status_code=status.HTTP_201_CREATED)
async def add_member(
    matter_id: int,
    body: AddMemberRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    matter = await get_visible_matter(db, user, matter_id)
    ensure_can_manage(user, matter)

    colleague = await _get_colleague(db, user.firm_id, body.user_id)
    if colleague.role == Role.ADMIN.value:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Admins run the account and aren't added to matter teams")
    if await is_walled(db, colleague.id, matter.id):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This person is walled off from the matter")
    if await is_member(db, colleague.id, matter.id):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Already a team member")

    await _ensure_member(db, matter.id, colleague.id, added_by=user)
    await audit.record(db, user, "member.added", "matter", matter.id, user_id=colleague.id)
    return await list_members(matter_id, user, db)


@router.delete("/{matter_id}/members/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(
    matter_id: int,
    member_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    matter = await get_visible_matter(db, user, matter_id)
    ensure_can_manage(user, matter)

    if member_id == matter.lead_partner_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Assign a new lead partner before removing this one")
    if not await is_member(db, member_id, matter.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not a team member")

    await db.execute(
        delete(MatterMember).where(MatterMember.matter_id == matter.id, MatterMember.user_id == member_id)
    )
    await audit.record(db, user, "member.removed", "matter", matter.id, user_id=member_id)
