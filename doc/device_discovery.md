# Device discovery

Device discovery finds the IoT Edge devices that are on the IoT Hub but not in Sealman, and registers them.
It is off by default.

## What it does

- A scan runs at an interval. The first scan starts 60 seconds after the start of the API.
- Each API process has its own timer.
- Only one API process scans at a time. A database lock controls this.
- The scan holds a database transaction open on one connection while it runs. If the server has an
  `idle_in_transaction_session_timeout` shorter than a scan, the lock is released early. Two scans at the same
  time are then possible, but they do not create duplicate devices.
- The scan reads the IoT Edge devices of the hub. A tag filter can limit the result to some of them.
- The scan registers the devices that Sealman does not have, the same way as "Add Device" with a SAS key.
  The difference: required fields can stay empty (see [Metadata](#metadata)).
- One scan tries a limited number of devices. The other devices wait for the next scans.
- A scan tries the devices with the fewest failed attempts first, then the oldest. So a device that fails does
  not block new devices.
- The scan does not create, change or delete a hub identity. A hub device keeps its current deployment.
  No base deployment is applied.
- If SEMS already has a device with the same serial number, the registration adopts it. The SEMS device gets the
  platform template, is enabled, and its configuration is installed again. Its other variables are kept. If that
  SEMS device has a different connection string, the registration fails with the step `sems` and status 400.
  Use the tag filter when some hub devices must not be adopted.
- Only devices with a SAS key can be registered.
- A device that is no longer on the hub at the time of registration is not created again.

The scan does nothing when one of these is true:

- Device discovery is off.
- Azure IoT Edge is off in the platform functions.
- Required device settings of the platform are missing.
- Sealman has no SEMS login.
- The device type of the settings does not exist.

A hub device id must be a serial number that SEMS accepts (see `DEVICE_SERIAL_NUMBER_PATTERN` in
[constants.py](../constants.py)). Other ids fail with the step `check`. Use the tag filter to keep other hub
devices out.

## Settings

`GET /platform/device-discovery` reads the settings. It needs the permission `platform.config.read`.
`PUT /platform/device-discovery` replaces them. It needs the permission `platform.config.write`.

| Field | Type | Default | Rule |
|---|---|---|---|
| `enabled` | bool | `false` | The switch. The PUT always needs this field. |
| `tag_filter_name` | text, optional | none | Name of a top-level twin tag. Letters, digits and `_`; no digit at the start. |
| `tag_filter_value` | text, optional | none | Compared with the tag as a string. Must not contain `'`. Name and value are set together or not at all. |
| `device_type_id` | text | `default` | An existing device type. The new devices get this type. |
| `attempt_limit` | int | `5` | From 1 to 100. |

The PUT checks that the device type exists only when `enabled` is `true`.

A field that the PUT body does not have gets its default value. Invalid settings give status 400.

Example body:

```json
{
  "enabled": true,
  "tag_filter_name": "site",
  "tag_filter_value": "plant-1",
  "device_type_id": "default",
  "attempt_limit": 5
}
```

Two environment variables control the speed:

| Variable | Default | Meaning |
|---|---|---|
| `DEVICE_DISCOVERY_INTERVAL` | `300` | Seconds from the end of a scan to the next scan of the same API process. |
| `DEVICE_DISCOVERY_BATCH_SIZE` | `10` | Maximum number of devices that one scan tries to register. |

Each API process runs its own timer. The lock prevents only scans at the same time. With N processes, there can
be up to N scans in one interval. Then more devices are tried in each interval, and a device reaches the attempt
limit faster.

## Metadata

The scan fills the device metadata from the twin tags of the hub device. It copies a tag when the name of the tag
is exactly the same as the key of a field of the device type. The fields of the `default` type apply to all other
types too.

- Only top-level tags are read.
- Only tags with a text, number or boolean value are copied.
- A tag is not copied to a field of type `list`.
- A tag that is null or an empty text is left out.
- A value that the field rules do not accept, for example a wrong type or pattern, is left out.

There are no default values for discovery, and there is nothing to set. Defaults of the device type apply as for
"Add Device".

A required field can stay empty: the scan registers the device and a person fills the field later. Until then the
device belongs to no scope that uses this field. The first update of the metadata of such a device must fill all
required fields in one save; an update that leaves a required field empty gives status 422. "Add Device" still
needs a value for each required field.

**Security:** twin tags become metadata, and metadata decides scope membership. A person who can write the twin
tags of the hub can set device fields, and so put a device in a scope. The scan runs as the system and does not
run the scope check of "Add Device".

## Failure list

A device that fails stays on the failure list, with the reason of the last failure. The next scans try it again.
When it has `attempt_limit` failed attempts, no scan tries it again until a retry.

`GET /platform/device-discovery/failed-devices` (permission `platform.config.read`) lists the devices with one or
more failed attempts:

```json
[
  {
    "device_id": "1002",
    "attempts": 5,
    "failed_step": "check",
    "error_code": 400,
    "error_text": "Hub device 1002 has no SAS key; authentication type selfSigned is not supported",
    "first_seen": "2027-01-15T08:00:00Z",
    "last_attempt": "2027-01-15T08:20:00Z"
  }
]
```

| `failed_step` | Meaning | `error_code` |
|---|---|---|
| `check` | A rule of Sealman rejects the device: for example the id or no SAS key. | status of the error |
| `hub` | The IoT Hub gave an error, or the device is no longer on the hub. | status of the error |
| `sems` | SEMS gave an error. A SEMS error with a body that is not JSON shows as `unknown`. | status of the error |
| `database` | The database gave an error. | `null` |
| `unknown` | Any other error, for example a read timeout. | `null` |

The `error_text` can contain text from the hub or from SEMS. It has a maximum of 1000 characters.

Errors of the scan itself, for example a failed hub query or a skipped scan, are only in the API log. They
give no entry in the failure list. If there are no new devices and the failure list is empty, read the log.

What counts as an attempt. These rules are about errors during the registration of one device. An error of the
hub query stops the scan and counts nothing.

- An HTTP answer with an error counts. This includes 401 and 5xx from SEMS.
- A timeout after the connection exists counts.
- A failed connection to the hub or to SEMS does not count. The scan stops, and the next scan starts again.

`POST /platform/device-discovery/failed-devices/{device_id}/retry` (permission `platform.config.write`) sets the
attempts of a device to 0. The device leaves the failure list, and a following scan tries it again. The answer is
`{"status": "queued"}`, or status 404 if discovery has no entry for the device id.

Apart from a retry, the failure list changes only when a scan gets as far as the compare with the hub. While
discovery is off, the platform is not ready or the hub query fails, the list is not updated.

A device also leaves the list at the next scan after it is registered in Sealman, or after the hub query no
longer returns it. The second case includes a change of the tag filter. Its attempts then start at 0 again if it
comes back.
