from typing import List, Optional

from sqlalchemy import Text, all_, bindparam, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import ARRAY, insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from db.models.device import Device
from db.models.device_discovery import DeviceDiscoveryConfig, DiscoveredDevice
from db.registry import register_repository
from db.repos.device_discovery import (
    DeviceDiscoveryRepository,
    DeviceDiscoverySettings,
    DiscoveredDeviceInfo,
)


@register_repository(DeviceDiscoveryRepository)
class SqlAlchemyDeviceDiscoveryRepository(DeviceDiscoveryRepository):
    def __init__(self, session: AsyncSession):
        self._session = session

    async def get_settings(self) -> DeviceDiscoverySettings:
        row = await self._session.get(DeviceDiscoveryConfig, 1)
        if row is None:
            return DeviceDiscoverySettings()
        return DeviceDiscoverySettings(
            enabled=row.enabled,
            tag_filter_name=row.tag_filter_name,
            tag_filter_value=row.tag_filter_value,
            metadata_map=row.metadata_map,
            device_type_id=row.device_type_id,
            attempt_limit=row.attempt_limit,
        )

    async def save_settings(self, settings: DeviceDiscoverySettings) -> DeviceDiscoverySettings:
        stmt = pg_insert(DeviceDiscoveryConfig).values(
            id=1,
            enabled=settings.enabled,
            tag_filter_name=settings.tag_filter_name,
            tag_filter_value=settings.tag_filter_value,
            metadata_map=settings.metadata_map,
            device_type_id=settings.device_type_id,
            attempt_limit=settings.attempt_limit,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[DeviceDiscoveryConfig.id],
            set_={
                "enabled": stmt.excluded.enabled,
                "tag_filter_name": stmt.excluded.tag_filter_name,
                "tag_filter_value": stmt.excluded.tag_filter_value,
                "metadata_map": stmt.excluded.metadata_map,
                "device_type_id": stmt.excluded.device_type_id,
                "attempt_limit": stmt.excluded.attempt_limit,
            },
        )
        await self._session.execute(stmt)
        await self._session.commit()
        self._session.expire_all()
        return await self.get_settings()

    async def sync_discovered(self, hub_device_ids: List[str]) -> None:
        # One array parameter: a hub can have more devices than the driver permits bind parameters.
        ids = bindparam("hub_device_ids", hub_device_ids, type_=ARRAY(Text))
        await self._session.execute(
            delete(DiscoveredDevice)
            .where(or_(
                DiscoveredDevice.device_id != all_(ids),
                DiscoveredDevice.device_id.in_(select(Device.device_id)),
            ))
            .execution_options(synchronize_session=False)
        )
        hub = func.unnest(ids).column_valued("device_id")
        await self._session.execute(
            pg_insert(DiscoveredDevice)
            .from_select(["device_id"], select(hub).where(hub.not_in(select(Device.device_id))))
            .on_conflict_do_nothing(index_elements=[DiscoveredDevice.device_id])
        )
        await self._session.commit()

    async def list_pending(self, attempt_limit: int, limit: int) -> List[str]:
        result = await self._session.scalars(
            select(DiscoveredDevice.device_id)
            .where(DiscoveredDevice.attempts < attempt_limit)
            .order_by(DiscoveredDevice.attempts, DiscoveredDevice.first_seen, DiscoveredDevice.device_id)
            .limit(limit)
        )
        return list(result)

    async def mark_registered(self, device_id: str) -> None:
        await self._session.execute(delete(DiscoveredDevice).where(DiscoveredDevice.device_id == device_id))
        await self._session.commit()

    async def mark_failed(
        self, device_id: str, failed_step: str, error_code: Optional[int], error_text: str
    ) -> None:
        await self._session.execute(
            update(DiscoveredDevice)
            .where(DiscoveredDevice.device_id == device_id)
            .values(
                attempts=DiscoveredDevice.attempts + 1,
                last_attempt=func.now(),
                failed_step=failed_step,
                error_code=error_code,
                error_text=error_text,
            )
        )
        await self._session.commit()

    async def list_failed(self) -> List[DiscoveredDeviceInfo]:
        result = await self._session.scalars(
            select(DiscoveredDevice)
            .where(DiscoveredDevice.attempts >= 1)
            .order_by(DiscoveredDevice.first_seen, DiscoveredDevice.device_id)
        )
        return [
            DiscoveredDeviceInfo(
                device_id=row.device_id,
                attempts=row.attempts,
                failed_step=row.failed_step,
                error_code=row.error_code,
                error_text=row.error_text,
                first_seen=row.first_seen,
                last_attempt=row.last_attempt,
            )
            for row in result
        ]

    async def retry(self, device_id: str) -> bool:
        result = await self._session.execute(
            update(DiscoveredDevice).where(DiscoveredDevice.device_id == device_id).values(attempts=0)
        )
        await self._session.commit()
        return result.rowcount > 0
