from datetime import datetime
from typing import Any, Dict, List, Optional
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP
from sqlalchemy import Boolean, CheckConstraint, Integer, SmallInteger, Text, false, func, text
from db.base import Base


class DeviceDiscoveryConfig(Base):
    """Settings of the device discovery. Always at most one row (id = 1)."""

    __tablename__ = "device_discovery_settings"
    __table_args__ = (CheckConstraint("id = 1", name="device_discovery_settings_singleton"),)

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    tag_filter_name: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    tag_filter_value: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    metadata_map: Mapped[List[Dict[str, Any]]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    # No foreign key on purpose.
    device_type_id: Mapped[str] = mapped_column(Text, nullable=False, server_default="default")
    attempt_limit: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("5"))


class DiscoveredDevice(Base):
    """A device of the IoT Hub that Sealman does not have yet."""

    __tablename__ = "discovered_devices"

    device_id: Mapped[str] = mapped_column(Text, primary_key=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    failed_step: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    error_code: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    error_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    first_seen: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    last_attempt: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
