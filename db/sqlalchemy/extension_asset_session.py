from datetime import datetime
from typing import Any, Dict, Optional

from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from db.models.extension_asset_session import ExtensionAssetSession
from db.models.user import User
from db.registry import register_repository
from db.repos.extension_asset_session import ExtensionAssetSessionRepository
from db.transaction import commit_session, release_read_transaction


def _to_dict(row: ExtensionAssetSession) -> Dict[str, Any]:
    return {
        "id": row.id,
        "user_id": row.user_id,
        "issuer": row.issuer,
        "created_at": row.created_at,
        "expires_at": row.expires_at,
        "revoked_at": row.revoked_at,
    }


@register_repository(ExtensionAssetSessionRepository)
class SqlAlchemyExtensionAssetSessionRepository(ExtensionAssetSessionRepository):
    def __init__(self, session: AsyncSession):
        self._session = session

    async def release_connection(self) -> None:
        await release_read_transaction(self._session)

    async def create(self, secret_hash: str, user_id: str, issuer: str, expires_at: datetime) -> Dict[str, Any]:
        row = ExtensionAssetSession(secret_hash=secret_hash, user_id=user_id, issuer=issuer, expires_at=expires_at)
        self._session.add(row)
        await commit_session(self._session)
        await self._session.refresh(row)
        return _to_dict(row)

    async def get_active(self, secret_hash: str, now: datetime) -> Optional[Dict[str, Any]]:
        result = await self._session.execute(
            select(ExtensionAssetSession)
            .join(User, User.id == ExtensionAssetSession.user_id)
            .where(
                ExtensionAssetSession.secret_hash == secret_hash,
                ExtensionAssetSession.revoked_at.is_(None),
                ExtensionAssetSession.expires_at > now,
            )
        )
        row = result.scalar_one_or_none()
        return _to_dict(row) if row else None

    async def extend(self, session_id: Any, user_id: str, issuer: str, now: datetime, expires_at: datetime) -> bool:
        result = await self._session.execute(
            update(ExtensionAssetSession)
            .where(
                ExtensionAssetSession.id == session_id,
                ExtensionAssetSession.user_id == user_id,
                ExtensionAssetSession.issuer == issuer,
                ExtensionAssetSession.revoked_at.is_(None),
                ExtensionAssetSession.expires_at > now,
            )
            .values(expires_at=expires_at)
        )
        await commit_session(self._session)
        return result.rowcount > 0

    async def revoke(self, secret_hash: str, now: datetime) -> bool:
        result = await self._session.execute(
            update(ExtensionAssetSession)
            .where(ExtensionAssetSession.secret_hash == secret_hash, ExtensionAssetSession.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        await commit_session(self._session)
        return result.rowcount > 0

    async def delete_stale(self, now: datetime) -> int:
        result = await self._session.execute(
            delete(ExtensionAssetSession).where(
                or_(ExtensionAssetSession.expires_at <= now, ExtensionAssetSession.revoked_at.is_not(None))
            )
        )
        await commit_session(self._session)
        return result.rowcount
