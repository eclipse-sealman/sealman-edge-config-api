"""Asset-only sessions that authorize browser requests for extension UI bundles.

Only a hash of the opaque session secret is stored. No JWT, refresh token or
role snapshot is kept here; authorization is re-evaluated on every asset request.
"""

import uuid

from sqlalchemy import TIMESTAMP, Column, ForeignKey, Index, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID

from db.base import Base


class ExtensionAssetSession(Base):
    __tablename__ = "extension_asset_sessions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid())
    secret_hash = Column(Text, nullable=False)
    user_id = Column(Text, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    issuer = Column(Text, nullable=False)
    created_at = Column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    expires_at = Column(TIMESTAMP(timezone=True), nullable=False)
    revoked_at = Column(TIMESTAMP(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("secret_hash", name="uq_extension_asset_sessions_secret_hash"),
        Index("ix_extension_asset_sessions_expires_at", "expires_at"),
    )
