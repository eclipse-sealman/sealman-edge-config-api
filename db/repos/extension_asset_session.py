from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, Dict, Optional


class ExtensionAssetSessionRepository(ABC):
    """Persistence for asset-only sessions. Secrets are only ever handled as hashes."""

    async def release_connection(self) -> None:
        """End the current read transaction so the pooled connection can be returned
        before a long streamed response. No-op for fakes."""
        return

    @abstractmethod
    async def create(self, secret_hash: str, user_id: str, issuer: str, expires_at: datetime) -> Dict[str, Any]:
        pass

    @abstractmethod
    async def get_active(self, secret_hash: str, now: datetime) -> Optional[Dict[str, Any]]:
        """The session row when it is neither revoked nor expired and its user still exists."""
        pass

    @abstractmethod
    async def extend(self, session_id: Any, user_id: str, issuer: str, now: datetime, expires_at: datetime) -> bool:
        """Moves `expires_at` of a still-valid session of this user/issuer in one atomic
        statement, so a concurrent revoke can never be undone. False when not extended."""
        pass

    @abstractmethod
    async def revoke(self, secret_hash: str, now: datetime) -> bool:
        """Marks the session revoked. Idempotent; False when nothing changed."""
        pass

    @abstractmethod
    async def delete_stale(self, now: datetime) -> int:
        """Deletes expired and revoked rows. Expiry is enforced on read regardless."""
        pass
