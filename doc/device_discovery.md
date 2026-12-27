# Device discovery

Device discovery finds the IoT Edge devices that are on the IoT Hub but not in Sealman, and registers them.
It is off by default.

## What it does

- A scan runs at an interval. The first scan starts 60 seconds after the start of the API.
- Only one API process scans at a time. A database lock controls this.
- The scan reads the IoT Edge devices of the hub. A tag filter can limit the result to some of them.
- The scan registers the devices that Sealman does not have, the same way as "Add Device" with a SAS key.
- One scan tries a limited number of devices. The other devices wait for the next scans.
- The scan does not create, change or delete a hub identity. A hub device keeps its current deployment.
  No base deployment is applied.
- Only devices with a SAS key can be registered.
- A device that is no longer on the hub at the time of registration is not created again.
- A new device can take up to one minute more to show in the device list.

The scan does nothing when one of these is true:

- Device discovery is off.
- Azure IoT Edge is off in the platform functions.
- Required device settings of the platform are missing.
- Sealman has no SEMS login.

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
| `tag_filter_value` | text, optional | none | Must not contain `'`. Name and value are set together or not at all. |
| `metadata_map` | list of `{field, tag, default}` | empty | `field` is necessary. `tag` or `default`, or both, are necessary. One entry for each field. |
| `device_type_id` | text | `default` | An existing device type. The new devices get this type. |
| `attempt_limit` | int | `5` | From 1 to 100. |

A field that the PUT body does not have gets its default value. Invalid settings give status 400.

Example body:

```json
{
  "enabled": true,
  "tag_filter_name": "site",
  "tag_filter_value": "plant-1",
  "metadata_map": [
    {"field": "description", "tag": null, "default": "Discovered device"},
    {"field": "countryCode", "tag": null, "default": "XX"},
    {"field": "city", "tag": "city", "default": null},
    {"field": "geoLocation", "tag": "geoLocation", "default": "0,0"}
  ],
  "device_type_id": "default",
  "attempt_limit": 5
}
```

Two environment variables control the speed:

| Variable | Default | Meaning |
|---|---|---|
| `DEVICE_DISCOVERY_INTERVAL` | `300` | Seconds between two scans. |
| `DEVICE_DISCOVERY_BATCH_SIZE` | `10` | Maximum number of devices that one scan tries to register. |

## Metadata

The metadata map fills the device metadata from the twin tags. For each entry, the value is the tag of the hub
device. If the device does not have the tag, the value is the `default` of the entry. An entry with no value is
left out. Only top-level tags are read.

The device type decides which fields are required. The `default` device type requires `description`,
`countryCode`, `city` and `geoLocation`, and its fields apply to all other types too. The map must give each of
these fields a tag or a default. When `enabled` is `true`, the PUT rejects the settings if a required field has
no default in the device type and no entry in the map.

The PUT does not check the default values of the map against the field definitions. A wrong default shows in the
failure list with the step `check`.

**Security:** twin tags become metadata, and metadata decides scope membership. A person who can write the twin
tags of the hub can put a device in a scope.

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
| `check` | A rule of Sealman rejects the device: for example the id, a required field or no SAS key. | status of the error |
| `hub` | The IoT Hub gave an error, or the device is no longer on the hub. | status of the error |
| `sems` | SEMS gave an error. | status of the error |
| `database` | The database gave an error. | `null` |
| `unknown` | Any other error, for example a read timeout. | `null` |

The `error_text` can contain text from the hub or from SEMS. It has a maximum of 1000 characters.

What counts as an attempt:

- An HTTP answer with an error counts. This includes 401 and 5xx from SEMS.
- A timeout after the connection exists counts.
- A failed connection to the hub or to SEMS does not count. The scan stops, and the next scan starts again.

`POST /platform/device-discovery/failed-devices/{device_id}/retry` (permission `platform.config.write`) sets the
attempts of a device to 0. The device leaves the failure list, and a following scan tries it again. The answer is
`{"status": "queued"}`, or status 404 if discovery has no entry for the device id.

A device also leaves the list when it is registered in Sealman, or when the hub query no longer returns it. The
second case includes a change of the tag filter. Its attempts then start at 0 again if it comes back.
