"""
Ethical walls — the firm's conflict-of-interest screens.

Only admins manage walls (in a real firm this is the risk/conflicts team).
A wall:
  • hides the matter from the walled person completely (it returns 404 for them),
  • removes them from the matter team if they were on it,
  • blocks anyone from adding them back while the wall exists,
  • can't be placed on the lead partner (reassign the lead first).
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import CreateWallRequest, WallOut
from app.core.deps import require_admin
from app.db.database import get_db
from app.db.models import EthicalWall, MatterMember, User
from app.services import audit
from app.services.access import get_visible_matter, is_walled

router = APIRouter(prefix="/matters/{matter_id}/walls", tags=["ethical walls"])


def _wall_out(wall: EthicalWall, walled_user: User) -> WallOut:
    return WallOut(
        id=wall.id,
        matter_id=wall.matter_id,
        user_id=wall.user_id,
        user_name=walled_user.full_name,
        reason=wall.reason,
        created_by_id=wall.created_by_id,
        created_at=wall.created_at,
    )


@router.get("", response_model=list[WallOut])
async def list_walls(matter_id: int, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    matter = await get_visible_matter(db, admin, matter_id)
    result = await db.execute(
        select(EthicalWall, User)
        .join(User, User.id == EthicalWall.user_id)
        .where(EthicalWall.matter_id == matter.id)
        .order_by(EthicalWall.created_at)
    )
    return [_wall_out(w, u) for w, u in result.all()]


@router.post("", response_model=WallOut, status_code=status.HTTP_201_CREATED)
async def create_wall(
    matter_id: int,
    body: CreateWallRequest,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    matter = await get_visible_matter(db, admin, matter_id)

    target = await db.get(User, body.user_id)
    if not target or target.firm_id != admin.firm_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if target.id == matter.lead_partner_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Can't wall the lead partner. Assign a new lead first.")
    if await is_walled(db, target.id, matter.id):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This person is already walled off")

    # Take them off the team in the same transaction, so there's no gap.
    removed = await db.execute(
        delete(MatterMember).where(MatterMember.matter_id == matter.id, MatterMember.user_id == target.id)
    )

    wall = EthicalWall(matter_id=matter.id, user_id=target.id, reason=body.reason.strip(), created_by_id=admin.id)
    db.add(wall)
    await db.flush()
    await audit.record(db, admin, "wall.created", "matter", matter.id,
                       user_id=target.id, reason=wall.reason, removed_from_team=removed.rowcount > 0)
    return _wall_out(wall, target)


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_wall(
    matter_id: int,
    user_id: int,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Lifting a wall does NOT put the person back on the team — someone must add them deliberately."""
    matter = await get_visible_matter(db, admin, matter_id)
    result = await db.execute(
        delete(EthicalWall).where(EthicalWall.matter_id == matter.id, EthicalWall.user_id == user_id)
    )
    if result.rowcount == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No wall for this user on this matter")
    await audit.record(db, admin, "wall.removed", "matter", matter.id, user_id=user_id)
