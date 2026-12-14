from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, Dict, List, Optional

from db.models.device_config_state import DeviceConfigState


class DeviceConfigStateRepository(ABC):

    @abstractmethod
    async def device_exists(self, device_id: str) -> bool:
        pass

    @abstractmethod
    async def get(self, device_id: str) -> Optional[DeviceConfigState]:
        pass

    @abstractmethod
    async def create(self, device_id: str, config: Dict[str, Any]) -> DeviceConfigState:
        """Create the row with desired == current == config. Returns the existing row if it already exists."""

    @abstractmethod
    async def fill_missing_section(self, device_id: str, name: str, config: Dict[str, Any]) -> DeviceConfigState:
        """Initialize a section absent from either stored config without overwriting existing user settings."""

    @abstractmethod
    async def upgrade_configs(self, device_id: str, desired: Optional[Dict[str, Any]],
                              current: Optional[Dict[str, Any]],
                              snapshot: Optional[Dict[str, Any]]) -> DeviceConfigState:
        """Replace sections of the stored configs by their upgraded form (stored by an older version of the
        sections, or for interfaces the device doesn't have). Sections which are not given stay as they are."""

    @abstractmethod
    async def save_desired(self, device_id: str, sections: Dict[str, Any]) -> Optional[DeviceConfigState]:
        """Replace saved desired sections without changing an active snapshot."""

    @abstractmethod
    async def claim_waiting_replace(self, device_id: str, now: datetime,
                                    lease_until: datetime) -> Optional[DeviceConfigState]:
        """Claim a written activation while it is still waiting for a device command."""

    @abstractmethod
    async def replace_waiting_snapshot(self, device_id: str, sections: Dict[str, Any],
                                       now: datetime, command_status: Optional[str]) -> DeviceConfigState:
        """Replace only the active snapshot without changing desired state or the poll deadline."""

    @abstractmethod
    async def release_waiting_replace(self, device_id: str) -> None:
        pass

    @abstractmethod
    async def claim_apply(self, device_id: str, snapshot: Dict[str, Any], now: datetime,
                          lease_until: datetime) -> Optional[DeviceConfigState]:
        """Atomically switch the device to `applying` and leave it with the lease for the SEMS write.
        Returns None if another activation is running (or the device has no row)."""

    @abstractmethod
    async def mark_written(self, device_id: str, now: datetime, last_seen_at: Optional[datetime],
                           next_poll_at: Optional[datetime]) -> None:
        pass

    @abstractmethod
    async def update_apply_progress(self, device_id: str, phase: str,
                                    command_status: Optional[str]) -> None:
        pass

    @abstractmethod
    async def claim_apply_now(self, device_id: str, now: datetime,
                              lease_until: datetime) -> bool:
        pass

    @abstractmethod
    async def finish_apply_now(self, device_id: str, failed: bool = False) -> None:
        pass

    @abstractmethod
    async def finish_apply(self, device_id: str, status: str, current_config: Optional[Dict[str, Any]],
                           last_attempt: Dict[str, Any]) -> DeviceConfigState:
        """Leave the `applying` state. `current_config` is only replaced when given."""

    @abstractmethod
    async def reset_failure(self, device_id: str) -> DeviceConfigState:
        pass

    @abstractmethod
    async def claim_reconcile(self, device_id: str, now: datetime, lease_until: datetime) -> bool:
        """Take the lease on an `applying` device which isn't claimed by another worker."""

    @abstractmethod
    async def list_applying_device_ids(self, now: datetime) -> List[str]:
        """`applying` devices which are not claimed by a worker."""
