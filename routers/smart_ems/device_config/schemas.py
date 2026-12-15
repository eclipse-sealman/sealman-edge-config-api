from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel


class ConfigChange(BaseModel):
    """One changed value of a section: desired vs. the config which is applied on the device."""
    path: str  # e.g. "rules.0.srcPort"; list indexes refer to the desired config (the current one for removed rows)
    change: Literal["modified", "added", "removed"]
    field: Optional[str] = None  # name of the changed field -> highlight the input with this name
    row_index: Optional[int] = None  # index in the desired list, None for removed rows
    row_key: Optional[str] = None  # identity of the row (rule name), also set for removed rows
    old: Any = None  # value on the device, None if added
    new: Any = None  # desired value, None if removed


class SectionState(BaseModel):
    desired: Dict[str, Any]
    current: Dict[str, Any]
    changed: bool
    changes: List[ConfigChange]


class LastApplyAttempt(BaseModel):
    requested_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    status: Literal["success", "failed"]
    # failed while writing to SEMS (nothing was activated) or the device failed to apply the configuration
    phase: Optional[Literal["write", "device"]] = None
    error: Optional[str] = None
    command_status: Optional[str] = None
    rolled_back: Optional[bool] = None
    rollback_error: Optional[str] = None


class ApplyInfo(BaseModel):
    status: Literal["idle", "applying", "failed"]
    phase: Optional[Literal["waiting", "applying"]] = None
    command_status: Optional[str] = None
    trigger_requested: bool = False
    requested_at: Optional[datetime] = None
    # configuration is written to SEMS and the device applies it at its next contact with SEMS
    written_at: Optional[datetime] = None
    # last time the device contacted SEMS (only while applying; None if SEMS can't be reached)
    last_seen_at: Optional[datetime] = None
    # how often the device contacts SEMS (platform variable sems_polling_interval)
    poll_interval_seconds: int
    # last_seen_at + poll interval = when the device applies the config -> countdown. It lies in the past if the
    # device is late or offline.
    next_poll_at: Optional[datetime] = None
    # Saved settings changed the activation snapshot while its update_config command was not pending.
    # config saved after the activation was started; it's applied by the next activation
    has_newer_changes: bool = False
    last_attempt: Optional[LastApplyAttempt] = None


class DeviceConfigStateResponse(BaseModel):
    device: str
    # up_to_date: desired == applied | unapplied_changes: saved, not activated | applying: activated, the device
    # has not applied it yet | failed: the last activation failed, applied config was restored (-> retry)
    state: Literal["up_to_date", "unapplied_changes", "applying", "failed"]
    has_unapplied_changes: bool
    changed_sections: List[str]
    sections: Dict[str, SectionState]
    # LAN interfaces the device has (an EG800 has lan1 and lan2 only)
    lan_interfaces: List[str] = ["lan1", "lan2", "lan3"]
    apply: ApplyInfo


class SaveDesiredConfigResponse(DeviceConfigStateResponse):
    saved_section: str


class ActivateConfigResponse(DeviceConfigStateResponse):
    # False if the trigger failed or wasn't requested: the device applies the config at its next scheduled poll
    apply_now_triggered: bool = False
    apply_now_error: Optional[str] = None
    replaced_waiting: bool = False
