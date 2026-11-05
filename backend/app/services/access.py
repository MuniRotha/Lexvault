"""
The single place where access rules live. Every endpoint (and, in Phase 2,
every document search) must go through these functions — never re-implement
the rules inline.

Rule order:
    1. Firm       — a user never sees another firm's matters.
    2. Wall       — an ethical wall hides the matter completely, whatever the role.
    3. Membership — only the matter team works with its documents.
"""
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import EthicalWall, Matter, MatterMember, Role, User


def _not_found() -> HTTPException:
    # 404, not 403: a user who can't see a matter shouldn't learn that it exists.
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Matter not found")


async def is_walled(db: AsyncSession, user_id: int, matter_id: int) -> bool:
    result = await db.execute(
        select(EthicalWall.id).where(EthicalWall.user_id == user_id, EthicalWall.matter_id == matter_id)
    )
    return result.first() is not None


async def is_member(db: AsyncSession, user_id: int, matter_id: int) -> bool:
    result = await db.execute(
        select(MatterMember.id).where(MatterMember.user_id == user_id, MatterMember.matter_id == matter_id)
    )
    return result.first() is not None


async def accessible_matter_ids(db: AsyncSession, user: User) -> set[int]:
    """
    Matters whose DOCUMENTS this user may search: their firm, a team member,
    not walled. Phase 2 passes this set straight into the vector-search filter.
    Admins get no special access here — they run the account, they aren't on cases.
    """
    walled = select(EthicalWall.matter_id).where(EthicalWall.user_id == user.id)
    query = (
        select(MatterMember.matter_id)
        .join(Matter, Matter.id == MatterMember.matter_id)
        .where(
            MatterMember.user_id == user.id,
            Matter.firm_id == user.firm_id,
            MatterMember.matter_id.not_in(walled),
        )
    )
    result = await db.execute(query)
    return set(result.scalars().all())


def visible_matters_query(user: User):
    """
    Matters this user can see in lists (metadata only: name, client, team).
    Admins see every matter in the firm except ones they are walled from;
    everyone else sees only matters they are a member of.
    """
    walled = select(EthicalWall.matter_id).where(EthicalWall.user_id == user.id)
    query = select(Matter).where(Matter.firm_id == user.firm_id, Matter.id.not_in(walled))
    if user.role != Role.ADMIN.value:
        member_of = select(MatterMember.matter_id).where(MatterMember.user_id == user.id)
        query = query.where(Matter.id.in_(member_of))
    return query.order_by(Matter.created_at.desc(), Matter.id.desc())


async def get_visible_matter(db: AsyncSession, user: User, matter_id: int) -> Matter:
    """Return the matter if the user may see it; otherwise 404."""
    matter = await db.get(Matter, matter_id)
    if not matter or matter.firm_id != user.firm_id:
        raise _not_found()
    if await is_walled(db, user.id, matter_id):
        raise _not_found()
    if user.role == Role.ADMIN.value:
        return matter
    if not await is_member(db, user.id, matter_id):
        raise _not_found()
    return matter


def can_manage_matter(user: User, matter: Matter) -> bool:
    """Admins and the matter's lead partner manage its details and team."""
    return user.role == Role.ADMIN.value or user.id == matter.lead_partner_id


def ensure_can_manage(user: User, matter: Matter) -> None:
    if not can_manage_matter(user, matter):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an admin or the lead partner can manage this matter",
        )
