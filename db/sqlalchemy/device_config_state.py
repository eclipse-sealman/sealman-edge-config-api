from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import select, type_coerce, update
from sqlalchemy.dialects.postgresql import JSONB, insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from db.models.device import Device
from db.models.device_config_state import ConfigApplyStatus, DeviceConfigState
from db.registry import register_repository
from db.repos.device_config_state import DeviceConfigStateRepository


@register_repository(DeviceConfigStateRepository)
class SqlAlchemyDeviceConfigStateRepository(DeviceConfigStateRepository):

    def __init__(self, session: AsyncSession):
        self._session = session

    async def _refresh(self, device_id: str) -> DeviceConfigState:
        # bulk UPDATEs bypass the identity map -> reload the row
        result = await self._session.execute(
            select(DeviceConfigState)
            .where(DeviceConfigState.device_id == device_id)
            .execution_options(populate_existing=True)
        )
        return result.scalar_one()

    async def device_exists(self, device_id: str) -> bool:
        result = await self._session.execute(select(Device.device_id).where(Device.device_id == device_id))
        return result.scalar_one_or_none() is not None

    async def get(self, device_id: str) -> Optional[DeviceConfigState]:
        result = await self._session.execute(
            select(DeviceConfigState)
            .where(DeviceConfigState.device_id == device_id)
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def create(self, device_id: str, config: Dict[str, Any]) -> DeviceConfigState:
        await self._session.execute(
            pg_insert(DeviceConfigState)
            .values(device_id=device_id, desired_config=config, current_config=config)
            .on_conflict_do_nothing(index_elements=[DeviceConfigState.device_id])
        )
        await self._session.commit()
        return await self._refresh(device_id)

    async def save_desired(self, device_id: str, sections: Dict[str, Any]) -> DeviceConfigState:
        await self._session.execute(
            update(DeviceConfigState)
            .where(DeviceConfigState.device_id == device_id)
            .values(desired_config=DeviceConfigState.desired_config.op("||")(type_coerce(sections, JSONB)))
        )
        await self._session.commit()
        return await self._refresh(device_id)

    async def claim_apply(self, device_id: str, snapshot: Dict[str, Any], now: datetime,
                          lease_until: datetime) -> Optional[DeviceConfigState]:
        stale_write = (DeviceConfigState.apply_written_at.is_(None)) & (DeviceConfigState.lease_until < now)
        result = await self._session.execute(
            update(DeviceConfigState)
            .where(
                DeviceConfigState.device_id == device_id,
                (DeviceConfigState.apply_status != ConfigApplyStatus.APPLYING.value) | stale_write,
            )
            .values(
                apply_status=ConfigApplyStatus.APPLYING.value,
                apply_snapshot=snapshot,
                apply_requested_at=now,
                apply_written_at=None,
                lease_until=lease_until,
            )
        )
        await self._session.commit()
        if result.rowcount == 0:
            return None
        return await self._refresh(device_id)

    async def mark_written(self, device_id: str, now: datetime) -> None:
        await self._session.execute(
            update(DeviceConfigState)
            .where(DeviceConfigState.device_id == device_id)
            .values(apply_written_at=now, lease_until=None)
        )
        await self._session.commit()

    async def finish_apply(self, device_id: str, status: str, current_config: Optional[Dict[str, Any]],
                           last_attempt: Dict[str, Any]) -> DeviceConfigState:
        values: Dict[str, Any] = dict(
            apply_status=status,
            apply_snapshot=None,
            apply_requested_at=None,
            apply_written_at=None,
            lease_until=None,
            last_attempt=last_attempt,
        )
        if current_config is not None:
            values["current_config"] = current_config
        await self._session.execute(
            update(DeviceConfigState).where(DeviceConfigState.device_id == device_id).values(**values)
        )
        await self._session.commit()
        return await self._refresh(device_id)

    async def reset_failure(self, device_id: str) -> DeviceConfigState:
        await self._session.execute(
            update(DeviceConfigState)
            .where(
                DeviceConfigState.device_id == device_id,
                DeviceConfigState.apply_status == ConfigApplyStatus.FAILED.value,
            )
            .values(apply_status=ConfigApplyStatus.IDLE.value)
        )
        await self._session.commit()
        return await self._refresh(device_id)

    async def claim_reconcile(self, device_id: str, now: datetime, lease_until: datetime) -> bool:
        result = await self._session.execute(
            update(DeviceConfigState)
            .where(
                DeviceConfigState.device_id == device_id,
                DeviceConfigState.apply_status == ConfigApplyStatus.APPLYING.value,
                (DeviceConfigState.lease_until.is_(None)) | (DeviceConfigState.lease_until < now),
            )
            .values(lease_until=lease_until)
        )
        await self._session.commit()
        return result.rowcount == 1

    async def list_applying_device_ids(self, now: datetime) -> List[str]:
        result = await self._session.execute(
            select(DeviceConfigState.device_id).where(
                DeviceConfigState.apply_status == ConfigApplyStatus.APPLYING.value,
                (DeviceConfigState.lease_until.is_(None)) | (DeviceConfigState.lease_until < now),
            )
        )
        return list(result.scalars().all())
