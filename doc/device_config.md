# Device configuration: save, activate, apply

The device configuration tabs (LAN, NAT, port forwarding) don't write to Smart-EMS (SEMS) when the user saves.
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
2. **Save** (`PUT /{device}/smartems/config/desired/{lan|nat|port-forwarding}`): validated like the SEMS write,
   stored as desired. The response holds the state including the field level `changes` of every section.
3. **Activate** (`POST /{device}/smartems/config/activate[?apply_now=true]`):
   - the changed sections are written to SEMS; this also raises SEMS' *config update scheduled* flag. If a write fails
     the already written sections are restored, nothing is activated and the error is returned. The state is `failed`.
   - the state is `applying` from now on. The device applies the config the next time it contacts SEMS or right away
     with `apply_now=true` / `POST .../config/apply-now`, which runs the SEMS check of the cmd proxy module (only
     possible while that module is connected).
4. **Result**: the SEMS command created after the activation tells if the device succeeded.
   - success: the config is **read back from SEMS** and stored as current; desired is left as it is, so changes saved
     while applying show up as unapplied changes again.
   - error / critical / expired: current is written back to SEMS (rollback), desired is kept, the state is `failed`
     with the reason in `apply.last_attempt` (retry = activate again).

The result is checked when the state is requested while `applying` and by a background job
(`DEVICE_CONFIG_RECONCILE_INTERVAL`), which also finishes activations nobody is watching.

## Countdown

While `applying`, every state response carries `apply.last_seen_at` (the `seenAt` of the device in SEMS) and
`apply.next_poll_at = last_seen_at + apply.poll_interval_seconds`. The interval is `SEMS_LOOKUP_INTERVAL`, the same
setting which decides if a device counts as connected to SEMS (default 3600 s if unset). `next_poll_at` is an
estimate: it lies in the past if the device is late or offline, and it is `null` if SEMS can't be reached. SEMS is
asked for `seenAt` at most every 30 s per device.

## States of the response

`up_to_date` · `unapplied_changes` · `applying` · `failed`. Offline devices are not a state of their own: the UI
combines `applying` / `unapplied_changes` with the connection status it already has.

## Notes

- The direct SEMS routes (`POST .../config/nat`, `.../port-forwarding`, `.../configure/lan`) still exist and write
  to SEMS immediately. Changes made through them are not tracked in `current_config`.
- The cellular configuration is not part of this flow.
- Only one activation per device runs at a time (`lease_until` + `apply_status`), also across several API instances.
