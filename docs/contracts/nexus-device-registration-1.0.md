# Nexus device registration contract 1.0

**Audience:** George / Third Reality Henry, EnableNexus commissioning, Nexus administrators  
**Status:** Development contract on `feature/nexus-solid-agent-registration`  
**Identity:** existing `Device-Id` / MAC. Registration metadata is not proof of identity.

## Purpose

During commissioning a device may suggest a companion name and hardware category. Nexus stores those suggestions on the existing `ai_device` automatic registration path. The device stays unassigned until an administrator binds it.

Nexus must never receive Wi-Fi SSID or password as part of device registration. Those values stay on the device (`wifi.config` is device-side only).

## JSON

Optional object on the existing OTA check-in body and WebSocket hello:

```json
{
  "device_registration": {
    "agent_name": "Betty",
    "device_category": "thirdreality",
    "firmware_version": "2.0.0"
  }
}
```

All three fields are optional. Legacy devices that omit `device_registration` continue to register by MAC as today.

### Categories

| Value | Display |
| --- | --- |
| `thirdreality` | Third Reality Voice Assistant |
| `m5stack` | M5Stack CoreS3 |
| `sensecap` | SenseCAP Watcher |
| `other` | Other |
| `unknown` | Unknown / Legacy Device |

The set is extensible. Unknown values are dropped. Historical rows with a NULL category display as Unknown / Legacy Device and are not relabeled from the old W1-A default.

### Validation

- `agent_name`: trimmed string, 1–64 characters, companion display suggestion only. Not unique. Not authorization.
- `device_category`: one of the supported values, case-insensitive.
- `firmware_version`: 1–20 characters matching `[A-Za-z0-9][A-Za-z0-9._+-]*`.
- Extra keys, including `ssid` and `password`, are ignored and never stored.
- Invalid fields are dropped independently. Registration of the MAC still succeeds.

## Behavior

1. First connection: identify by existing MAC, insert an unbound `ai_device` row if needed, store supplied name / category / firmware, leave `agent_id` NULL.
2. Later connections: refresh last-connected timestamps and firmware when supplied. Do not insert a second row.
3. Administrator `alias` is preserved. Device metadata never overwrites it.
4. After a category is stored, device metadata does not change it. An administrator correction sets `category_locked`.
5. Companion name does not grant Portal access, resident information, assessments, or other privileged capabilities.
6. WebSocket authentication is unchanged in this phase. Treat metadata as untrusted.

## Example device-side wifi.config (not sent to Nexus)

```
#wpa,wep,nopass
type=wpa
ssid=ExampleNetwork
password=example-password
agent_name=Betty
device_category=thirdreality
```

EnableNexus is updated separately and is not part of this Nexus change.
