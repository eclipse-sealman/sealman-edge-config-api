"""Desired/applied device configuration.

Save:      the user's configuration only goes to the DB (desired). Nothing is written to SEMS.
Activate:  desired is written to SEMS (this also raises SEMS' "config update scheduled" flag), the device applies
           it at its next poll or right away when "apply now" is used. If the write fails nothing is activated.
Reconcile: once the device reports the result the SEMS config is read back as the applied (current) config.
           If the device failed to apply it, the applied config is written back to SEMS (rollback)."""
import copy
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from bootstrap.template_defaults import read_template_defaults
from db.models.device_config_state import ConfigApplyStatus, DeviceConfigState
from db.repos.device_config_state import DeviceConfigStateRepository
from db.repos.device_template import DeviceTemplateRepository
from exceptions import DeviceConfigError
from routers.cmd_proxy.routes.post_device_cmd_smartems_check import post_device_cmd_smartems_check
from routers.smart_ems.interfaces import ALL_LAN_INTERFACES, lan_interfaces_for_hardware
from smart_ems import SmartEMS

from .diff import compute_changes
from .schemas import (
    ActivateConfigResponse, ApplyInfo, ConfigChange, DeviceConfigStateResponse, LastApplyAttempt,
    SaveDesiredConfigResponse, SectionState,
)
from .sections import SECTIONS

logger = logging.getLogger("EdgeConfigAPI")

# claim on the device while the config is written to SEMS (a crashed activation is recovered after it)
ACTIVATION_LEASE = timedelta(minutes=5)
# claim while the result is checked; it also keeps UI polling from hitting SEMS on every request
RECONCILE_LEASE = timedelta(seconds=30)
# SEMS and this API don't share a clock
COMMAND_CLOCK_SKEW = timedelta(seconds=10)
COMMAND_FAILED_STATUSES = {"error", "critical", "expired"}
# SEMS command which sends the configuration to the device (others: get_config, update_firmware)
CONFIG_COMMAND_NAME = "update_config"
# platform variable (Global Device Settings) with the interval in seconds in which devices contact SEMS
POLL_INTERVAL_VARIABLE = "sems_polling_interval"
DEFAULT_POLL_INTERVAL_SECONDS = 600
# the UI polls the state every few seconds, SEMS is asked for the last contact of a device at most this often
LAST_SEEN_CACHE_TTL = timedelta(seconds=30)
_last_seen_cache: Dict[str, Tuple[datetime, Optional[datetime]]] = {}
# the hardware version of a device doesn't change
LAN_INTERFACES_CACHE_TTL = timedelta(minutes=10)
_lan_interfaces_cache: Dict[str, Tuple[datetime, Tuple[str, ...]]] = {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value is not None else None


def _section_changes(name: str, current: Dict[str, Any], desired: Dict[str, Any]) -> List[Dict[str, Any]]:
    return compute_changes(current.get(name) or {}, desired.get(name) or {}, SECTIONS[name].list_keys)


def _changed_sections(current: Dict[str, Any], desired: Dict[str, Any]) -> List[str]:
    return [name for name in SECTIONS if _section_changes(name, current, desired)]


async def poll_interval_seconds(template_repo: DeviceTemplateRepository) -> int:
    """How often the device contacts SEMS (and with that applies a scheduled config): the platform variable,
    else the default of the SEMS config template."""
    variables = await template_repo.get_template_variables()
    for value in (variables.get(POLL_INTERVAL_VARIABLE), read_template_defaults().get(POLL_INTERVAL_VARIABLE)):
        try:
            seconds = int(str(value).strip())
        except ValueError:
            continue
        if seconds > 0:
            return seconds
    return DEFAULT_POLL_INTERVAL_SECONDS


def build_state(device: str, row: DeviceConfigState, interval: int,
                last_seen_at: Optional[datetime] = None,
                lan_interfaces: Sequence[str] = ALL_LAN_INTERFACES) -> DeviceConfigStateResponse:
    desired = row.desired_config or {}
    current = row.current_config or {}
    sections: Dict[str, SectionState] = {}
    changed_sections: List[str] = []
    for name in SECTIONS:
        changes = _section_changes(name, current, desired)
        sections[name] = SectionState(
            desired=desired.get(name) or {},
            current=current.get(name) or {},
            changed=bool(changes),
            changes=[ConfigChange(**change) for change in changes],
        )
        if changes:
            changed_sections.append(name)

    status = row.apply_status
    if status == ConfigApplyStatus.APPLYING.value:
        state = "applying"
    elif status == ConfigApplyStatus.FAILED.value:
        state = "failed"
    else:
        state = "unapplied_changes" if changed_sections else "up_to_date"

    has_newer_changes = False
    phase = None
    command_status = None
    trigger_requested = False
    next_poll_at = None
    if status == ConfigApplyStatus.APPLYING.value:
        has_newer_changes = bool(_changed_sections(row.apply_snapshot or {}, desired))
        phase = row.apply_phase
        command_status = row.apply_command_status
        trigger_requested = bool(row.apply_trigger_requested)
        last_seen_at = row.apply_last_seen_at
        next_poll_at = row.apply_next_poll_at

    return DeviceConfigStateResponse(
        device=device,
        state=state,
        has_unapplied_changes=bool(changed_sections),
        changed_sections=changed_sections,
        sections=sections,
        lan_interfaces=list(lan_interfaces),
        apply=ApplyInfo(
            status=status,
            phase=phase,
            command_status=command_status,
            trigger_requested=trigger_requested,
            requested_at=row.apply_requested_at,
            written_at=row.apply_written_at,
            last_seen_at=last_seen_at,
            poll_interval_seconds=interval,
            next_poll_at=next_poll_at,
            has_newer_changes=has_newer_changes,
            last_attempt=LastApplyAttempt(**row.last_attempt) if row.last_attempt else None,
        ),
    )


async def _device_last_seen(device: str) -> Optional[datetime]:
    cached = _last_seen_cache.get(device)
    now = _now()
    if cached is not None and now - cached[0] < LAST_SEEN_CACHE_TTL:
        return cached[1]
    try:
        device_info = await SmartEMS.get_device_by_serial(device, require_template=False)
        last_seen = _parse_sems_time(device_info.get("seenAt")) if device_info else None
    except Exception as ex:
        logger.warning(f"Could not read the last contact of device {device} from SEMS: {ex}")
        last_seen = None
    _last_seen_cache[device] = (now, last_seen)
    return last_seen


async def _state(device: str, row: DeviceConfigState,
                 template_repo: DeviceTemplateRepository) -> DeviceConfigStateResponse:
    """The state of the device, including the fixed countdown captured when activation was written."""
    return build_state(device, row, await poll_interval_seconds(template_repo), row.apply_last_seen_at,
                       await lan_interfaces_of(device))


async def lan_interfaces_of(device: str) -> Tuple[str, ...]:
    """The LAN interfaces the device has (an EG800 has no lan3). All of them if SEMS can't tell."""
    cached = _lan_interfaces_cache.get(device)
    now = _now()
    if cached is not None and now - cached[0] < LAN_INTERFACES_CACHE_TTL:
        return cached[1]
    try:
        device_info = await SmartEMS.get_device_by_serial(device, require_template=False)
    except Exception as ex:
        logger.warning(f"Could not read the hardware version of device {device} from SEMS: {ex}")
        return ALL_LAN_INTERFACES
    interfaces = lan_interfaces_for_hardware((device_info or {}).get("hardwareVersion"))
    _lan_interfaces_cache[device] = (now, interfaces)
    return interfaces


async def read_all_sections(device: str) -> Dict[str, Any]:
    return {name: await section.read(device) for name, section in SECTIONS.items()}


async def ensure_state(device: str, repo: DeviceConfigStateRepository) -> DeviceConfigState:
    """The stored state of the device. It is created from SEMS (desired == current) the first time."""
    row = await repo.get(device)
    if row is not None:
        for name, section in SECTIONS.items():
            if name not in (row.desired_config or {}) or name not in (row.current_config or {}):
                row = await repo.fill_missing_section(device, name, await section.read(device))
        return await _upgrade_stored_configs(device, row, repo)
    if not await repo.device_exists(device):
        raise DeviceConfigError(f"device {device} not found", 404)
    return await repo.create(device, await read_all_sections(device))


async def _upgrade_stored_configs(device: str, row: DeviceConfigState,
                                  repo: DeviceConfigStateRepository) -> DeviceConfigState:
    """Bring what an older version stored (and what belongs to interfaces the device doesn't have) into the
    current format, so it isn't taken for a change of the device."""
    interfaces = await lan_interfaces_of(device)
    patches: Dict[str, Dict[str, Any]] = {}
    for column in ("desired_config", "current_config", "apply_snapshot"):
        config = getattr(row, column)
        if not config:
            continue
        patch = {}
        for name, section in SECTIONS.items():
            if name in config:
                upgraded = section.upgrade(config[name], interfaces)
                if upgraded != config[name]:
                    patch[name] = upgraded
        if patch:
            patches[column] = patch
    if not patches:
        return row
    return await repo.upgrade_configs(device, patches.get("desired_config"), patches.get("current_config"),
                                      patches.get("apply_snapshot"))


def _validate_all(config: Dict[str, Any], lan_interfaces: Sequence[str] = ALL_LAN_INTERFACES) -> None:
    for name, section in SECTIONS.items():
        if name in config:
            section.validate(config[name], config, lan_interfaces)


def _attempt(row: DeviceConfigState, status: str, phase: Optional[str] = None, error: Optional[str] = None,
             command_status: Optional[str] = None, rolled_back: Optional[bool] = None,
             rollback_error: Optional[str] = None) -> Dict[str, Any]:
    return {
        "requested_at": _iso(row.apply_requested_at),
        "finished_at": _iso(_now()),
        "status": status,
        "phase": phase,
        "error": error,
        "command_status": command_status,
        "rolled_back": rolled_back,
        "rollback_error": rollback_error,
        "snapshot": row.apply_snapshot,
    }


async def _rollback(device: str, names: List[str], current: Dict[str, Any],
                    snapshot: Dict[str, Any]) -> Tuple[bool, Optional[str]]:
    """Write the applied config of the given sections back to SEMS."""
    errors = []
    for name in names:
        section = SECTIONS[name]
        delta = section.delta(current.get(name) or {}, snapshot.get(name) or {})
        if not delta:
            continue
        try:
            await section.write(device, delta)
        except Exception as ex:
            logger.error(f"Rollback of section {name} failed for device {device}: {ex}")
            errors.append(f"{name}: {ex}")
    return not errors, "; ".join(errors) or None


async def save_section(device: str, name: str, payload: Any, repo: DeviceConfigStateRepository,
                       template_repo: DeviceTemplateRepository) -> SaveDesiredConfigResponse:
    row = await ensure_state(device, repo)
    section = SECTIONS[name]

    desired = copy.deepcopy(row.desired_config or {})
    config = section.merge(desired.get(name) or {}, section.normalize(payload))
    desired[name] = config
    section.validate(config, desired, await lan_interfaces_of(device))

    row = await repo.save_desired(device, {name: config})
    if row is None:
        raise DeviceConfigError("device configuration state was not found", 404)
    if row.apply_status == ConfigApplyStatus.FAILED.value and not _changed_sections(row.current_config,
                                                                                    row.desired_config):
        # the user took back everything which failed -> nothing left to retry
        row = await repo.reset_failure(device)
    return SaveDesiredConfigResponse(saved_section=name, **(await _state(device, row, template_repo)).model_dump())


async def get_state(device: str, repo: DeviceConfigStateRepository,
                    template_repo: DeviceTemplateRepository) -> DeviceConfigStateResponse:
    row = await ensure_state(device, repo)
    if row.apply_status == ConfigApplyStatus.APPLYING.value:
        await reconcile(device, repo)
        row = await ensure_state(device, repo)
    return await _state(device, row, template_repo)


async def _replace_waiting_activation(device: str, repo: DeviceConfigStateRepository) -> bool:
    """Write saved desired sections into SEMS only after an explicit Activate request."""
    now = _now()
    claimed = await repo.claim_waiting_replace(device, now, now + ACTIVATION_LEASE)
    if claimed is None:
        raise DeviceConfigError("the activation is being checked or the device has started applying it", 409)

    snapshot = copy.deepcopy(claimed.apply_snapshot or {})
    desired = copy.deepcopy(claimed.desired_config or {})
    attempted: List[str] = []
    try:
        result, command_status, phase = await _check_apply_result(device, claimed.apply_written_at)
        if result != "waiting":
            await repo.release_waiting_replace(device)
            await reconcile(device, repo)
            raise DeviceConfigError("the activation has completed; refresh before activating more changes", 409)
        if phase != "waiting":
            await repo.update_apply_progress(device, phase, command_status)
            raise DeviceConfigError("the device has started applying this configuration", 409)

        changed = _changed_sections(snapshot, desired)
        if not changed:
            await repo.release_waiting_replace(device)
            return False

        _validate_all(desired, await lan_interfaces_of(device))
        for name in changed:
            section = SECTIONS[name]
            delta = section.delta(desired.get(name) or {}, snapshot.get(name) or {})
            if delta:
                attempted.append(name)
                await section.write(device, delta)
        await repo.replace_waiting_snapshot(device, desired, _now(), command_status)
        return True
    except DeviceConfigError:
        await repo.release_waiting_replace(device)
        raise
    except Exception:
        for name in reversed(attempted):
            try:
                rollback = SECTIONS[name].delta(snapshot.get(name) or {}, desired.get(name) or {})
                if rollback:
                    await SECTIONS[name].write(device, rollback)
            except Exception as rollback_error:
                logger.error(f"Could not restore replaced section {name} for device {device}: {rollback_error}")
        await repo.release_waiting_replace(device)
        raise


async def activate(device: str, repo: DeviceConfigStateRepository, template_repo: DeviceTemplateRepository,
                   auth_context: Any, apply_now: bool = False) -> ActivateConfigResponse:
    row = await ensure_state(device, repo)
    if row.apply_status == ConfigApplyStatus.APPLYING.value and row.apply_phase == "waiting":
        await reconcile(device, repo)
        row = await ensure_state(device, repo)
    if row.apply_status == ConfigApplyStatus.APPLYING.value:
        if row.apply_phase != "waiting":
            raise DeviceConfigError("the device is already applying this configuration", 409)
        replaced_waiting = await _replace_waiting_activation(device, repo)
        row = await ensure_state(device, repo)
        triggered, trigger_error = (False, None)
        if apply_now and not row.apply_trigger_requested:
            triggered, trigger_error = await _trigger_apply_now(device, repo, auth_context)
        state = await _state(device, await ensure_state(device, repo), template_repo)
        return ActivateConfigResponse(
            apply_now_triggered=triggered,
            apply_now_error=trigger_error,
            replaced_waiting=replaced_waiting,
            **state.model_dump(),
        )

    changed = _changed_sections(row.current_config, row.desired_config)
    if not changed:
        raise DeviceConfigError("there are no unapplied changes to activate", 409)
    _validate_all(row.desired_config, await lan_interfaces_of(device))

    now = _now()
    snapshot = copy.deepcopy(row.desired_config)
    row = await repo.claim_apply(device, snapshot, now, now + ACTIVATION_LEASE)
    if row is None:
        raise DeviceConfigError("a configuration is already being applied on this device", 409)
    current = row.current_config

    attempted: List[str] = []
    try:
        for name in changed:
            attempted.append(name)
            await SECTIONS[name].write(device, SECTIONS[name].delta(snapshot[name], current.get(name) or {}))
    except Exception as ex:
        # the activate API is not called; undo what might already have reached SEMS
        rolled_back, rollback_error = await _rollback(device, attempted, current, snapshot)
        await repo.finish_apply(device, ConfigApplyStatus.FAILED.value, None, _attempt(
            row, "failed", phase="write", error=str(ex), rolled_back=rolled_back, rollback_error=rollback_error))
        raise

    written_at = _now()
    interval = await poll_interval_seconds(template_repo)
    last_seen_at = await _device_last_seen(device)
    next_poll_at = last_seen_at + timedelta(seconds=interval) if last_seen_at is not None else None
    await repo.mark_written(device, written_at, last_seen_at, next_poll_at)

    apply_now_triggered, apply_now_error = False, None
    if apply_now:
        apply_now_triggered, apply_now_error = await _trigger_apply_now(device, repo, auth_context)

    state = await _state(device, await ensure_state(device, repo), template_repo)
    return ActivateConfigResponse(apply_now_triggered=apply_now_triggered, apply_now_error=apply_now_error,
                                  replaced_waiting=False, **state.model_dump())


async def _trigger_apply_now(device: str, repo: DeviceConfigStateRepository, auth_context: Any) -> Tuple[bool, Optional[str]]:
    now = _now()
    claimed = await repo.claim_apply_now(device, now, now + RECONCILE_LEASE)
    if not claimed:
        return False, None
    try:
        await post_device_cmd_smartems_check(device, auth_context)
        await repo.finish_apply_now(device)
        return True, None
    except Exception as ex:
        logger.warning(f"Could not trigger the config apply on device {device}: {ex}")
        await repo.finish_apply_now(device, failed=True)
        return False, str(ex)


async def apply_now(device: str, repo: DeviceConfigStateRepository, template_repo: DeviceTemplateRepository,
                    auth_context: Any) -> DeviceConfigStateResponse:
    """Let the device apply the activated config right away instead of at its next poll."""
    await reconcile(device, repo)
    row = await ensure_state(device, repo)
    if row.apply_status != ConfigApplyStatus.APPLYING.value or row.apply_written_at is None:
        raise DeviceConfigError("there is no activated configuration waiting to be applied", 409)
    if row.apply_phase != "waiting":
        raise DeviceConfigError("the device is already applying this configuration", 409)
    if row.apply_trigger_requested:
        return await _state(device, row, template_repo)
    claimed = await repo.claim_apply_now(device, _now(), _now() + RECONCILE_LEASE)
    if claimed:
        try:
            await post_device_cmd_smartems_check(device, auth_context)
            await repo.finish_apply_now(device)
        except Exception:
            await repo.finish_apply_now(device, failed=True)
            raise
    return await _state(device, await ensure_state(device, repo), template_repo)


def _parse_sems_time(value: Any) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


async def _check_apply_result(device: str, written_at: datetime) -> Tuple[str, Optional[str], str]:
    """('waiting' | 'success' | 'failed', command status) of the device applying the config written to SEMS.

    SEMS creates a new pending command right when a device reports an error (it sends the same config again), so
    the newest command alone can't tell: a failed command counts unless a later one succeeded."""
    status = await SmartEMS.get_firmware_update_status(device)
    commands = []
    for command in status["edgeCommandStatus"]:
        created = _parse_sems_time(command.get("created"))
        if command.get("cmdName") == CONFIG_COMMAND_NAME and created is not None \
                and created >= written_at - COMMAND_CLOCK_SKEW:
            commands.append((created, command["status"]))
    if not commands:
        return "waiting", None, "waiting"

    commands.sort(key=lambda c: c[0])
    latest = commands[-1][1]
    # a successful command only counts once SEMS has no config update scheduled anymore
    if latest == "success":
        return ("success", latest, "waiting") if not status["configUpdateScheduled"] else ("waiting", latest, "waiting")
    for _, command_status in commands:
        if command_status in COMMAND_FAILED_STATUSES:
            return "failed", command_status, "waiting"
    return "waiting", latest, "applying" if latest == "pending" else "waiting"


async def _complete(device: str, repo: DeviceConfigStateRepository, row: DeviceConfigState,
                    command_status: Optional[str]) -> None:
    # the applied config is what SEMS holds now, not what was meant to be written
    current = await read_all_sections(device)
    await repo.finish_apply(device, ConfigApplyStatus.IDLE.value, current,
                            _attempt(row, "success", command_status=command_status))


async def _fail(device: str, repo: DeviceConfigStateRepository, row: DeviceConfigState, phase: str, error: str,
                command_status: Optional[str]) -> None:
    snapshot = row.apply_snapshot or {}
    names = _changed_sections(row.current_config, snapshot)
    rolled_back, rollback_error = await _rollback(device, names, row.current_config, snapshot)
    await repo.finish_apply(device, ConfigApplyStatus.FAILED.value, None, _attempt(
        row, "failed", phase=phase, error=error, command_status=command_status,
        rolled_back=rolled_back, rollback_error=rollback_error))


async def reconcile(device: str, repo: DeviceConfigStateRepository) -> None:
    """Finish the activation of the device if the device is done with it. Never raises: unreachable SEMS and
    such are retried by the next check."""
    try:
        now = _now()
        if not await repo.claim_reconcile(device, now, now + RECONCILE_LEASE):
            return
        row = await repo.get(device)
        if row is None or row.apply_status != ConfigApplyStatus.APPLYING.value:
            return

        if row.apply_written_at is None:
            # the lease of the activation ran out while it was writing to SEMS -> it didn't survive
            await _fail(device, repo, row, "write", "the activation was interrupted", None)
            return

        result, command_status, phase = await _check_apply_result(device, row.apply_written_at)
        if result == "success":
            await _complete(device, repo, row, command_status)
        elif result == "failed":
            await _fail(device, repo, row, "device",
                        f"the device failed to apply the configuration (command status: {command_status})",
                        command_status)
        else:
            await repo.update_apply_progress(device, phase, command_status)
    except Exception as ex:
        logger.error(f"Could not reconcile the configuration of device {device}: {ex}")
