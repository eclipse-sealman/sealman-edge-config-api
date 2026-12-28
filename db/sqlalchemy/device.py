from typing import Any, Dict, List, Optional, cast

from sqlalchemy import select, update, func, delete, text, and_, or_, exists, false
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from db.models.device import Device, DeviceSnapshotCache
from db.models.device_type import DeviceType
from db.models.endpoint import Endpoint
from db.registry import register_repository
from db.repos.device import DeviceRepository
from db.merge import resolve_fields, validate_instance_data, patch_data, merge_type_fields, materialize_defaults, reject_file_reference_changes
from db.sqlalchemy.device_defaults import effective_type_fields
from exceptions import APIError


DEVICE_SNAPSHOT_CACHE_KEY = "current"
DEVICE_DATA_ORDER_PREFIX = "device_data."


@register_repository(DeviceRepository)
class SqlAlchemyDeviceRepository(DeviceRepository):
    def __init__(self, session: AsyncSession):
        self._session = session

    async def get_device_snapshot(self) -> Optional[List[Dict[str, Any]]]:
        result = await self._session.execute(
            select(DeviceSnapshotCache).where(
                DeviceSnapshotCache.cache_key == DEVICE_SNAPSHOT_CACHE_KEY
            )
        )
        snapshot = result.scalar_one_or_none()
        if snapshot is None:
            return None
        return list(snapshot.devices_json or [])

    async def upsert_device_snapshot(self, devices: List[Dict[str, Any]]) -> None:
        stmt = pg_insert(DeviceSnapshotCache).values(
            cache_key=DEVICE_SNAPSHOT_CACHE_KEY,
            devices_json=devices,
            device_count=len(devices),
            cached_at=func.now(),
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[DeviceSnapshotCache.cache_key],
            set_={
                "devices_json": stmt.excluded.devices_json,
                "device_count": stmt.excluded.device_count,
                "cached_at": stmt.excluded.cached_at,
            },
        )
        await self._session.execute(stmt)
        await self._session.commit()

    async def get_devices_joined_snapshot(self) -> List[Dict[str, Any]]:
        stmt = text(
            """
            select
                d.device_id,
                d.type_id,
                d.device_data,
                d.created_at,
                d.updated_at,
                vds.connection_state,
                vds.cached_at as state_snapshot_cached_at
            from devices d
            left join view_device_snapshot vds on d.device_id = vds.device_id
            """
        )
        result = await self._session.execute(stmt)
        return [dict(row) for row in result.mappings().all()]

    async def get_device_joined_snapshot(self, device_id: str) -> Optional[Dict[str, Any]]:
        stmt = text(
            """
            select
                d.device_id,
                d.type_id,
                d.device_data,
                d.created_at,
                d.updated_at,
                vds.connection_state,
                vds.cached_at as state_snapshot_cached_at
            from devices d
            left join view_device_snapshot vds on d.device_id = vds.device_id
            where d.device_id = :device_id
            """
        )
        result = await self._session.execute(stmt, {"device_id": device_id})
        row = result.mappings().one_or_none()
        if row is None:
            return None

        device_type = await self._get_device_type_or_raise(row["type_id"])
        effective_fields = await self._effective_fields_for(device_type)
        resolved = resolve_fields(row["device_data"] or {}, effective_fields, apply_defaults=False)

        return {
            "device_id": row["device_id"],
            "type_id": row["type_id"],
            "device_status": row["connection_state"],
            "device_metadata": resolved,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    async def _get_device_type_or_raise(self, type_id: str) -> DeviceType:
        result = await self._session.execute(
            select(DeviceType).where(DeviceType.type_id == type_id)
        )
        dt = result.scalar_one_or_none()
        if dt is None:
            raise APIError(f"DeviceType '{type_id}' not found", 404)
        return dt

    async def _get_default_type_fields(self) -> Dict[str, Any]:
        result = await self._session.execute(
            select(DeviceType).where(DeviceType.type_id == "default")
        )
        dt = result.scalar_one_or_none()
        return dt.fields or {} if dt else {}

    async def _effective_fields_for(self, device_type: DeviceType) -> Dict[str, Any]:
        """The default type's required fields apply to every device type, so a non-default
        type's effective schema is the default type's fields with its own overlaid on top."""
        if device_type.type_id == "default":
            return device_type.fields or {}
        default_fields = await self._get_default_type_fields()
        return merge_type_fields(default_fields, device_type.fields or {})

    async def _get_device(self, device_id: str) -> Optional[Device]:
        result = await self._session.execute(
            select(Device).where(Device.device_id == device_id)
        )
        return result.scalar_one_or_none()

    async def get_device_metadata(
        self,
        device_id: str,
    ) -> Optional[Dict[str, Any]]:

        device = await self._get_device(device_id)
        if not device:
            return None

        device_type = await self._get_device_type_or_raise(device.type_id)
        effective_fields = await self._effective_fields_for(device_type)

        return {
            "device_id": device.device_id,
            "type_id": device.type_id,
            "device_metadata": resolve_fields(
                device.device_data or {}, effective_fields, apply_defaults=False
            ),
            "created_at": device.created_at,
            "updated_at": device.updated_at,
        }

    async def get_devices_metadata(
        self,
    ) -> List[Dict[str, Any]]:

        types_result = await self._session.execute(select(DeviceType))
        raw_fields_by_type = {dt.type_id: dt.fields or {} for dt in types_result.scalars().all()}
        default_fields = raw_fields_by_type.get("default", {})
        fields_by_type = {
            type_id: (
                fields if type_id == "default" else merge_type_fields(default_fields, fields)
            )
            for type_id, fields in raw_fields_by_type.items()
        }

        devices = await self.get_devices_joined_snapshot()

        response: List[Dict[str, Any]] = []

        for device in devices:
            device_data = device.get("device_data") or {}
            type_fields = fields_by_type.get(device.get("type_id"), {})
            resolved = resolve_fields(device_data, type_fields, apply_defaults=False)

            response.append(
                {
                    "device_id": device.get("device_id"),
                    "type_id": device.get("type_id"),
                    "device_status": device.get("connection_state"),
                    "device_metadata": resolved,
                    "created_at": device.get("created_at"),
                    "updated_at": device.get("updated_at"),
                }
            )

        return response

    async def get_effective_fields(self, device_id: str) -> Optional[Dict[str, Any]]:
        device = await self._get_device(device_id)
        if not device:
            return None
        return await self._effective_fields_for(await self._get_device_type_or_raise(device.type_id))

    async def update_device_metadata(
        self,
        device_id: str,
        metadata: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:

        if not isinstance(metadata, dict):
            raise ValueError("deviceMetadata must be a dictionary")

        device = await self._get_device(device_id)
        if not device:
            return None

        effective_fields = await self._locked_type_fields(device.type_id)
        result = await self._session.execute(
            select(Device).where(Device.device_id == device_id).with_for_update()
            .execution_options(populate_existing=True)
        )
        device = result.scalar_one_or_none()
        if device is None:
            return None
        reject_file_reference_changes(device.device_data or {}, metadata, effective_fields)
        merged_data = patch_data(device.device_data or {}, metadata)
        validate_instance_data(merged_data, effective_fields)

        stmt = (
            update(Device)
            .where(Device.device_id == device_id)
            .values(device_data=merged_data)
        )

        await self._session.execute(stmt)
        await self._session.commit()

        return await self.get_device_metadata(device_id=device_id)

    async def get_device_ids_by_metadata_filters(
        self,
        metadata_filters: Dict[str, Optional[str]],
    ) -> List[str]:
        if not metadata_filters:
            return []

        conditions = []
        for key, expected_value in metadata_filters.items():
            meta_text = Device.device_data[key].astext

            if expected_value is None:
                # key-only filter: key exists and value is neither empty nor whitespace-only
                conditions.append(Device.device_data.has_key(key))
                conditions.append(func.btrim(func.coalesce(meta_text, "")) != "")
            else:
                conditions.append(meta_text == expected_value)

        result = await self._session.execute(
            select(Device.device_id).where(and_(*conditions))
        )
        return list(result.scalars().all())

    async def device_exists(self, device_id: str) -> bool:
        device = await self._get_device(device_id)
        return device is not None

    async def _locked_type_fields(self, type_id: str) -> Dict[str, Any]:
        # Hold schema locks through authorization and insertion so a concurrent type edit
        # cannot change the defaults after the proposed metadata has passed its scope check.
        result = await self._session.execute(
            select(DeviceType)
            .where(DeviceType.type_id.in_(["default", type_id]))
            .order_by(DeviceType.type_id)
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
        fields_by_type = effective_type_fields(list(result.scalars().all()))
        if type_id not in fields_by_type:
            raise APIError(f"DeviceType '{type_id}' not found", 404)
        return fields_by_type[type_id]

    async def prepare_device_metadata(
        self, metadata: Dict[str, Any], type_id: str = "default"
    ) -> Dict[str, Any]:
        fields = await self._locked_type_fields(type_id)
        reject_file_reference_changes({}, metadata, fields)
        return materialize_defaults(metadata, fields)

    async def create_device(
        self, device_id: str, metadata: Dict[str, Any], type_id: str = "default",
        enforce_required_fields: bool = True,
    ):
        metadata = await self.prepare_device_metadata(metadata or {}, type_id)
        device_type = await self._get_device_type_or_raise(type_id)
        effective_fields = await self._effective_fields_for(device_type)
        validate_instance_data(metadata or {}, effective_fields, enforce_required=enforce_required_fields)

        device = Device(device_id=device_id, type_id=type_id, device_data=metadata)
        self._session.add(device)
        await self._session.commit()
        await self._session.refresh(device)

        return {
            "device_id": device.device_id,
            "type_id": device.type_id,
            "device_data": device.device_data,
            "created_at": device.created_at,
            "updated_at": device.updated_at,
        }

    async def delete_device(self, device_id: str) -> None:
        stmt = delete(Device).where(Device.device_id == device_id)
        await self._session.execute(stmt)
        await self._session.commit()

    async def get_all_devices_raw(self) -> List[Dict[str, Any]]:
        result = await self._session.execute(select(Device))
        devices = result.scalars().all()
        return [
            {
                "device_id": device.device_id,
                "type_id": device.type_id,
                "device_data": device.device_data or {},
            }
            for device in devices
        ]

    async def get_device_meta_raw(self, device_id: str) -> Optional[Dict[str, Any]]:
        device = await self._get_device(device_id)
        if device is None:
            return None
        return dict(cast(Dict[str, Any], device.device_data) or {})

    def _devices_with_data_condition(self, device_fields: List[str], endpoint_fields: List[str]):
        conditions = [Device.device_data[key].astext.isnot(None) for key in device_fields]
        if endpoint_fields:
            conditions.append(
                exists().where(
                    Endpoint.device_id == Device.device_id,
                    or_(*[Endpoint.endpoint_data[key].astext.isnot(None) for key in endpoint_fields]),
                )
            )
        return or_(*conditions) if conditions else false()

    async def get_devices_with_data(
        self,
        device_fields: List[str],
        endpoint_fields: List[str],
        order_by: str,
        descending: bool,
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        # Note: device_data.<key> ordering compares values as text (->>), not by JSON type.
        if order_by == "created_at":
            sort_column = Device.created_at
        elif order_by.startswith(DEVICE_DATA_ORDER_PREFIX) and order_by[len(DEVICE_DATA_ORDER_PREFIX):]:
            sort_column = Device.device_data[order_by[len(DEVICE_DATA_ORDER_PREFIX):]].astext
        else:
            raise APIError(f"Unsupported order_by '{order_by}'", 400)

        sort_order = sort_column.desc() if descending else sort_column.asc()
        stmt = (
            select(
                Device.device_id,
                Device.type_id,
                Device.device_data,
                Device.created_at,
                sort_column.label("sort_value"),
            )
            .where(self._devices_with_data_condition(device_fields, endpoint_fields))
            .order_by(sort_order.nulls_last(), Device.device_id.asc())
        )
        if limit is not None:
            stmt = stmt.limit(limit)
        if offset:
            stmt = stmt.offset(offset)

        result = await self._session.execute(stmt)
        return [
            {**dict(row), "device_data": row["device_data"] or {}}
            for row in result.mappings().all()
        ]

    async def count_devices_with_data(
        self,
        device_fields: List[str],
        endpoint_fields: List[str],
    ) -> int:
        result = await self._session.execute(
            select(func.count())
            .select_from(Device)
            .where(self._devices_with_data_condition(device_fields, endpoint_fields))
        )
        return int(result.scalar_one())

    async def get_endpoints_with_fields(
        self,
        device_ids: List[str],
        endpoint_fields: List[str],
    ) -> Dict[str, List[Dict[str, Any]]]:
        if not device_ids or not endpoint_fields:
            return {}
        result = await self._session.execute(
            select(
                Endpoint.device_id,
                Endpoint.endpoint_id,
                Endpoint.type_id,
                Endpoint.endpoint_data,
                Endpoint.updated_at,
            )
            .where(
                Endpoint.device_id.in_(device_ids),
                or_(*[Endpoint.endpoint_data[key].astext.isnot(None) for key in endpoint_fields]),
            )
            .order_by(Endpoint.created_at.asc(), Endpoint.endpoint_id.asc())
        )
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        for row in result.mappings().all():
            grouped.setdefault(row["device_id"], []).append(
                {
                    "endpoint_id": row["endpoint_id"],
                    "type_id": row["type_id"],
                    "endpoint_data": row["endpoint_data"] or {},
                    "updated_at": row["updated_at"],
                }
            )
        return grouped
