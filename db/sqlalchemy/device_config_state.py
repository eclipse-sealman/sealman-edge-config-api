from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import case, func, select, type_coerce, update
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

    async def fill_missing_section(self, device_id: str, name: str, config: Dict[str, Any]) -> DeviceConfigState:
        patch = func.jsonb_build_object(name, type_coerce(config, JSONB))
        desired = DeviceConfigState.desired_config
        current = DeviceConfigState.current_config
        await self._session.execute(
            update(DeviceConfigState)
            .where(DeviceConfigState.device_id == device_id)
            .values(
                desired_config=case(
                    (desired.has_key(name), desired),
                    else_=desired.op("||")(patch),
                ),
                current_config=case(
                    (current.has_key(name), current),
                    else_=current.op("||")(patch),
                ),
            )
        )
        await self._session.commit()
        return await self._refresh(device_id)

    async def upgrade_configs(self, device_id: str, desired: Optional[Dict[str, Any]],
                              current: Optional[Dict[str, Any]],
                              snapshot: Optional[Dict[str, Any]]) -> DeviceConfigState:
        values = {
            column.key: column.op("||")(type_coerce(patch, JSONB))
            for column, patch in (
                (DeviceConfigState.desired_config, desired),
                (DeviceConfigState.current_config, current),
                (DeviceConfigState.apply_snapshot, snapshot),
            )
            if patch
        }
        if values:
            await self._session.execute(
                update(DeviceConfigState).where(DeviceConfigState.device_id == device_id).values(**values)
            )
            await self._session.commit()
        return await self._refresh(device_id)

    async def save_desired(self, device_id: str, sections: Dict[str, Any]) -> Optional[DeviceConfigState]:
        result = await self._session.execute(
            update(DeviceConfigState)
            .where(DeviceConfigState.device_id == device_id)
            .values(desired_config=DeviceConfigState.desired_config.op("||")(type_coerce(sections, JSONB)))
        )
        await self._session.commit()
        if result.rowcount == 0:
            return None
        return await self._refresh(device_id)

    async def claim_waiting_replace(self, device_id: str, now: datetime,
                                    lease_until: datetime) -> Optional[DeviceConfigState]:
        result = await self._session.execute(
            update(DeviceConfigState)
            .where(
                DeviceConfigState.device_id == device_id,
                DeviceConfigState.apply_status == ConfigApplyStatus.APPLYING.value,
                DeviceConfigState.apply_phase == "waiting",
                DeviceConfigState.apply_written_at.is_not(None),
                (DeviceConfigState.lease_until.is_(None)) | (DeviceConfigState.lease_until < now),
            )
            .values(lease_until=lease_until)
        )
        await self._session.commit()
        if result.rowcount == 0:
            return None
        return await self._refresh(device_id)

    async def replace_waiting_snapshot(self, device_id: str, sections: Dict[str, Any],
                                       now: datetime, command_status: Optional[str]) -> DeviceConfigState:
        patch = type_coerce(sections, JSONB)
        result = await self._session.execute(
            update(DeviceConfigState)
            .where(
                DeviceConfigState.device_id == device_id,
                DeviceConfigState.apply_status == ConfigApplyStatus.APPLYING.value,
                DeviceConfigState.apply_phase == "waiting",
                DeviceConfigState.lease_until >= now,
            )
            .values(
                apply_snapshot=patch,
                apply_command_status=command_status,
                lease_until=None,
            )
        )
        await self._session.commit()
        if result.rowcount == 0:
            raise RuntimeError("the waiting activation changed before it could be replaced")
        return await self._refresh(device_id)

    async def release_waiting_replace(self, device_id: str) -> None:
        await self._session.execute(
            update(DeviceConfigState)
            .where(
                DeviceConfigState.device_id == device_id,
                DeviceConfigState.apply_status == ConfigApplyStatus.APPLYING.value,
                DeviceConfigState.apply_phase == "waiting",
            )
            .values(lease_until=None)
        )
        await self._session.commit()

    async def claim_apply(self, device_id: str, snapshot: Dict[str, Any], now: datetime,
                          lease_until: datetime) -> Optional[DeviceConfigState]:
        stale_write = (DeviceConfigState.apply_written_at.is_(None)) & (DeviceConfigState.lease_until < now)
        result = await self._session.execute(
            update(DeviceConfigState)
            .where(
                DeviceConfigState.device_id == device_id,
                DeviceConfigState.desired_config == type_coerce(snapshot, JSONB),
                (DeviceConfigState.apply_status != ConfigApplyStatus.APPLYING.value) | stale_write,
            )
            .values(
                apply_status=ConfigApplyStatus.APPLYING.value,
                apply_snapshot=snapshot,
                apply_requested_at=now,
                apply_written_at=None,
                apply_phase=None,
                apply_command_status=None,
                apply_trigger_requested=False,
                apply_last_seen_at=None,
                apply_next_poll_at=None,
                lease_until=lease_until,
            )
        )
        await self._session.commit()
        if result.rowcount == 0:
            return None
        return await self._refresh(device_id)

    async def mark_written(self, device_id: str, now: datetime, last_seen_at: Optional[datetime],
                           next_poll_at: Optional[datetime]) -> None:
        await self._session.execute(
            update(DeviceConfigState)
            .where(DeviceConfigState.device_id == device_id)
            .values(
                apply_written_at=now,
                apply_phase="waiting",
                apply_command_status=None,
                apply_trigger_requested=False,
                apply_last_seen_at=last_seen_at,
                apply_next_poll_at=next_poll_at,
                lease_until=None,
            )
        )
        await self._session.commit()

    async def update_apply_progress(self, device_id: str, phase: str,
                                    command_status: Optional[str]) -> None:
        await self._session.execute(
            update(DeviceConfigState)
            .where(
                DeviceConfigState.device_id == device_id,
                DeviceConfigState.apply_status == ConfigApplyStatus.APPLYING.value,
            )
            .values(apply_phase=phase, apply_command_status=command_status, lease_until=None)
        )
        await self._session.commit()

    async def claim_apply_now(self, device_id: str, now: datetime,
                              lease_until: datetime) -> bool:
        result = await self._session.execute(
            update(DeviceConfigState)
            .where(
                DeviceConfigState.device_id == device_id,
                DeviceConfigState.apply_status == ConfigApplyStatus.APPLYING.value,
                DeviceConfigState.apply_written_at.is_not(None),
                DeviceConfigState.apply_phase == "waiting",
                DeviceConfigState.apply_trigger_requested.is_(False),
                (DeviceConfigState.lease_until.is_(None)) | (DeviceConfigState.lease_until < now),
            )
            .values(apply_trigger_requested=True, lease_until=lease_until)
        )
        await self._session.commit()
        return result.rowcount == 1

    async def finish_apply_now(self, device_id: str, failed: bool = False) -> None:
        values = {"lease_until": None}
        if failed:
            values["apply_trigger_requested"] = False
        await self._session.execute(
            update(DeviceConfigState)
            .where(
                DeviceConfigState.device_id == device_id,
                DeviceConfigState.apply_status == ConfigApplyStatus.APPLYING.value,
                DeviceConfigState.apply_phase == "waiting",
            )
            .values(**values)
        )
        await self._session.commit()

    async def finish_apply(self, device_id: str, status: str, current_config: Optional[Dict[str, Any]],
                           last_attempt: Dict[str, Any]) -> DeviceConfigState:
        values: Dict[str, Any] = dict(
            apply_status=status,
            apply_snapshot=None,
            apply_requested_at=None,
            apply_written_at=None,
            apply_phase=None,
            apply_command_status=None,
            apply_trigger_requested=False,
            apply_last_seen_at=None,
            apply_next_poll_at=None,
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
