# Device configuration: save, activate, apply

The device configuration tabs (LAN, NAT, port forwarding, cellular) never write to Smart-EMS (SEMS) when the user saves.
The configuration is kept in the DB (`device_config_states`) in two versions:

| | |
|---|---|
| `desired_config` | what the user saved |
| `current_config` | the last configuration the device confirmed as applied; it is also the rollback target |

Both are `{section: config}`; a section is defined in
[sections.py](../routers/smart_ems/device_config/sections.py), which reuses the existing SEMS read/write routes.
`desired != current` (per field, see [diff.py](../routers/smart_ems/device_config/diff.py)) means "unapplied changes".

## Flow

1. **First load** (`GET /{device}/smartems/config/state`): if the device has no row yet, all sections are read from SEMS
   and stored as desired and current.
2. **Save** (`PUT /{device}/smartems/config/desired/{lan|nat|port-forwarding|cellular}`): validated like the SEMS write,
   stored as desired only. During an activation, `apply.has_newer_changes` indicates when saved settings differ from
   the active snapshot.
3. **Activate** (`POST /{device}/smartems/config/activate[?apply_now=true]`):
   - the changed sections are written to SEMS; this also raises SEMS' *config update scheduled* flag. If a write fails
     the already written sections are restored, nothing is activated and the error is returned. The state is `failed`.
   - the state is `applying` from now on. The device applies the config the next time it contacts SEMS or right away
     with `apply_now=true` / `POST .../config/apply-now`, which runs the SEMS check of the cmd proxy module (only
     possible while that module is connected).
   - while no `update_config` command is pending, the apply phase is `waiting`. Saving does not alter the active
     snapshot or SEMS. A deliberate second Activate request replaces the waiting snapshot with the latest saved
     settings, writes those settings to SEMS, preserves the original poll deadline and trigger latch, and returns
     `replaced_waiting=true`. Once SEMS reports an `update_config` command as `pending`, the phase is `applying`;
     saves still update desired state only, leaving changes unapplied for the next activation after this command
     finishes. A second activation or apply-now trigger is rejected while that command is pending.
   - apply-now requests are latched after a successful trigger and deduplicated until the activation finishes.
4. **Result**: the SEMS command created after the activation tells if the device succeeded.
   - success: the config is **read back from SEMS** and stored as current; desired is left as it is, so changes saved
     while applying show up as unapplied changes again.
   - error / critical / expired: current is written back to SEMS (rollback), desired is kept, the state is `failed`
     with the reason in `apply.last_attempt` (retry = activate again).

The result is checked when the state is requested while `applying` and by a background job
(`DEVICE_CONFIG_RECONCILE_INTERVAL`), which also finishes activations nobody is watching.

## Countdown

On the initial transition to `waiting`, the API stores `apply.last_seen_at` and a fixed
`apply.next_poll_at = last_seen_at + apply.poll_interval_seconds`. Those values survive reloads and saves and are
never recalculated during the activation. The interval is the configured SEMS device poll interval (default 600 s).
The deadline is an estimate: it can lie in the past if the device is late or offline, and is `null` if SEMS had no
usable last-seen time when the activation was written.

## States of the response

`up_to_date` · `unapplied_changes` · `applying` · `failed`. The top-level `applying` remains compatible and
`apply.phase` distinguishes `waiting` from actual device execution (`applying`). `apply.command_status` contains
SEMS' latest relevant command status; `apply.trigger_requested` indicates that apply-now has been triggered.
Offline devices are not a state of their own: the UI combines `applying` / `unapplied_changes` with the connection
status it already has.

## Notes

- The direct SEMS routes (`POST .../config/nat`, `.../port-forwarding`, `.../configure/lan`) still exist and write
  to SEMS immediately. Changes made through them are not tracked in `current_config`.
- Cellular desired/current values are part of this flow. Devices without cellular support expose a disabled/empty
  cellular section; existing rows are populated lazily from SEMS without overwriting existing desired settings.
- Credential diff hints redact PIN and password values; the stored section still carries values needed by the form.
- Only one activation per device runs at a time (`lease_until` + `apply_status`), also across several API instances.
