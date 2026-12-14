# SEMS configuration template

`sealman-sems-config.twig` is the device configuration template that SEMS renders for every SEMS device. Behaviour is controlled by template variables set on the device (or globally). [sealman-sems-variables.twig](sealman-sems-variables.twig) is the complete variable reference (renders nothing, is not uploaded).

Variables of type *jsonObject* are passed as JSON objects. Entries with missing or invalid fields are skipped silently. The platform backend sets the LAN, NAT, port forwarding, LTE and NTP variables (Device Config); the other per-device variables (firewall, VPN client, `device_authenticationPlain`, ...) have to be set directly in SEMS.

Devices which still hold the former NAT / port forwarding variables (`nat_enabled`, `nat_machine_n*`, `pfwd_name_n`, `pfwd_value_n`) lose these rules when SEMS renders them with this template. `POST /platform/device-network-variables/migrate` converts them on all devices once; the Device Config pages read and rewrite them as well.

## Hardware: EG800

If the SEMS built-in `hardwareVersion` is `EG800`, only `lan1` and `lan2` exist. `lan3` is left out of the network and VLAN config and of the masquerade rules, and NAT, port-forwarding and forward rules that use `lan3` are skipped.

## Network

| Variable | Description | Default |
|---|---|---|
| `dhcp_lan_1`, `ip_lan_1`, `subnet_lan_1`, `gw_lan_1`, `dns_lan_1` | lan1 | static `192.168.2.1/24`, no gateway/DNS; DHCP only if `dhcp_lan_1` is `true` |
| `ip_lan_2`, `subnet_lan_2`, `gw_lan_2`, `dns_lan_2` | lan2 | DHCP unless `ip_lan_2` is set |
| `ip_lan_3`, `subnet_lan_3`, `gw_lan_3`, `dns_lan_3` | lan3 | DHCP unless `ip_lan_3` is set |
| `cellular` | defined: render the `cellular1` block | not rendered |
| `cellular_apn`, `_pin`, `_access_number`, `_auth_method`, `_user`, `_pw`, `_state` | LTE settings | `m2m.tele2.com`, empty, `*99***1#`, empty, empty, empty, `on` |

## NAT (`nat_rules`, jsonObject)

1:1 NAT between any two LAN interfaces, any number of rules.

```json
{
  "machine1": {
    "from": "lan2", "to": "lan3",
    "external_ip": "10.0.0.5", "internal_ip": "192.168.1.5",
    "mode": "both"
  }
}
```

- `from`: interface the external IP lives on. It is added there as a `/32` alias (not for `snat`).
- `to`: interface of the machine behind the NAT.
- `mode`: `both` (default), `dnat` or `snat`.

Generated rules:
- DNAT: `iifname <from> ip daddr <external_ip> dnat to <internal_ip>`
- SNAT: `iifname <to> oifname <from> ip saddr <internal_ip> snat to <external_ip>`

## Port forwarding (`port_forwards`, jsonObject)

Any number of rules, from any LAN interface.

```json
{
  "web": {
    "from": "lan2", "protocol": "tcp",
    "src_port": 8080, "dest_addr": "192.168.1.5", "dest_port": 80
  }
}
```

- `protocol`: `tcp` (default), `udp` or `both`.
- `dest_port` defaults to `src_port`.

Generated rule: `iifname <from> <protocol> dport <src_port> dnat to <dest_addr>:<dest_port>`

## Firewall

**Forward chain, between LAN interfaces.** One variable per direction, value `drop`, `accept` or `none`:

| Variable | Default |
|---|---|
| `fw_forward_lan3_to_lan2` | `drop` |
| `fw_forward_lan2_to_lan3`, `fw_forward_lan1_to_lan2`, `fw_forward_lan2_to_lan1`, `fw_forward_lan1_to_lan3`, `fw_forward_lan3_to_lan1` | `none` (no rule) |

Port-forwarded and NATed traffic is also subject to these rules. Set `fw_forward_lan3_to_lan2` to `none` to remove the default drop.

**Allow rules (forward chain).** Any value enables the rule: `custom_fw_allow_http` (tcp 443), `custom_fw_allow_ftp` (21), `custom_fw_allow_sftp` (22), `custom_fw_allow_opc` (4840).

## Azure IoT Edge

The `azure` block is rendered only if `azure_provisioning` is `manual` or `dps` and `azure_iot_edge_enabled` is not `false`.

| Variable | Description |
|---|---|
| `azure_provisioning` | `manual` or `dps` |
| `device_connection_string` | for `manual` |
| `iotedge_dps_id_scope` | for `dps` |
| `edge_agent_image` | default `mcr.microsoft.com/azureiotedge-agent:1.4` |
| `iotedge_registry_url`, `_username`, `_password` | registry credentials, default `docker.io`, empty, empty |

## SEMS connection

`sems_device_url` (default `sems.localhost`), `sems_polling_interval` (`600`), `sems_edgegatewayvcc` (`false`), `sems_skip_ssl_verification` (`false`), `sems_certificate` (empty).

`sems_edgegatewayvcc` is `true` on devices of the SEMS device type `Edge gateway with VPN Container Client`. The global value only selects the device type of newly created devices (the platform creates both device types with the same template content); it is set per device at creation and never pushed to existing devices.

Credentials: if `device_authenticationPlain` is set, user `auth` with that password is used. Otherwise `sems_device_user` (default `edgeGateway`) and `sems_device_password` (default `123456`).

## Containers

- `static_compose_files` (jsonObject `{"<stack>": "<compose YAML>"}`): extra compose stacks.
- `container_registry_auths` (jsonObject `{"<registry>": {"auth": "<base64 user:pass>"}}`): registry logins.
- VPN container client (stack `vpncontainerclient`): rendered if `vpncc_enabled` is `true`; defaults to the value of `sems_edgegatewayvcc`.

| Variable | Default |
|---|---|
| `vpncc_image` | `welotec/vpncc:latest` |
| `vpncc_vss_address` | `sems_device_url` |
| `vpncc_api_user` | `vpn-container-client` |
| `vpncc_api_key` | `1234` |

## Other

- `ntp_server` (default empty) and `fallback_servers` (default `0.de.pool.ntp.org 1.de.pool.ntp.org 2.de.pool.ntp.org 3.de.pool.ntp.org`).
- `adminCryptSha512`: SHA-512 crypt hash for the `admin` user, otherwise a built-in hash is used.
