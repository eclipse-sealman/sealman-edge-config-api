import enum

from sqlalchemy import TIMESTAMP, CheckConstraint, Column, ForeignKey, Index, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from db.base import Base


class ConfigApplyStatus(str, enum.Enum):
    IDLE = "idle"
    APPLYING = "applying"
    FAILED = "failed"


class DeviceConfigState(Base):
    """Desired vs. applied device configuration, one row per device.

    Both configs are `{section: normalized_config}`. `desired_config` is what the user saved, `current_config`
    is the last configuration confirmed as applied on the device (the rollback target)."""
    __tablename__ = "device_config_states"

    device_id = Column(Text, ForeignKey("devices.device_id", ondelete="CASCADE"), primary_key=True)
    desired_config = Column(JSONB, nullable=False, default=dict)
    current_config = Column(JSONB, nullable=False, default=dict)
    apply_status = Column(Text, nullable=False, server_default=ConfigApplyStatus.IDLE.value)
    # desired_config as it was written to SEMS by the running activation
    apply_snapshot = Column(JSONB)
    apply_requested_at = Column(TIMESTAMP(timezone=True))
    # set once the snapshot is written to SEMS (config update scheduled flag is raised); NULL while still writing
    apply_written_at = Column(TIMESTAMP(timezone=True))
    # claim on the row so that only one worker writes to SEMS / reconciles the device at a time
    lease_until = Column(TIMESTAMP(timezone=True))
    # {requested_at, finished_at, status, phase, error, command_status, rolled_back, rollback_error, snapshot}
    last_attempt = Column(JSONB)
    created_at = Column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(TIMESTAMP(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint("apply_status IN ('idle', 'applying', 'failed')", name="ck_device_config_states_apply_status"),
        Index("ix_device_config_states_apply_status", "apply_status"),
    )
