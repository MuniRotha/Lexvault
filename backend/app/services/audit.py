from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AuditLog, User


async def record(
    db: AsyncSession,
    actor: User,
    action: str,
    target_type: str,
    target_id: int | None = None,
    **detail,
) -> None:
    """Add an audit entry in the same transaction as the change it describes."""
    db.add(
        AuditLog(
            firm_id=actor.firm_id,
            user_id=actor.id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            detail=detail,
        )
    )
