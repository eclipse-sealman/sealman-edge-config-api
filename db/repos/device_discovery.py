from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional


@dataclass
class DeviceDiscoverySettings:
    enabled: bool = False
    tag_filter_name: Optional[str] = None
    tag_filter_value: Optional[str] = None
    metadata_map: List[Dict[str, Any]] = field(default_factory=list)  # {"field", "tag", "default"}
    device_type_id: str = "default"
    attempt_limit: int = 5


@dataclass
class DiscoveredDeviceInfo:
    device_id: str
    attempts: int  # failed attempts; 1 or more is a failed device
    failed_step: Optional[str]
    error_code: Optional[int]
    error_text: Optional[str]
    first_seen: datetime
    last_attempt: Optional[datetime]


class DeviceDiscoveryRepository(ABC):
    @abstractmethod
    async def get_settings(self) -> DeviceDiscoverySettings:
        """Returns the saved settings, or the defaults if none were saved yet."""
        ...

    @abstractmethod
    async def save_settings(self, settings: DeviceDiscoverySettings) -> DeviceDiscoverySettings:
        ...

    @abstractmethod
    async def sync_discovered(self, hub_device_ids: List[str]) -> None:
        """Adds the hub devices that Sealman does not have, and removes the rows of
        devices that left the hub or are registered. Existing rows are kept."""
        ...

    @abstractmethod
    async def list_pending(self, attempt_limit: int, limit: int) -> List[str]:
        """Ids of the devices below the attempt limit, fewest failed attempts first, then oldest."""
        ...

    @abstractmethod
    async def mark_registered(self, device_id: str) -> None:
        ...

    @abstractmethod
    async def mark_failed(
        self, device_id: str, failed_step: str, error_code: Optional[int], error_text: str
    ) -> None:
        ...

    @abstractmethod
    async def list_failed(self) -> List[DiscoveredDeviceInfo]:
        """Devices with at least one failed attempt, oldest first."""
        ...

    @abstractmethod
    async def retry(self, device_id: str) -> bool:
        """Resets the attempt count. False if the device is not in the list."""
        ...
