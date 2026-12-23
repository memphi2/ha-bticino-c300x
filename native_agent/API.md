# Native Agent API Contract

This document describes the HTTP contract exposed by the C300X native agent.
Home Assistant treats this API as a compatibility boundary: response field names,
endpoint paths, authentication rules, side effects, and confirmation tokens
should not change without a deliberate integration migration.

The native binary deliberately serves plain local HTTP only. Deploy it on the
trusted Home Assistant/device segment, or terminate HTTPS in a local reverse
proxy if a site needs TLS.

## Versioning

- HTTP base path: `/api/v1`
- Current agent version: `4.0.1`
- Self-test contract version: `api_version: "1.1"`
- Normal payloads are JSON unless an endpoint explicitly returns binary media.

`agent.self_update_file_set_version` advertises the updater's supported payload
file set (`1` when the field is missing). A bundle's `update_file_set_version`
declares the minimum required set. Set `2` includes `C300XRingerControl.qml`,
set `3` adds `C300XEnergy.qml`, and set `4` is the retired 2.4.1 energy-view set.
Set `5` adds the 2.5 display navigation, optional-page, Consumers and alert
components. Set `6` adds the shared checks/optional-page views and Situations.
Set `7` adds the display adapter of the Classe 100X (`qml/c100x_bundle.sh`). It
is mandatory on a C100X only: a C300X checks it with the rest of a package,
never installs it, and also takes a package without it. A change of the adapter
alone is neither a display-patch nor a script change.
The matching native agent and complete display bundle are required;
updating the HA integration alone does not install these GUI components.
When the installed self-updater cannot install the target file set, Home
Assistant first installs and verifies the new executable, then completes the
payload once through that updater using the same maintenance token. A matching
manifest hash alone does not make an updater with a lower file set capable of
installing new files.

Unknown `/api/v1` paths respond with `501 Not Implemented` and
`{"ok": false, "error": "not_implemented"}`. Home Assistant treats that as an
unsupported capability, not as a repair signal.

## Listeners

The agent has two HTTP listeners:

- API listener: configured by `listen.host`, `listen.apiPort`, and
  `listen.allowLan`.
- UI listener: loopback display bridge listener on `127.0.0.1`, port
  `listen.uiPort` (reported as `ui_listen_host`/`ui_port`). It is intended for
  QML pages running on the device. Every display call follows `listen.uiPort`:
  the Display patch writes the port into the patched `MainApp.qml` and
  `EventManager.qml`, and all other pages take it from there. After a port
  change, restart the agent and reapply the Display patch; until then the patch
  is reported as partially patched. On the C100X the activation writes the
  port into the patched `main.qml`, which hands it to the adapter; after a
  port change, restart the agent, then restore the display and activate it
  again (see [C100X display activation](#c100x-display-activation)).

Public UI listener endpoints are documented separately under
[Loopback UI API](#loopback-ui-api).

## Authentication

There are two independent authorization layers.

### API Token

Normal `/api/v1` endpoints require the configured device-agent API token unless
`api.noAuth=true`.

Clients send the token in the HTTP `Authorization` header using the bearer
scheme. Do not log or expose the header value.

`GET /api/v1/health` and `POST /api/v1/identity/proof` are always
unauthenticated; the proof route never returns the token. `GET /` and
`GET /setup` are served only while `api.noAuth=true`.

Every API listener route except `GET /` and `GET /setup` refuses, with 403
`cross_site_request`, a request whose `Origin` header is not this host, and a
non-GET request whose `Content-Type` is `text/plain`,
`application/x-www-form-urlencoded` or `multipart/form-data`: what a web page
of another site can send without a CORS preflight. Clients send JSON and no
`Origin`, as Home Assistant does.

### Maintenance Token

Maintenance endpoints require the maintenance token through the
`X-Bticino-C300X-Maintenance-Token` header unless the temporary bootstrap window
`maintenance.allowNoAuth=true` is open.

Maintenance endpoints remain disabled unless `maintenance.enabled=true` and the
individual maintenance module is enabled in config, for example firewall, QML
patching, GUI reload, SSH, or MQTT migration.

### Bootstrap Defaults

`native_agent/config.example.json` intentionally starts with:

- `api.noAuth=true`
- `maintenance.enabled=true`
- `maintenance.allowNoAuth=true`
- empty API and maintenance tokens

This allows first setup through `/setup` or Home Assistant. Once tokens are
configured, setup completion closes `api.noAuth` and noAuth maintenance access.
The setup page never returns token values; it only reports configured flags and
non-secret fingerprints.
It has no stair light address: Home Assistant owns it (see
[`POST /api/v1/maintenance/auth`](#post-apiv1maintenanceauth)).

## Common Response Rules

Successful JSON responses normally include:

```json
{"ok": true}
```

Error responses normally include:

```json
{"ok": false, "error": "error_code"}
```

Common status codes:

| Status | Meaning |
| --- | --- |
| `200 OK` | Request succeeded. |
| `201 Created` | Runtime subscription or text memo was created. |
| `202 Accepted` | Display wake-up or smart home panel request accepted, or reboot, agent removal or restart scheduled. |
| `400 Bad Request` | Invalid body, missing field, invalid id, or missing confirmation token. |
| `401 Unauthorized` | Normal API token is missing or invalid. |
| `403 Forbidden` | Maintenance token is missing/invalid or maintenance is disabled, the endpoint requires loopback, a required UI header is missing, or a panel program upload names another checksum than the pinned one (`panel_digest_not_allowed`). |
| `404 Not Found` | Setup disabled, media item missing, feature disabled, or maintenance module disabled (`maintenance_disabled`). |
| `405 Method Not Allowed` | Wrong method on a loopback UI route. |
| `409 Conflict` | The request conflicts with the current device, media or agent state, for example an agent update while `/` is already writable. |
| `408 Request Timeout` | The panel program's upload stalled for ten seconds. |
| `411 Length Required` | A panel program upload without `Content-Length`. |
| `413 Payload Too Large` | HTTP body exceeded the static parser buffer, or a panel program exceeds 4 MiB. |
| `429 Too Many Requests` | Snapshot requested less than two seconds after the previous one. |
| `500 Internal Server Error` | Agent-side operation failed. |
| `501 Not Implemented` | Unknown endpoint. |
| `502 Bad Gateway` | Home Assistant callback/display bridge is unavailable, or an OpenWebNet command failed or was not sent (`openwebnet_busy`, `client_gone`). |
| `503 Service Unavailable` | Resource busy or inactive (transfer slots, system metrics, snapshot source, ringer GUI, display command), or a media action was not run (`media_busy`, `client_gone`). |
| `504 Gateway Timeout` | The GUI did not acknowledge a ringer command within five seconds, or a QML write passed its deadline (`qml_patch_timeout`). |

Requests that send OpenWebNet commands and the media actions (activate, stop,
answer, hangup, home call start and stop) run one at a time each, in the order
they arrived; the others wait for their turn with the connection open. Three
requests may wait in all. One more is answered `openwebnet_busy` (502) or
`media_busy` (503): nothing was sent or changed, and the request can be
repeated. A request that had to wait and whose caller has closed the
connection meanwhile, also only its sending side, is not run and answered
`client_gone`; of the media actions this applies to the three that start
something, a stop still runs unless a new request needed its place. A
maintenance POST that replaces the agent configuration (auth, MQTT, legacy
MQTT, MQTT migration) is no such waiting request and takes none of the three
places. Once it is admitted it is held while a bus command or a media
operation of another request is running or not yet answered, which can be
several in a row, and is applied afterwards. A write whose caller has closed
the connection, also only its sending side, is never applied and answered
502 `client_gone`, held or not. A request that waited for a worker while
such a write changed the API token is answered 401 without having run.

Request bodies are parsed from JSON. Unknown fields should be ignored unless the
handler explicitly validates the whole object.

No endpoint should ever echo API tokens, maintenance tokens, webhook tokens,
shared secrets, SIP secrets or raw config file contents. Status endpoints use
boolean flags and fingerprints instead. The one exception is
`GET /api/v1/events/subscriptions`: it lists each subscription's
`callback_url` as it was registered, behind the API token, so that the client
that registered it can recognize its own entry.

## Startup CLI Diagnostics

The native binary supports a read-only startup diagnosis mode:

```bash
c300x-agent-native --config /path/to/config.json --diagnose-startup
```

This command validates and parses the effective config, prints a JSON startup
plan to stdout, and exits without opening API/UI listeners, starting RTSP/media,
or writing files. It is intended for cases where the API is unavailable because
the agent exits during startup.

Fatal startup failures use stable stderr reasons before returning exit code `2`,
for example `config_error`, `api_token_missing`, `api_bind_failed`,
`ui_bind_failed`, `runtime_alloc_failed`, or `video_runtime_start_failed`.

## Endpoint Index

| Method | Path | Auth | Side effects |
| --- | --- | --- | --- |
| `GET` | `/` | setup/noAuth | Serves setup page only while bootstrap is open. |
| `GET` | `/setup` | setup/noAuth | Same as `/`. |
| `GET` | `/api/v1/health` | none | None. |
| `POST` | `/api/v1/identity/proof` | none | None. |
| `GET` | `/api/v1/capabilities` | API | None. |
| `GET` | `/api/v1/self-test` | API | None. |
| `GET` | `/api/v1/state` | API | None. |
| `GET` | `/api/v1/diagnostics` | API | None. |
| `GET` | `/api/v1/system/metrics` | API | None. |
| `GET` | `/api/v1/device-user` | API | None. |
| `GET` | `/api/v1/display-bridge` | API | None. |
| `POST` | `/api/v1/display-bridge` | API | Updates runtime display bridge callback config. |
| `POST` | `/api/v1/display-bridge/events` | API | Wakes local display listeners for one topic. |
| `POST` | `/api/v1/display/alert` | API | One immediate delivery to a waiting GUI alert connection; no deferred queue. |
| `GET` | `/api/v1/display/screen` | API | Returns `on` as a boolean or 503 `screen_unknown` without a confirmed GUI reading. |
| `POST` | `/api/v1/display/smart-home` | API | Open Smart Home once. No body or query. Acceptance confirms delivery, not visibility. |
| `GET`, `POST` | `/api/v1/display/brightness` | API bearer | Read `maximum` and `brightness` (null in standby). Set `brightness` from 1 to the maximum on a lit display. Does not wake the monitor. |
| `GET` | `/api/v1/events/recent` | API | None. |
| `GET` | `/api/v1/events/subscriptions` | API | None. |
| `POST` | `/api/v1/events/subscriptions` | API | Adds or replaces a runtime event subscription. |
| `DELETE` | `/api/v1/events/subscriptions/{id}` | API | Removes a runtime event subscription. |
| `POST` | `/api/v1/stair-light/actions/activate` | API | Presses the stair light and releases it 100 ms later. |
| `POST` | `/api/v1/locks/{id}/actions/unlock` | API | Sends the lock command of the station's default outdoor unit. |
| `GET` | `/api/v1/activations` | API | None. |
| `POST` | `/api/v1/activations/{id}/actions/run` | API | Runs one configured activation. |
| `GET` | `/api/v1/smartphone-forwarding` | API | Reads forwarding state. |
| `POST` | `/api/v1/smartphone-forwarding` | API | Changes forwarding mode. |
| `GET` | `/api/v1/ringer` | API | Reads ringer mute and volume state. |
| `POST` | `/api/v1/ringer` | API | Changes ringer mute state or volume. |
| `GET` | `/api/v1/wifi` | API | Reads the Wi-Fi link and the power save setting. |
| `POST` | `/api/v1/wifi` | API | Saves and applies the Wi-Fi power save setting. |
| `GET` | `/api/v1/announcements` | API | Reads whether a sound is playing and how the last one ended. |
| `POST` | `/api/v1/announcements/audio` | API | Writes one piece of the sound file to play. |
| `POST` | `/api/v1/announcements/actions/play` | API | Plays the sound file over the device speaker. |
| `POST` | `/api/v1/announcements/actions/stop` | API | Ends the sound that is playing. |
| `GET` | `/api/v1/mic` | API | Reads whether the microphone is captured and how the last capture ended. |
| `POST` | `/api/v1/mic/actions/start` | API | Switches the station's microphone on; the answer is its sound. |
| `POST` | `/api/v1/mic/actions/stop` | API | Ends the capture. |
| `GET` | `/api/v1/display/live-cameras` | API | Reads the cameras named for the live view on the station display and the view's state. |
| `POST` | `/api/v1/display/live-cameras` | API | Names a camera with its RTSP address, changes it, or forgets it. |
| `POST` | `/api/v1/display/live-cameras/actions/stop` | API | Ends the view that is shown. |
| `POST` | `/api/v1/display/dashboard-touch/check` | API (bearer also in no-auth mode) | Checks a touch renderer's proof and pairs with it; sends no gesture. |
| `GET` | `/api/v1/panel` | API | The smart home panel's state, setting and program checksum. |
| `GET`, `PUT` | `/api/v1/panel/binary` | API (bearer also in no-auth mode) | Reads the checksum of the panel program in station RAM, or uploads the pinned program as the raw body with `X-C300X-SHA256`. |
| `POST` | `/api/v1/panel/config` | API (bearer also in no-auth mode) | Switches the panel on or off (`{"enabled":true}`), in RAM only. |
| `GET` | `/api/v1/panel/session` | API (bearer also in no-auth mode) | Upgrade to `c300x-panel`: the connection becomes the panel program's stdin and stdout. |
| `GET` | `/api/v1/panel/resume` | API (bearer also in no-auth mode) | Upgrade to `c300x-panel` and reconnect to the existing offline panel without starting another process. |
| `POST` | `/api/v1/panel/audio` | API (bearer also in no-auth mode) | Upgrade to `c300x-audio` for one live speaker stream during an active panel session. |
| `GET`, `POST` | `/api/v1/display/touch-tone` | API | Reads GUI-confirmed touch tone; POST `{"enabled":true}` waits up to five seconds for GUI acknowledgement. Requires the Display patch. |
| `GET` | `/api/v1/answering-machine` | API | Reads answering-machine state. |
| `POST` | `/api/v1/answering-machine` | API | Changes answering-machine enabled state. |
| `GET` | `/api/v1/answering-machine/messages` | API | Lists video messages. |
| `GET` | `/api/v1/answering-machine/messages/{id}/video` | API | Returns video message media. |
| `POST` | `/api/v1/answering-machine/messages/actions/delete` | API | Deletes selected video messages. |
| `GET` | `/api/v1/memos` | API | Lists text and voice memos. |
| `POST` | `/api/v1/memos/text/actions/create` | API | Creates one text memo. |
| `GET` | `/api/v1/memos/voice/{id}/audio` | API | Returns voice memo audio. |
| `POST` | `/api/v1/memos/actions/delete` | API | Deletes selected memos. |
| `GET` | `/api/v1/video/doorbell` | API | None. |
| `GET` | `/api/v1/video/doorbell/status` | API | None. |
| `GET` | `/api/v1/video/doorbell/snapshot` | API | Reads the active video framebuffer into bounded RAM and returns BMP data for HA-side conversion. Optional `width` (64-800) and `height` (64-480), both or neither, give the image size; without them it is the display size scaled to fit 800x480. Any other value answers `400 invalid_snapshot_size`; a request within two seconds of the previous one answers `429 snapshot_throttled`, and no readable video frame answers `503 snapshot_unavailable`. No file writes, video activation or call answer. |
| `GET` | `/api/v1/video/doorbell/snapshot/high` | API bearer required | Returns a cached complete `video/h264` Annex B IDR (up to 256 KiB) from the first press of the active ring's High feed, with an opaque `X-C300X-Video-Generation` for the current SIP media session. Returns `404 ring_high_snapshot_disabled` when the active ring started on Low (without an active ring: when Doorbell calls is Low; a changed setting applies to the next ring), `409 ring_high_snapshot_unavailable` without a current usable frame, or `409 ring_high_snapshot_unattributed` when a newer press invalidates this dialog's still. Does not start media or answer a call. This is a station-level still, not attributed to an outdoor unit. |
| `POST` | `/api/v1/video/doorbell/audio` | API | Updates runtime-only doorstation downstream audio gain. |
| `POST` | `/api/v1/video/doorbell/audio/actions/learn-hum` | API | Learns the hum notch bank from the door sound, in RAM; starts agent-owned on-demand doorbell media while none runs and stops it again. |
| `GET` | `/api/v1/video/doorbell/audio/hum-learning` | API | None. |
| `POST` | `/api/v1/video/doorbell/actions/activate` | API | Starts or renews on-demand doorbell media. |
| `POST` | `/api/v1/video/doorbell/actions/stop` | API | Stops agent-owned on-demand doorbell media. |
| `GET`, `POST` | `/api/v1/video/picture` | API | GET reads brightness, contrast and saturation; POST changes one of them on the active video source. |
| `GET` | `/api/v1/calls/doorbell` | API | None. |
| `GET` | `/api/v1/calls/doorbell/status` | API | None. |
| `GET` | `/api/v1/calls` | API | Sends the station the question for its call state (`*#8**35##`) once, without waiting for the answer, while none was seen since the agent started. |
| `POST` | `/api/v1/intercom/actions/call` | API | Asks the station for its call state (`*#8**35##`) and, while it is idle, sends `*8*1#<kind>#2#<own where>*<target>##`: the station calls one of its internal (kind 6) or external (kind 7) intercom units, or every indoor unit with the general call (kind 6, target 4) or the pager (kind 14, target 4). |
| `POST` | `/api/v1/intercom/actions/hangup` | API | While the agent follows a live intercom call, sends `*8*3#<kind>#2*4<own where>##`: the station ends it. |
| `POST` | `/api/v1/intercom/calls/{intercom_call_id}/actions/hangup` | API | Ends only that live intercom call. A stale call ID cannot end its replacement. |
| `POST` | `/api/v1/calls/{call_id}/actions/answer` | API | Answers the current ring call locally. |
| `POST` | `/api/v1/calls/{call_id}/actions/hangup` | API | Hangs up the current ring call or stops the current view; none when the agent holds no leg of the call. |
| `POST` | `/api/v1/calls/{call_id}/actions/answer-capture`, `.../hangup-capture` | API | Acts only on the current ring matching `press_seq` in the JSON body. Optional `unit` also requires that entrance to be confirmed by a caller frame. `answer-capture` requires a still-ringing call; an already answered call returns `409`. |
| `GET` | `/api/v1/outdoor-units` | API | None (reads the station's archive on every request). |
| `GET` | `/api/v1/station/inventory` | API | Lists configured functions and their addresses; does not operate them. |
| `GET` | `/api/v1/cameras` | API | Reads the station's named surveillance cameras; never creates outdoor units or locks. |
| `GET` | `/api/v1/outdoor-units/{id}/video/snapshot`, `/api/v1/cameras/{id}/video/snapshot` | API | Reads one frame from the exact live fixed outdoor or TVCC stream. |
| `POST` | `/api/v1/cameras/{id}/actions/activate` | API | Selects a catalog source for on-demand media; optional boolean `audio`. |
| `POST` | `/api/v1/outdoor-units/{unit_id}/actions/unlock` | API | Sends the lock command of that outdoor unit. |
| `POST` | `/api/v1/outdoor-units/{unit_id}/actions/unlock-call` | API | Sends the lock command only while the named call of that unit is current. |
| `POST` | `/api/v1/outdoor-units/{unit_id}/actions/unlock-recorded-ring` | API | Sends the lock command only for the recorded press (`press_seq`) of that unit. |
| `GET` | `/api/v1/station/busy-tone` | API | Reads whether the soft busy tone lies over the station's tones. |
| `POST` | `/api/v1/station/busy-tone` | API | Lays the soft busy tone over the station's tones or gives them back. |
| `GET` | `/api/v1/calls/home` | API | None. |
| `GET` | `/api/v1/calls/home/status` | API | None. |
| `POST` | `/api/v1/calls/home/actions/start` | API | Starts a local Home Call. |
| `POST` | `/api/v1/calls/home/actions/stop` | API | Stops a local Home Call. |
| `GET` | `/api/v1/maintenance/auth` | API/maintenance/read or API noAuth | None. |
| `POST` | `/api/v1/maintenance/auth` | maintenance/write or bootstrap | Writes auth/bootstrap config. |
| `GET` | `/api/v1/maintenance/ssh` | maintenance | Reads SSH service state. |
| `GET` | `/api/v1/maintenance/display-channel` | maintenance | Reads the display channel setting and running state. |
| `GET` | `/api/v1/maintenance/wlan-filter` | maintenance | Returns WLAN filter compatibility, selection and live status. |
| `POST` | `/api/v1/maintenance/wlan-filter` | maintenance | Enables or removes the matching WLAN filter. |
| `POST` | `/api/v1/maintenance/display-channel` | maintenance | Sets the display channel setting without restarting. |
| `POST` | `/api/v1/maintenance/ssh` | maintenance | Starts or stops SSH. |
| `POST` | `/api/v1/maintenance/ssh/actions/start` | maintenance | Starts SSH after confirmation. |
| `POST` | `/api/v1/maintenance/ssh/actions/stop` | maintenance | Stops SSH after confirmation. |
| `POST` | `/api/v1/maintenance/reboot` | maintenance | Schedules reboot after confirmation; with `only_if_idle` only on a quiet station, else `409 station_busy`. |
| `GET` | `/api/v1/maintenance/c100x-display` | maintenance | C100X only: reads the display activation state. |
| `POST` | `/api/v1/maintenance/c100x-display/actions/activate` | maintenance | C100X only: prepares the display pages and reboots once idle. |
| `POST` | `/api/v1/maintenance/c100x-display/actions/restore` | maintenance | C100X only: restores the original display and reboots once idle. |
| `POST` | `/api/v1/maintenance/agent/actions/remove` | maintenance | Schedules agent removal after confirmation. |
| `POST` | `/api/v1/maintenance/agent/actions/restart` | maintenance | Restarts the native agent after confirmation; with `only_if_idle` only on a quiet station, else `409 station_busy`. |
| `GET` | `/api/v1/maintenance/update/status` | maintenance | Reads staged update state. |
| `POST` | `/api/v1/maintenance/update/prepare` | maintenance | Creates staged update directory. |
| `POST` | `/api/v1/maintenance/update/file` | maintenance | Writes one staged update chunk. |
| `POST` | `/api/v1/maintenance/update/apply` | maintenance | Verifies and installs staged update. |
| `POST` | `/api/v1/maintenance/config/actions/normalize` | maintenance | Rewrites config with current schema. |
| `POST` | `/api/v1/maintenance/device-user/actions/ensure-homeassistant` | maintenance | Creates or repairs HA media user/routing. |
| `POST` | `/api/v1/maintenance/device-user/actions/restore-homeassistant-setup` | maintenance | Takes the HA label, smartphone addition and routing patch off. |
| `GET` | `/api/v1/maintenance/mqtt` | maintenance | Reads native MQTT bridge state. |
| `POST` | `/api/v1/maintenance/mqtt` | maintenance | Enables/disables native MQTT bridge. |
| `POST` | `/api/v1/maintenance/mqtt/actions/migrate-legacy` | maintenance | Imports legacy MQTT config into native bridge. |
| `GET` | `/api/v1/maintenance/legacy-mqtt` | maintenance | Reads legacy MQTT script state. |
| `POST` | `/api/v1/maintenance/legacy-mqtt` | maintenance | Enables/disables legacy MQTT script. |
| `POST` | `/api/v1/maintenance/gui/actions/reload` | maintenance | Reloads the C300X GUI. |
| `GET` | `/api/v1/maintenance/firewall` | maintenance | Reads IPv4 firewall patch state. |
| `POST` | `/api/v1/maintenance/firewall/actions/apply` | maintenance | Applies IPv4 firewall patch. |
| `POST` | `/api/v1/maintenance/firewall/actions/restore` | maintenance | Restores IPv4 firewall file. |
| `GET` | `/api/v1/maintenance/ipv6-firewall` | maintenance | Reads IPv6 firewall patch state. |
| `POST` | `/api/v1/maintenance/ipv6-firewall/actions/apply` | maintenance | Applies IPv6 firewall patch. |
| `POST` | `/api/v1/maintenance/ipv6-firewall/actions/restore` | maintenance | Restores IPv6 firewall file. |
| `GET` | `/api/v1/maintenance/qml-patch` | maintenance | Reads QML patch state. |
| `POST` | `/api/v1/maintenance/qml-patch/actions/apply-core` | maintenance | Applies core media QML hook. |
| `POST` | `/api/v1/maintenance/qml-patch/actions/restore-core` | maintenance | Restores core media QML hook. |
| `POST` | `/api/v1/maintenance/qml-patch/actions/apply` | maintenance | Applies full display QML patch. |
| `POST` | `/api/v1/maintenance/qml-patch/actions/restore` | maintenance | Restores full display QML patch. |
| `GET`, `POST` | `/api/v1/maintenance/video-resolution` | maintenance | Reads or saves High or Low for live views (the station camera and, on 1.7.19 and 2.0.2, the outdoor units) and for doorbell calls, as far as the station offers each. |
| `GET` | `/api/v1/maintenance/camera-quality` | maintenance | Reads size, bit rate and frame rate of the camera stream Home Assistant receives (the low one on firmware 3.0.x). |
| `POST` | `/api/v1/maintenance/camera-quality` | maintenance | Saves them and restarts the device after confirmation. |
| `GET` | `/api/v1/maintenance/camera-quality/low` | maintenance | C300X 1.7.19 and 2.0.2: reads the Low stream's values. |
| `POST` | `/api/v1/maintenance/camera-quality/low` | maintenance | C300X 1.7.19 and 2.0.2: saves the Low values and restarts the device after confirmation. |
| `GET` | `/api/v1/maintenance/audio-codec` | maintenance | Reads the device audio codec (speex/PCMU) state. |
| `POST` | `/api/v1/maintenance/audio-codec/actions/apply` | maintenance | Switches the device to PCMU and reboots after confirmation. |
| `POST` | `/api/v1/maintenance/audio-codec/actions/restore` | maintenance | Switches the device to speex and reboots after confirmation. |

## Health, Capabilities, State

### `GET /api/v1/health`

Authentication: none.

Side effects: none.

Response:

```json
{"ok": true, "agent": "native-c", "version": "2.4.0"}
```

### `POST /api/v1/identity/proof`

Authentication: none. Side effects: none.

Home Assistant uses this before it follows the station to a new address. The
station proves that it holds the API token without sending it:

```json
{"nonce": "<64 lowercase hex characters>"}
```

```json
{"ok": true, "id": "c300x-...", "proof": "<64 lowercase hex characters>"}
```

`proof` is HMAC-SHA256 with the API token as key over
`c300x-identity-v1\n<id>\n<local IPv4>:<local port>\n<nonce>`, where the
address and port are the ones this connection arrived on. A relay that forwards
the nonce to the real station therefore gets a proof for the station's address,
not its own. Errors: `400 invalid_nonce`; `404 identity_proof_unavailable`
when `api.noAuth=true`, the token is shorter than 32 characters, or the
connection is not IPv4.

### `GET /api/v1/capabilities`

Authentication: normal API token.

Side effects: none.

Returns agent metadata, device metadata, and feature flags. Home Assistant uses
this endpoint during setup to decide which entities, repair flows, media paths,
and maintenance controls are supported.

Important top-level fields:

- `api_version`
- `agent.version`
- `agent.implementation`
- `agent.takeover_pending`: true after an update from 3.7.0 until a start of
  the station has taken over the earlier agent's patches (see
  [Station File Patches](#station-file-patches))
- `agent.panel_sha256`: the SHA-256 (64 lowercase hex digits) of the one
  [smart home panel](#smart-home-panel) program this agent build runs, or
  `null` for a build without one. The panel has no version of its own: it
  belongs to the agent build and changes only with it.
- `device.id`: `c300x-` and the twelve hex digits of the MAC address of
  `wlan0`, made at the first start and kept as `device.stationId` in the
  config. No other interface stands in (`usb0` has the same address on every
  station, `eth0` a random one): without `wlan0` or with a locally
  administered, group or zero address there, a first start ends with
  `fatal: station_id_unavailable`. The agent never replaces a stored id; the
  installer of a new setup writes the config without one.
- `device.model`: `C300X` or `C100X`, read on the device; the agent config
  names no model (a `device.model` key of an older config is ignored and
  dropped at the next save). The station names it in `<webserver_type>` of
  `/home/bticino/sp/dbfiles_ws.xml`; the display program (`BtClass100` on the
  C100X) and Qt5 library corroborate that declaration; they do not select
  the profile. Missing or unrecognized identity falls back to C300X Qt4.
- `device.model_check`: `ok` (markers corroborate the declaration), `unread`
  (unknown model, no conflicting markers) or `mismatch` (the markers
  contradict the declaration or fallback, or the station declares a model or
  firmware the agent does not support: of the Classe 300X Qt 4 firmwares only
  `1.7.19` and `2.0.2`). A mismatch keeps maintenance
  read-only: no patch, restore, GUI restart, or C100X activation is performed.
  `qml_patch.sh` takes model, check and display kind from
  `c300x-agent-native --device-profile` (one line: `C300X ok qt4_ondisk`);
  without an answer it writes nothing.
- `device.display_kind`: `qt4_ondisk` (C300X 1.7.19/2.0.2), `qt5_rcc` (C300X
  3.0.x, display files built into the program) or `qt5_ondisk` (C100X)
- `device.camera`: `high_res` when the camera resolution can be switched,
  `fixed` otherwise
- `device.board`: the board as the kernel names it (the `Hardware` line of
  `/proc/cpuinfo`, else the device-tree model), for example
  `BTicino ZIA board HW Rev 3`; empty when it cannot be read
- `device.article`: the article number from `/var/tmp/flags/codename` without
  its padding, for example `344642`; empty where the station has none (C100X)
- `device.firmware`: `<ver_webserver>` from the same XML file; empty when it
  cannot be read. The agent config names no firmware (a `device.firmware` key
  of an older config is ignored and dropped at the next save).
- `capabilities.stair_light.default_address`: where the stair light is
  switched when a request names no address, resolved as
  `POST /api/v1/stair-light/actions/activate` resolves it: the configured
  `device.stairLightDefaultAddress`, else the station's own address from
  `conf.xml`; empty when there is neither. Home Assistant shows the light's
  estimated state at this address.
- `capabilities`. `touch_tone`, `display_alerts`, `display_bridge` and
  both `ringer.mute` and `ringer.volume` are reported on every C300X; on the C100X only once
  the display adapter was confirmed in its trial boot (see
  [C100X display activation](#c100x-display-activation)).
  `maintenance.gui_reload` is not offered on the C100X, whose display program
  the agent does not restart.
  `wifi` is `{"supported":true,"power_save":true}` on every station: the
  Wi-Fi facts in the system metrics and [`/api/v1/wifi`](#get-apiv1wifi).
  `mic_capture` is `{"supported":true,"cue":true}` where the agent can send
  the station's microphone to a client; `cue` tells whether it can play a
  tone on the station before and after, see [Microphone](#microphone).
  `display` is `{"live_camera":true}` where the station can show a camera's
  live video (see [Live camera view](#live-camera-view)): a C300X that
  declares firmware 1.7.19 or 2.0.2, and `false` on every other station.
  `smart_home_panel` is `true` where `display.live_camera` is and the agent
  was built with a pinned panel program checksum (see
  [Smart home panel](#smart-home-panel)); otherwise `false`.

### `GET /api/v1/state`

Authentication: normal API token.

Side effects: none.

Returns a cached aggregate state. Home Assistant falls back to it for
smartphone forwarding when that endpoint is unsupported, and for ringer and
answering-machine status when the dedicated read fails (for example
`409 ringer_gui_busy`).

### `GET /api/v1/diagnostics`

Authentication: normal API token.

Side effects: none.

Returns runtime diagnostics without secrets. The payload includes non-secret
write counters such as:

- `agent_write_count`
- `last_write_class`
- `last_write_reason`
- `qml_patch_last_action`

`agent_init_script_present` and `agent_init_link_ok` tell whether the start
script and its boot link are in place. `agent_started_after_boot_seconds` is
the station's uptime at the moment the agent started: a small value means the
boot link started it, a value near the station's uptime a later start by hand.
`patches_held` is true while the boot guard keeps the agent's patches of the
station's files off (see [Station file patches](#station-file-patches)).

Media diagnostic fields describe ownership and bridge state without exposing
tokens, callback URLs, or raw packet data.

### `GET /api/v1/system/metrics`

Authentication: normal API token.

Side effects: none.

Returns the latest completed system-metrics snapshot, also used by
`system.metrics_changed` events. Reading this endpoint never takes a new CPU
sample or changes the sampling schedule. CPU usage is `null` until two counter
readings are available. If monitoring is disabled, the endpoint returns HTTP 503
with `error: "system_metrics_inactive"`.

HTTP and event payloads carry snapshot metadata:

- `instance_id`: random 32-character hexadecimal identifier for this agent run.
- `sample_sequence`: increasing integer, starting at 1 within each instance.
- `sample_age_ms`: monotonic age of the sample when the payload is serialized.
- `sample_interval_ms`: actual interval between counter readings; 0 initially.
- `sample_interval_seconds`: configured sampling cadence, normally 30 seconds.
- `heartbeat_seconds`: configured maximum interval between successful pushes
  when values are unchanged, normally 600 seconds.

A regular sample is pushed when CPU usage, a load value or memory usage differs
from the last delivered snapshot by `systemMetrics.changePercent` percentage
points or more (default 5), when the temperature differs by that percentage,
when a value appears or disappears, or when the Wi-Fi connection or power-save
state changes. CPU usage of 90 % or more is pushed at every sample, and so is
the first sample below 90 % after one. Smaller movements are carried by the
heartbeat. Failed
deliveries remain pending until a subsequent regular sample is acknowledged;
only the newest snapshot is sent. Home Assistant rejects out-of-order snapshots
and expires the cache after the heartbeat plus two sample intervals. No periodic
Home Assistant polling is required.

Each sample carries the Wi-Fi worker's last reading, taken since the previous
sample, and queues the next one: `wifi_connected`, `wifi_power_save`,
`wifi_signal_dbm`, `wifi_tx_bitrate_mbps`, `wifi_rx_bitrate_mbps` and
`wifi_frequency_mhz`, with the meaning given at
[`GET /api/v1/wifi`](#get-apiv1wifi). A change of
`wifi_connected` or `wifi_power_save` triggers a push at that sample; signal and
bit rates ride along with the next push.

Capability `system_metrics.flash_writes` is true where samples carry the
flash counters. Every model keeps its root and data partition on the eMMC
`mmcblk2`:

- `flash_written_bytes`: bytes the station wrote to it since its boot, from
  the kernel's disk counters.
- `flash_written_since_agent_start_bytes`: the part of it since this agent
  started.
- `overlay_ram_bytes`: memory that the overlay's patched files take on the
  tmpfs.

Capability `system_metrics.boot_time` is true where samples carry
`boot_time`: the station's last boot as Unix seconds, from the kernel.

Each of these is `null` when it cannot be read. They do not trigger a push of
their own and ride along with the next one.

## Self-Test

### `GET /api/v1/self-test`

Authentication: normal API token.

Side effects: none. The endpoint must not write files, modify display files or
firewall rules, restart services, start RTSP media, or open talkback RTP.

Contract version: `api_version: "1.1"`.

Response shape:

```json
{
  "api_version": "1.1",
  "agent_version": "2.4.0",
  "firmware_family": "1.7.x",
  "ok": true,
  "checks": {
    "capabilities": {"ok": true, "reason": "ok"},
    "firewall": {"ok": true, "reason": "media_ports_open"},
    "rtsp": {"ok": true, "reason": "rtsp_ready"},
    "talkback_rtp": {"ok": true, "reason": "talkback_rtp_ready"},
    "homeassistant_user": {"ok": true, "reason": "homeassistant_user_ok"},
    "device_routing": {"ok": true, "reason": "device_routing_ok"},
    "startup": {"ok": true, "reason": "startup_link_ok"}
  }
}
```

Each check must include `ok` and `reason`; `ok` is `null` when the check could
not be made. Additional fields are diagnostic and must not contain tokens, SIP
secrets, webhook URLs, or raw file contents.

Check scope:

- `capabilities`: verifies the running agent can report contract metadata.
- `firewall`: checks the active IPv4 kernel rules for the configured API
  and RTSP TCP ports and the talkback UDP port. The per-port results
  (`api_tcp_ok`, `rtsp_tcp_ok`, `talkback_udp_ok`) are true, false or null.
  INPUT rules are evaluated in order. Unsupported matches or chains with
  an uncertain outcome do not count as a confirmed block or an open port.
  The check also considers filter OUTPUT and the raw and mangle tables;
  it does not send packets, change rules or predict reachability after reboot.
  HA lists confirmed blocks in the media readiness sensor's
  `firewall_blocked_ports` attribute. An inconclusive check stays diagnostic.
  Boot-script state is reported separately for maintenance. The optional
  IPv6 assessment still considers the boot script and kernel filter state.
  Reasons:
  - `media_ports_open`: the IPv4 ports are open, and the IPv6 ports too when
    the IPv6 firewall is enabled in the config.
  - `ipv4_media_ports_missing` (`ok: false`): the IPv4 ports are missing.
    Applying the Firewall switch writes or rewrites the managed block,
    also one that lacks a port's rule.
  - `ipv4_media_ports_blocked_before_block` (`ok: false`): the managed block
    is in the boot script, but a rule of the station's own before its rules
    stops the IPv4 ports. Applying the Firewall switch does not change that;
    the rule has to be removed or narrowed. For IPv6 this reads
    `media_ports_open_ipv6_optional_missing`.
  - `ipv4_media_ports_unknown` (`ok: null`): the IPv4 ports are unknown. Not
    a diagnostic finding of blocked traffic; this alone does not fail the self-test.
  - `media_ports_open_ipv6_optional_missing` /
    `media_ports_open_ipv6_optional_unknown` (`ok: true`): IPv4 is open; the
    optional IPv6 ports are missing or unknown.
- `rtsp`: reads in-process video bridge state. It does not activate media and
  does not open a client connection.
- `talkback_rtp`: verifies configured talkback RTP infrastructure and firewall
  readiness for the UDP port independently of RTSP. It does not send RTP
  packets. Reasons: `talkback_rtp_ready`, `talkback_rtp_firewall_missing` (`ok: false`),
  `talkback_rtp_blocked_before_block` (`ok: false`, with
  `ipv4_media_ports_blocked_before_block`) or `talkback_rtp_firewall_unknown`
  (`ok: null`).
- `homeassistant_user`: reads Flexisip user and route files and reports whether
  a usable media identity is available. An active route that is not one of the
  vendor route links (`supported: false`) fails it before any other reason:
  with `foreign_active_route` for a regular file (another tool replaced the
  link), with `unsupported_active_route` for a route that cannot be read or
  links elsewhere. `device_routing` then fails with `not_checked_` and the same
  reason: ensure refuses such a station, so no media-user setup can repair it.
- `device_routing`: reads local media routing setup and display setup status. It
  does not apply or restore setup changes.
- `startup`: checks whether the agent init script and rc link are present.

## Events API

The agent can push device events to Home Assistant webhooks. Events are runtime
subscriptions and are not a substitute for static config.

### `GET /api/v1/events/recent`

Authentication: normal API token.

Side effects: none.

Returns a bounded list of recent normalized device events.

### `GET /api/v1/events/subscriptions`

Authentication: normal API token.

Side effects: none.

Returns current runtime subscriptions with their `callback_url` as registered.
Token values are not returned; the agent uses non-secret token fingerprints.

### `POST /api/v1/events/subscriptions`

Authentication: normal API token.

Side effects: adds or replaces a runtime subscription.

Request fields:

```json
{
  "callback_url": "https://ha.example.invalid/api/webhook/...",
  "token": "not-returned-by-status-endpoints",
  "events": ["doorbell.pressed", "memos.changed", "system.metrics_changed"]
}
```

Validation:

- `callback_url` is required.
- `events` must contain 1 to 48 names of up to 63 bytes each. The combined
  limit is 2048 bytes including one terminator per name. Longer lists are
  refused with `too_many_events`, never cut.
- Each entry is a full event type and is compared as a whole: `doorbell`
  matches no event, `doorbell.pressed` matches that one. There are no
  prefixes, groups or wildcards.
- Subscribe to `stair_light.retriggered` alongside `stair_light.activated`
  to receive same-address press frames suppressed by the normal one-second
  deduplication window. Both carry the OpenWebNet `data.address` and
  `data.raw`. Without that opt-in the normal stair light events are unchanged.
- Unsupported callback URLs are rejected with `unsupported_callback_url`.
- HTTP and HTTPS are accepted. HTTPS requires `capabilities.https_callbacks`;
  otherwise registration returns `https_unavailable`. TLS verifies the server's
  certificate chain and hostname with the device CA bundle. Redirects are not
  followed, proxies from the environment are ignored, and no HTTP fallback occurs.
- Subscription `last_delivery` includes `http_status` (0 if unavailable) and
  `error` (empty on success). HTTPS failures use fixed identifiers such as
  `https_certificate_invalid`, `https_timeout` or `https_http_status`; they never
  include the callback URL or token. These added fields describe HTTPS delivery;
  HTTP keeps the existing `ok` result.

HTTPS is disabled by default. `https_callbacks_configurable` advertises support
for the opt-in setting without loading libcurl. `https_callbacks_configured`
reports the persisted desired mode; `https_callbacks_enabled` reports the mode at
process startup, and `https_callbacks` reports initialized transport availability.
These capability reads never initialize TLS.

An authenticated `POST /api/v1/maintenance/auth` with
`{"httpsCallbacksEnabled": true}` persists `callbacks.httpsEnabled` only when
changed. TLS initialization occurs before workers start, so a mode change needs
an agent restart. HA derives this setting exclusively from an explicit HTTPS
callback base URL override. To defer a restart while the station is not quiet
(see [Quiet station](#quiet-station)), send
`{"confirm":"restart_agent","only_if_idle":true}` to the existing agent restart
endpoint. It returns `409 station_busy` instead of cutting anything off.
Switching back to HTTP requires the same restart to release the TLS library state.

### `DELETE /api/v1/events/subscriptions/{id}`

Authentication: normal API token.

Side effects: removes one runtime subscription.

The subscription id is the opaque id returned by the subscription list/create
response.

## Display Bridge API

The display bridge lets device QML pages call Home Assistant through the local
agent. It is optional and normally loopback-only on the device.

### `GET /api/v1/display-bridge`

Authentication: normal API token.

Side effects: none.

Returns enabled state, callback configured state, shared-secret configured state,
and non-secret fingerprints.

### `POST /api/v1/display-bridge`

Authentication: normal API token.

Side effects: updates in-memory display bridge callback settings.

Request fields:

```json
{
  "enabled": true,
  "webhook_url": "https://ha.example.invalid/api/webhook/...",
  "shared_secret": "not-returned-by-status-endpoints"
}
```

When `enabled=true`, both `webhook_url` and `shared_secret` are required.
Unsupported callback URLs are rejected. HTTPS uses the same transport and
certificate checks as event subscriptions and requires `https_callbacks`.

### `POST /api/v1/display-bridge/events`

Authentication: normal API token.

Side effects: advances the display event revision and wakes the local
long-poll listeners that asked for the topic (see
[`GET /ui/events/next`](#loopback-ui-api)).

Request fields:

```json
{"topic": "display_bridge.state"}
```

For `display_bridge.state` and `notifications`, an optional boolean `unread`
also synchronizes HA's memo LED claim, even without a display listener. The
agent advertises `memo_led` only when it finds the LED and a usable, trusted
volatile claim store at startup. On a C100X it never advertises or drives
`memo_led`: no memo LED is proven on that hardware. An empty private directory on tmpfs records
ownership across agent crashes, not device reboots. Releasing the claim
respects the firmware LED trigger and any unread native memos. An accepted
event is not a hardware delivery receipt.

Response: `202 Accepted` with

```json
{"ok":true,"revision":41,"topic":"alarm","listening":false}
```

`listening` is true when at least one sleeping display listener was woken for
the topic. With `false` no page that shows this topic is waiting right now: a
page that is between two long polls learns the event from its next one, and it
then asks Home Assistant for the new state. Home Assistant uses this to stop
reporting `alarm` until the station sends its next display request.

`400 invalid_unread` when the body
carries `unread` and the topic is another one, the value is not a boolean, or
the body is not a valid JSON object; nothing is woken then. A body without
`unread` is not checked for it.

### `GET`, `POST /api/v1/display/brightness`

On a supported C300X panel, GET returns `maximum` and `brightness` in
native steps. The level is `null` in standby. POST a positive integer
up to the reported maximum, for example `{"brightness":32}`. The panel
must already be lit. The change is temporary and verified by readback.

### `POST /api/v1/display/alert`

Authentication: normal API token. Requires capability `display_alerts` and the
matching Display patch. The HA standard Notify service prepares this payload;
it is not an arbitrary command or media endpoint.

Only these fields are accepted, all required:

| Field | Constraint |
| --- | --- |
| `id`, `revision` | 32 lowercase hexadecimal characters each; delivery ID and HA notice revision. |
| `notification_id` | 1 to 64 lowercase letters, digits, `_` or `-`. |
| `severity` | `info`, `warning` or `error`. |
| `title`, `message` | Text, at most 80 and 500 Unicode characters respectively; the HA service rejects empty text. |
| `wake_duration`, `sound_duration` | Integer seconds from 0 to 300; 0 disables that effect. |
| `expires_in` | Integer seconds from 1 to 604800 for the notice lifetime. |

The body is limited to 7680 bytes. Query parameters, extra fields, arbitrary
URLs, audio files and commands are rejected. HA supplies defaults: severity
`info`, wake 30 seconds, sound 30 seconds for every severity, expiry
3600 seconds. These defaults belong to the HA service, not the native schema.

Success is `200 {"ok":true,"accepted":true}` after writing to the already
waiting GUI connection. This is **transport acceptance only**, not a GUI
acknowledgement or proof of rendering, physical wake or audible output. The
GUI can discard blocked, stale or lower-priority alerts. HA performs one POST
without automatic retries; a lost response does not establish non-delivery.

A live GUI listener that reports a protected context instead returns
`200 {"ok":true,"accepted":false,"suppressed":true,"reason":"display_protected"}`.
No command is delivered and the sleeping listener stays connected. HA keeps
the notice without raising an action error. This outcome is also retained in
the receipt table, so repeating it after leaving the protected screen cannot
replay the effects.

No waiting GUI returns `503 display_alerts_gui_unavailable`; nothing is queued
for a later connection or wake. A failed delivery returns
`503 display_alerts_delivery_failed`. The in-memory deduplication table retains
64 delivery receipts for five minutes. Repeating the same ID and normalized
payload returns the recorded result without replay; a different payload with
that ID returns `409 display_alert_id_conflict`. A full receipt table returns
`503 display_alerts_dedup_full`. Other errors include
`400 invalid_display_alert`, `413 display_alert_too_large` and
`503 display_alerts_unavailable`. There are no runtime notification-file writes
or idle expiry timers.

Wake and bounded stock short-beep effects are restricted to ready, safe Home/HA
screens. Calls, ringing, Alarmo and other protected pages block them. User
interaction or a protected context stops effects, with no deferred replay.
These alerts are supplementary information, not fire-alarm or life-safety
functionality. Local strict simulations do not establish physical behavior on
every device or firmware version.

## Device Actions

### `POST /api/v1/stair-light/actions/activate`

Authentication: normal API token.

Side effects: sends `*8*21*<address>##` and, 100 ms later on the same bus
session, `*8*22*<address>##`, as the station's display does (its stair-light
release timer is 100 ms on 1.7.19, 2.0.2, 3.0.6 and the C100X 1.5.8). An agent
stop during the 100 ms finishes the exchange; nothing is stored, so a restart
or reboot leaves no state behind.

Request fields: `address`, optional. Without it the light is at
`device.stairLightDefaultAddress` when that is set, else at the station's own
address from `conf.xml` (`vdes/communication` `dev` + `address`, outside
`p_default`): `11` on a station with dev 1 and address 1, where its display
sends `*8*21*11##`. That file has this block on 1.7.19, 2.0.2, 3.0.6 and the
C100X 1.5.8. The installers before 3.1 always wrote the address `10`: at its
first start the agent clears a `10` from a file written before 3.1 (one with
`activations.discoveryRoots`) and saves the file once.

```json
{"address": "11"}
```

Response: `{"ok": true, "address": "11"}`. `400 invalid_stair_light_address`
for an address that is not digits and `#` (or not a string);
`503 stair_light_address_unknown` without an address, a configured default and
a readable own address in `conf.xml`; a bus error answers `502` with the
OpenWebNet error.

### `POST /api/v1/locks/{id}/actions/unlock`

Authentication: normal API token.

Side effects: sends `*8*19*<lock_where>##`, waits `locks.releaseDelayMs` and
sends `*8*20*<lock_where>##`.

The station has one lock, `default`: the door of its default outdoor unit
(the unit `GET /api/v1/outdoor-units` names in `default_unit`), at that unit's
`lock_where`, for example `21` on a station whose only unit is at 21. Its
name is `locks.items.default.name`.

```json
{"ok": true, "lock_id": "default", "name": "Main door", "unit": "21", "lock_where": "21"}
```

`400 invalid_lock_id` for an id of 32 bytes or more,
`404 unknown_lock` for any other id but `default`, `404 unknown_unit` without
a default unit; a bus error answers `502` with the OpenWebNet error.

### `GET /api/v1/activations`

Authentication: normal API token.

Side effects: none.

Returns the configured activation items and the ones the station itself
knows. The station's files are read again on every request.

```json
{
  "ok": true,
  "enabled": true,
  "supported": true,
  "auto_discover": true,
  "station": "ok",
  "count": 3,
  "items": [
    {"id": "gate", "name": "Gate", "type": "actuator", "addressMode": "manual",
     "address": "25", "source": "config", "executable": true, "unit": null},
    {"id": "station_lock_21", "name": "Garden lock", "type": "lock", "addressMode": "manual",
     "address": "21", "source": "station", "executable": true, "unit": "21"},
    {"id": "station_stair_light", "name": "Stairs", "type": "stair_light", "addressMode": "manual",
     "address": "11", "source": "station", "executable": true, "unit": null}
  ]
}
```

- `enabled`: `activations.enabled`. Off: no items, `count` 0, and running one
  answers `404 activations_disabled`.
- `auto_discover`: `activations.autoDiscover`, whether the station's items are
  listed. `station` is the state of the station's `archive.xml`: `ok`, `empty`
  (no outdoor unit, lock, actuator or stair light in it), `missing` or
  `unreadable`; `null` while station items are off.
- `supported`: at least one item. `count`: the number of items.
- Items: the configured ones first (`source: "config"`, in their configured
  order), then the station's (`source: "station"`). Every item has `id`,
  `name`, `type` (`lock`, `actuator`, `stair_light`, `generic`, `scenario`,
  or an unknown type of a configured item), `addressMode` (`manual` with the
  OpenWebNet `where` in `address`; `auto` items without an address or command
  are not executable), `address`, `executable` and `unit`: the id of the
  outdoor unit (`GET /api/v1/outdoor-units`) whose door lock a `lock` item is,
  `null` for any other item or a lock no unit has. The request reads the
  outdoor units again too, so `unit` is right from the first request after
  the agent starts.

The station's items, from `archive.xml` and `conf.xml`, as its display reads
them (an `<ist>` attribute it lacks is its `<obj>`'s; the address is `dev` +
`where`, `dev` 2 when empty):

| Archive object | Item | `id` |
| --- | --- | --- |
| `<obj cid="10050">`, `<ist cid="10060">` with `dev` not 5 | `lock` of that outdoor unit; `dev` 5 is a cloud lock, not on the bus, and is left out | `station_lock_<address>` |
| `<obj cid="3008">`, each `<ist>` | `actuator` | `station_actuator_<address>` |
| `<obj cid="2009">` | `stair_light`, at `device.stairLightDefaultAddress` when set, else at the station's own address (`conf.xml` `vdes/communication` `dev` + `address`, `11` for 1 and 1); without either it is left out | `station_stair_light` |

In an id, `#` of the address becomes `_`; an item whose id would be longer than
32 characters is left out. Other objects (10051 cameras, 10052 and 10053
intercoms, 10061, unknown ones) give no item. A configured item with the same
id, or of the same type at the same address, hides the station's. The station's
items are run like configured ones, by their id. Names are the archive's
`descr`, else the object's, else empty: Home Assistant names such an item by
its type and address, in its own language.

### `POST /api/v1/activations/{id}/actions/run`

Authentication: normal API token.

Side effects: runs one configured activation.

The id is percent-decoded and bounded by `C300X_MAX_ACTIVATION_ID_LEN`.

Activation types and their frames (an item's own `pressCommand` and
`releaseCommand` take precedence):

| `type` | Press | Release |
| --- | --- | --- |
| `lock` | `*8*19*<address>##` | `*8*20*<address>##` after `holdMs`, else `locks.releaseDelayMs` |
| `actuator` | `*8*19*<address>##` | `*8*20*<address>##` after `holdMs`, else `locks.releaseDelayMs` |
| `stair_light` | `*8*21*<address>##` | `*8*22*<address>##` after `holdMs`, else 100 ms |
| `generic`, `scenario` | `pressCommand` | `releaseCommand`, if any |

`actuator` is the station's generic actuator (AutomationVDE, shown as
"Generic" on the display, archive object 3008): the display presses and
releases it with the lock frames at its address `2N`. The type `light` no
longer exists: at its first start the agent leaves the `light` items of its
configuration file out and saves the file once without them. The station's
actuators and stair light are its own items (see above). Requests that set
activation items with `type: "light"` are refused (`invalid_activation_items`,
detail `activations item type is invalid`).

## Device Feature State

### `GET /api/v1/smartphone-forwarding`

Authentication: normal API token.

Side effects: reads smartphone-forwarding state and switches the agent's Ring
Call receiver on for `homeassistant`, off otherwise.

Response: `{"ok": true, "mode": "enabled" | "homeassistant" | "blocked" |
"unprovisioned", "raw": "<device reply>"}`. When the device's reply names no
mode: `{"ok": true, "mode": null, "status": "unknown", "raw": "..."}`.

### `POST /api/v1/smartphone-forwarding`

Authentication: normal API token.

Side effects: changes smartphone-forwarding mode.

Request fields:

```json
{"mode": "enabled"}
```

Accepted modes are `enabled`, `homeassistant` and `blocked`;
`{"enabled": true|false}` maps to `enabled`/`blocked`. Any other value,
including `unprovisioned`, returns `400 invalid_smartphone_forwarding_mode`.

The agent writes the requested mode and performs a fresh `*#8**37##` readback.
Only a valid write response (ACK or forwarding status) followed by the requested
readback mode returns success. `raw` contains the write response; `mode_raw`
contains the readback. The confirmed mode updates the agent's cached forwarding
state and Ring Call receiver eligibility, including when it differs from the
request.

If the readback differs, the endpoint returns `409 Conflict` with
`error: "smartphone_forwarding_not_applied"`, `requested_mode`, and the actual
`mode`. A rejected or invalid write response, an invalid readback, or a transport
failure returns `502 Bad Gateway`. An ACK alone never confirms a mode change.

### `GET /api/v1/ringer`

Authentication: normal API token.

Side effects: reads ringer mute state with `*#8**33##` and ringer volume with
`*#8**41##`.

While a GUI mute/unmute command is pending, returns `409 ringer_gui_busy`
without querying the hardware. Home Assistant uses the cached `/api/v1/state`
response during this transition. This prevents an old readback from restoring
the GUI's previous mute setting.

The response includes `muted` when the mute read can be decoded and `volume`
when the volume read can be decoded. `volume` is the C300X UI ringtone volume
on the `0..10` scale. The firmware treats `0` as muted. OpenWebNet `41` stores
the same UI value in tens, so the agent maps raw code `20` to API/UI volume
`2`, raw code `10` to API/UI volume `1`, and raw code `0` to API/UI volume
`0`.

### `GET /api/v1/wifi`

Authentication: normal API token.

Side effects: queues a fresh reading. The answer is the last finished one.

All Wi-Fi work runs on one worker thread, one job at a time: the client
interface (station mode), its access point's station entry and the power save
state are read through the kernel's nl80211 netlink family (a few netlink
messages, no program start). The kernel runs the driver inside those calls,
and a driver waiting on a hung chip can hold them for its own timeout; the
agent's other work never waits for them. Before the first finished reading
every fact is `null`.

```json
{"ok":true,"power_save_setting":true,"connected":true,"power_save":true,
 "signal_dbm":-61,"tx_bitrate_mbps":86.6,"rx_bitrate_mbps":65.0,"frequency_mhz":2437}
```

- `power_save_setting`: the saved setting, `true` = stock (the kernel's power
  save is left alone), `false` = the agent keeps power save off.
- `connected`: an access point is associated.
- `power_save`: the kernel's current state for the interface.
- `signal_dbm`: the averaged signal where the driver gives one, else the last
  one; `tx_bitrate_mbps` and `rx_bitrate_mbps`: the last link rates;
  `frequency_mhz`: the frequency of the primary (control) channel, not the
  centre of a wider channel.

A value the kernel does not give, or every value when the interface cannot be
read, is `null`. Network names, addresses and interface names are never read
into the agent.

### `POST /api/v1/wifi`

Authentication: normal API token.

Body: `{"power_save": false}` or `{"power_save": true}`.

Saves `wifi.powerSave` in the agent config and queues the write on the Wi-Fi
worker. With `false` the agent turns power save off now, at every start, and
again whenever its check (at the system metrics sample interval, also when
metrics are disabled) finds it on, for example after the driver was loaded
again. With
`true` it turns power save on once and then leaves the kernel alone; an agent
start with this setting writes nothing. Nothing is written to the station's
own network configuration. The answer is the same object as `GET`, with the
new setting and the reading from before the write; the result shows in the
next reading and metrics sample. A write the kernel did not take is retried by
the check while the setting is `false`.

Errors: `400 invalid_power_save` (missing or not a boolean),
`409 device_model_incompatible` (`device.model_check` is `mismatch`),
`500 config_save_failed`, `405 method_not_allowed`,
`503 wifi_worker_unavailable` (the Wi-Fi worker thread could not be started;
the setting is saved and the write runs once a later request starts the
worker, with `false` at the next check).

### `GET /api/v1/station/busy-tone`

Authentication: normal API token.

The station plays its busy tones from `/home/bticino/ringtones`: `busy.wav`
(three beeps, for example when a view finds the line busy) and `diss.wav`
(nine short beeps); `/home/bticino/cfg/extra/5` holds copies of
both. On request the agent lays its own soft tone over all four: two falling
notes, 1.1 s long, at half of full scale, made in each file's sample format
(16-bit PCM, mono or stereo, 8 to 48 kHz). The tones lie in the RAM overlay:
the station's files stay as delivered, and the data partition keeps no tone,
only a record from which the start makes it again out of the original. The
station opens a tone file each time it plays it, so a change counts from the
next tone. Capability `busy_tone.supported` is true when at least one of the
files has such a format.

```json
{"ok":true,"supported":true,"soft":false}
```

- `supported`: at least one of the files has a format the agent makes.
- `soft`: the soft tone lies over at least one of the files.

### `POST /api/v1/station/busy-tone`

Authentication: normal API token.

Body: `{"soft": true}` or `{"soft": false}`.

`true` lays the soft tone over every file in a format the agent makes; a file
in another format stays as it is. `false` gives every file back. The answer is
the same object as `GET`.

Errors: `400 invalid_soft` (missing or not a boolean), `404 busy_tone_missing`
(none of the files exists), `409 busy_tone_unsupported` (none has a format the
agent makes), `409 device_identity_mismatch`, `409 overlay_held` (the station
runs without the agent's changes), `409 overlay_takeover_pending` (the
takeover of an earlier agent's changes waits for its restart), `500` with the
overlay's error, `405 method_not_allowed`.

### Announcements

The agent plays a sound file over the device speaker, for example speech that
Home Assistant made. Capability `announcements.supported` is true where the
device has the sound tools this needs (`aplay`, `amixer`, the audio chip tool
and its configuration for playing) and the agent has joined the multicast
group of the door entry events, without which a sound could not give way to a
door call.

`GET /api/v1/announcements` returns

```json
{"ok": true, "supported": true, "playing": false, "started": false,
 "busy": false, "result": "played", "duration_ms": 0, "max_bytes": 2097152}
```

`result` tells how the last sound ended: `played`, `stopped`, `preempted` (a
door call took the speaker), `device_busy` (the device was using its speaker;
nothing was switched), `sound_path_failed`, `play_failed` or `failed`. It is
empty before the first sound and while one plays, and set as soon as the
sound has ended. `started` turns true while a sound plays once the device let
the agent have its speaker and the speaker is switched on; a device that uses
it ends the sound as `device_busy` before that. `busy` stays true after the sound until the speaker is
switched off again; no new piece or sound is taken while it is true.

`POST /api/v1/announcements/audio` with `{"offset": 0, "data": "base64"}`
writes one piece of the file. Pieces come in order; offset 0 starts a new
file. The file is a WAV with 8000 Hz, 16 bit PCM, one or two channels, the
only format the device's sound card takes, and at most `max_bytes` long
(about two minutes). It lives in `/tmp`, must be a file of the agent with a
single name, and is removed when the sound ends and when the agent starts or
ends. A play that is refused keeps it.

`POST /api/v1/announcements/actions/play` with `{"volume": 1..100}` checks the
file and starts playing; the reply carries `duration_ms`. The volume follows
the device's own table for playing and ringing. The agent switches the device
to its state for local playing, loads the audio chip's configuration for it
(to RAM only), unmutes the speaker and plays: on firmware 1.7.x and 2.0.x on
the sound card itself (`plughw:0,0`), as the station's own software does; on
firmware 3.0.x through `default`, the shared device of `/etc/asound.conf` that
the station's own software plays its ring and key tones on, so that an
announcement never locks the station's own sounds out. Afterwards it mutes the speaker,
switches the amplifier off and sets the gain back. While the device's software
has set a state of its own or plays itself, the speaker is its: switching off
waits until the device is idle again, at most ten minutes.

Whether the device plays itself: on firmware 1.7.x and 2.0.x its sound driver
writes `closed` into `/proc/asound/card0/pcm0p/sub0/status`. The kernel of
firmware 3.0.x has no such file; there the device plays when a process has
`/dev/snd/pcmC0D0p` open, as the station's busybox `fuser` finds. A missing
`fuser` or device node, or any answer other than "nobody", counts as playing.

`POST /api/v1/announcements/actions/stop` ends the sound at once.

A door call has priority: a call being set up or answered (`*8*1#…`,
`*8*2#…`) ends the sound at once and frees the sound device. Locks, lights,
video commands and the end of a call do not. The speaker is then left to the
device for three seconds before it is switched off as above. A ring
(`*8*1#1#…`) leaves the speaker to the device for a minute, also in the pauses
in which the device is idle; every further frame of its call (`*8*…` other
than locks and lights, for example the answering machine, answering and the
end) starts the minute again, also for a switching off that already waits. No
frame ends it early, and an agent that is restarted within it keeps it. During it, and while the switching off
after a door frame waits, no new piece or sound is taken: the answer is
`409 announcement_device_busy`. After a stop the speaker is switched off one
second later. A switching off still due when the agent ends runs on after it.
An agent that starts and has the API port ends the player or switching off of
one that was killed or restarted (or finds its sound file left without a
player), takes over the gain to set back, and then acts as after a door
frame: a minute without new sounds, then switching off. A touch tone or
another sound of the device during an announcement can cut it short.

Errors: `409 announcement_busy` while `busy` is true or the
[microphone](#microphone) has the sound path, `409
announcement_device_busy` after a door frame as above, `409
announcement_unsupported`, `400 announcement_invalid_audio`, `400
announcement_invalid_volume`, `500 announcement_write_failed`, `500
announcement_start_failed`.

### Microphone

The agent sends the sound of the station's microphone to one client, for
example for a voice command spoken at the station. Capability
`mic_capture.supported` is true on a C300X that
has the sound tools this needs (`arecord`, `amixer`, the audio chip tool and
its configuration for recording), where the agent has joined the multicast
group of the door entry events, without which a capture could not give way to
a door call. `mic_capture.cue` is true where the station also has its player
(`aplay`), its key tone and the audio chip's configuration for it; it is
never true without `supported`. The C100X has no capture.

`GET /api/v1/mic` returns

```json
{"ok": true, "supported": true, "capturing": false, "busy": false,
 "result": "completed", "rate": 8000, "channels": 2, "max_seconds": 20}
```

`capturing` is true from an accepted start until the capture has ended.
`busy` stays true after it until the audio chip is set back; no new capture
and no announcement is taken while it is true. `result` tells how the last
capture ended and is empty before the first one and while one runs:

| `result` | Meaning |
| --- | --- |
| `completed` | The recorder ended after `max_seconds`. |
| `closed` | The client closed the connection. |
| `stopped` | `POST /api/v1/mic/actions/stop`, or the agent ended. |
| `yielded` | The device took its sound path: a door call, media the agent started, or a sound state of the device's own. Nothing was set back. |
| `device_busy` | The device was using its sound path; nothing was switched. |
| `sound_path_failed` | The audio chip's configuration could not be read or loaded. |
| `capture_failed` | The recorder failed. |
| `timeout` | The capture did not end by itself within `max_seconds` + 5 s. |
| `failed` | Any other end. |

`POST /api/v1/mic/actions/start` takes no body, or a JSON object with the
optional field `cue`. With `{"cue": true}` the station plays a short tone
right before its microphone is switched on and a second one after the capture
has ended, see [the tones](#the-tones-of-a-capture). Without the field, or with
`false`, nothing is played. It answers at once with one of these refusals,
and nothing is switched:

| Status | `error` | Meaning |
| --- | --- | --- |
| 400 | `mic_invalid_request` | `cue` is not `true` or `false`. (A body that is not a JSON object is `400 invalid_json`, as for every route.) |
| 409 | `mic_unsupported` | No capture on this station. |
| 409 | `mic_cue_unsupported` | `cue` was asked for and `mic_capture.cue` is false. |
| 409 | `mic_busy` | A capture runs, or the audio chip is still being set back. |
| 409 | `mic_announcement_busy` | An announcement plays or its speaker is not switched off yet. |
| 409 | `mic_ring_busy` | A ring was less than a minute ago (the hold of the announcements). |
| 409 | `mic_media_busy` | A view, a call or a talk of the agent runs on the station. |
| 500 | `mic_start_failed` | The capture could not be started. |

Otherwise the capture is accepted and its answer comes from the capture
itself, on the same connection, once the device has let the microphone go or
not. That takes up to about three seconds, and with `cue` longer by the
tone:

| Status | Body | Meaning |
| --- | --- | --- |
| 200 | the sound | `Content-Type: audio/L16;rate=8000;channels=2`, `Connection: close`, no `Content-Length`. Signed 16 bit little endian samples, two channels interleaved, the microphone on the first one. The stream ends with the capture; `result` tells why. |
| 409 | `{"ok":false,"error":"mic_device_busy"}` | The station's sound state was not off, or its sound device not closed, for more than a second; nothing was switched. Or, with `cue`, the station took its sound path during the tone; nothing is set back. |
| 500 | `{"ok":false,"error":"mic_sound_path_failed"}` | See `result`. What had been switched is set back. |

A capture that gives way before its answer was written ends the connection
without one. The client ends a capture by closing the connection or with
`POST /api/v1/mic/actions/stop`, which answers like `GET /api/v1/mic`.

The agent waits up to about 1.5 s for an idle station: sound state off and the
sound device closed for playing and recording (as for
[announcements](#announcements): on firmware 3.0.x nobody has
`/dev/snd/pcmC0D0p` or `/dev/snd/pcmC0D0c` open). It then notes what it will set
back in a file under `/run/c300x-mic`: the station's configuration of the
audio chip closest to the one the chip has (at most 16 of its registers
differ, else nothing is switched) and seven controls of the sound device
(mutes, echo adaptation, gains and amplifier volume). It
switches the station to its sound state for recording a memo, loads the audio
chip's configuration for it (to RAM only), unmutes the microphone's way out of
the chip and records for at most `max_seconds`.

After a capture that ended by itself, by its client, by a stop or by a failure
the agent loads the noted configuration and sets the controls back, once the
station is idle; a station that is not idle within about two seconds has set
its sound path itself and is left alone. An agent that starts ends a capture
an agent before it left running and sets back what that one had noted.

The station has priority. A call being set up or answered (`*8*1#…`,
`*8*2#…`) ends the capture at once and frees the sound device, as does media
the agent itself starts on the station. While the recorder runs the agent
also looks at the station's sound state several times a second: any state
other than the one for recording means the station's software took the sound
path, and the recorder ends. After giving way nothing is set back and the
noted state is dropped; `busy` stays true for three more seconds, after which
only a recording state that the capture itself left on an idle station is
switched off.

On firmware 1.7.x and 2.0.x the recorder opens the sound card itself
(`plughw:0,0`), which only one program can record from, and the sound driver
switches the sound state off when the card is closed. On firmware 3.0.x the
station's own software records through the shared capture of
`/etc/asound.conf`, and so does the agent (`default`, never the card itself);
the stream is the same 8000 Hz stereo. Its sound driver leaves the sound
state as it is, so the agent switches the recording state off itself before
it sets the audio chip back. The 3.0.x path is built from the station's own
route for recording a voice memo (its files, programs and kernel) and is not
yet confirmed on a 3.0.6 station. Announcements and the microphone share the sound path: while
`busy` is true `POST /api/v1/announcements/actions/play` answers
`409 announcement_busy`.

#### The tones of a capture

With `{"cue": true}` the station tells the person in front of it when it
listens. The tone is the station's own key tone, played the way its software
plays it on a touch (the same on firmware 1.7.x, 2.0.x and 3.0.x): the sound
state for a key tone, the audio chip's configuration for it
(`BEEP.cr`, to RAM only), speaker gain 64 and amplifier 14 (the station's
own values for a key tone: 80 % in its table for ringing), the speaker
unmuted, and `/home/bticino/ringtones/beep.wav` (0.17 s) through `aplay` on
the sound device the capture records from. The volume is fixed and does not
follow the station's ringer volume or its key tone setting. A tone the
station cannot play (the player fails) does not stop the capture.

The first tone comes after the idle check and after the state to set back
is noted, and before the microphone is switched: when it is switched the
player has ended, the amplifier is off and the speaker muted, so the tone is
not in the sound. The 200 answer still means "the microphone is on, its sound
follows"; it comes later by the tone: the loading of one more configuration,
four controls, the 0.17 s of the tone and two more controls, about half a
second to a second in all (estimated, not measured on a station).

The second tone comes after a capture that ended with `completed`, `closed`,
`stopped` or `timeout`, before the audio chip and the controls are set back;
`busy` is true until then. The setting back comes last and ends in exactly
the noted state, as without the tones. There is no second tone after
`yielded`, after a failure, or when a restarted agent sets back what an
agent before it left: after `yielded` the station has the sound path and
nothing is played or set back.

A door call or a sound state of the station's own during a tone ends it like
a capture. The file `cue` beside the noted state marks the key tone state as
the agent's own while a tone is on: firmware 3.0.x keeps that state when the
player ends, and the agent switches it off only with this mark. If a tone was
cut off and the station is idle three seconds later, the agent switches the
amplifier off and mutes the speaker (as the station does after its key tone)
and nothing else; a station that is not idle is left alone. A touch on the
display during a tone can cut the tone or the capture short, as it can a
capture without tones.

The tones follow the station's files and programs and have not run on a
station yet.

### Live camera view

The station display shows the live video of a camera that Home Assistant
names. Capability `display.live_camera` is true on a C300X that declares
firmware 1.7.19 or 2.0.2 with a confirmed model, where the agent has joined
the multicast group of the door entry events (without which a view could not
give way to a door call) and finds the pieces it needs: `gst-launch-1.0`, both
framebuffers and the station's `global_alpha` tool. It is false on firmware
3.0.x, on the C100X and on a station whose firmware the agent cannot read;
nothing is touched there.

Home Assistant names the cameras; the display page starts, keeps and ends a
view over the [loopback UI routes](#loopback-ui-api). From a view's start the
page keeps the screen on with the GUI's own screen state `ForcedNormal`, as
the station's memo playback does, for at most three minutes. After that, or
when the view ends earlier, the page gives that state up and the screen goes
off after the station's usual time without a touch, counted from then; the
screen going off ends the view (`stopped`). The agent does not touch the
backlight.

The reserved `ha_dashboard` view does not keep the screen on. Only while
this view is playing does the loopback touch relay accept gestures.

`POST /api/v1/display/dashboard-touch/check` requires the configured API bearer
even in no-auth mode. The JSON body contains the renderer `url` and a 64-character
hex `proof`. The agent verifies the proof before sending a non-gesture
`pair_check` to the renderer. The URL must be HTTPS with a numeric IPv4 host
and path `/touch`. Never send the maintenance credential in this request.
Success returns `200 {"ok":true}`; missing or invalid bearer returns `401`,
invalid proof or target `403`, busy relay `409`, and relay failure `502`.

The agent reads the stream itself (RTSP over one TCP connection, H.264 only)
and feeds the station's own decoder, which draws on the video plane
`/dev/fb0`.

`GET /api/v1/display/live-cameras` returns

```json
{"ok": true, "supported": true, "state": "idle", "camera": null, "plane": null,
 "result": "", "player": {"queued": 0, "queued_max": 0, "lag_ms": 0, "lag_max_ms": 0,
 "dropped": 0, "skips": 0, "key_frames": 0}, "max_cameras": 8,
 "cameras": ["camera.front_door"]}
```

`state` is `idle`, `starting` (the camera is being reached, no picture yet) or
`playing` (a picture is on the video plane and visible). `camera` and `plane`
name the view while there is one. `result` tells how the last view ended and
is empty during a view and before the first end: `stopped`, `replaced` (the
page started another camera, whose start did not come about), `preempted` (a door call or a
video of the station itself took the display), `abandoned` (the display page
stopped saying that it shows the view), `no_picture` (no key frame within ten
seconds), `player_failed`, `plane_failed`, or what the camera's connection
ended with: `unreachable`, `timeout`, `auth_failed`, `not_found`, `refused`,
`no_h264_video`, `invalid_response`, `send_failed`, `closed`, `stalled` (no
packet for six seconds), `out_of_memory`. `cameras` lists the names only; an
address is never sent back, on no route, because it may hold a password.

`player` tells how far the decoder is behind the camera, in numbers only:
`queued` is the bytes in the decoder's pipe that it has not read yet and
`lag_ms` how long the oldest of them has waited there, both now and 0 without
a view; `queued_max` and `lag_max_ms` are the most since the view's start,
`dropped` the units left out because the pipe was full, `skips` the times
the agent took unread pictures back out for a newer key frame, `key_frames`
the key frames passed on. The maxima and counters keep their values after
the view's end until the next start.

`POST /api/v1/display/live-cameras` with
`{"id": "camera.front_door", "url": "rtsp://192.0.2.10:8554/front_door"}`
names a camera or gives a known one a new address; an empty `url` forgets it.
The reply is the status above. `id` is 1 to 63 characters of `A-Z a-z 0-9 _ .
-`. `url` is `rtsp://[name:password@]a.b.c.d[:port]/path` or the same address
with the `rtsps://` scheme, at most 255
characters, with an IPv4 address (the agent looks no names up, which could
hold its loop), port 554 for RTSP or 322 for RTSPS unless given, and no blank,
quote, backslash or control character. RTSPS requires TLS 1.2 and a
certificate trusted by the station with the matching IPv4 address. It
encrypts both RTSP and interleaved RTP, with no plaintext fallback. A name
and password are sent as a Basic header and never
in a request line; Digest is not spoken. At most `max_cameras` are kept, in
memory only: after an agent start `cameras` is empty and Home Assistant names
them again. A new address for the camera that is shown ends its view as
`stopped`.

For the paired dashboard renderer, the status reports `paired_media: true`.
Register `id: "ha_dashboard"` with the RTSPS URL and a `media_still` HTTPS
URL on the same numeric host, with an explicit mapped port and path `/still`.
This requires API bearer authentication. Both connections use the station's
media-only TLS 1.2 PSK. No key is sent in this request, and there is no
plaintext retry. Camera tiles without this field retain certificate verification.

`POST /api/v1/display/live-cameras/actions/stop` ends the view at once and
returns the status.

The stream must be H.264 that the station's hardware decoder takes; the
display has 800x480 pixels and the picture is stretched to it. A stream
description without H.264 video ends the view as `no_h264_video`. Pictures
are passed on from the first key frame. The display stays close to the
camera: when a key frame arrives while the decoder has not read pictures that
are older than 300 ms (it started late, or it decodes slower than the camera
sends), the agent takes them back out of the pipe and passes the key frame on
with the stream's parameter sets, so the decoder jumps to the present. A
camera with key frames far apart can lag up to that distance plus 300 ms
before the jump; the agent never holds pictures back. A full pipe (1 MiB)
loses pictures up to the next key frame. After the packet that ends a picture
(RTP marker) the agent writes an access unit delimiter, so the decoder's
parser passes the picture on at once instead of with the next one.

How the video becomes visible: the video plane lies behind the GUI's plane
`/dev/fb1`, which is opaque. With `plane` `alpha` (the default of a start) the
agent makes the GUI's plane transparent (`MXCFB_SET_GBL_ALPHA`, alpha 0) once
a picture is on the video plane, at the latest two seconds after the first
key frame went to the decoder, and opaque again (255) at the view's end,
whatever ended it, before anything else. During that time nothing of the GUI
is visible; touches still reach the page that is shown. With `plane` `page`
the agent leaves the GUI's plane alone and the page makes the video visible
itself through the station's colour key (`global.clearScreenForVde`).

The GUI never stays invisible:

- A door call being set up or answered (`*8*1#…`, `*8*2#…`) ends the view at
  once as `preempted`; so does a video of the station itself, which the agent
  sees in `/var/tmp/lcdsink`. While that file reads `1` a start is refused
  with `409 livecam_device_busy`.
- The page says at least every ten seconds that it still shows the view;
  otherwise the view ends as `abandoned`.
- A view ends when its camera, the decoder or the guard ends.
- A guard process runs from a view's start. It waits for the end of a pipe
  only the agent writes to and then calls the station's own
  `global_alpha 1 1 255`: that covers an agent that crashed or was killed.
  The plane is made transparent only while the guard runs.
- `/var/tmp/c300x-livecam-gui-hidden` exists exactly while the agent has the
  plane transparent. An agent that starts and finds it makes the plane opaque
  and removes it.
- The station's boot script sets alpha 255.

After a view the video plane is black, as the station leaves it after its own
videos, unless the station has started one by then.

Errors: `409 livecam_unsupported`, `400 livecam_invalid_id`, `400
livecam_invalid_url`, `409 livecam_full`.

### `POST /api/v1/ringer`

Authentication: normal API token.

Side effects: changes ringer mute state or ringer volume.

Request fields:

```json
{"muted": true}
```

```json
{"volume": 5}
```

Use GET with `?call_volumes=1` for the monitor's speaker levels.
`outdoor_call_volume` (door calls) and `indoor_call_volume` (intercom)
are independent integers from 0 to 10. Only confirmed levels are included.
POST one field at a time, for example `{"indoor_call_volume":5}`.
A mismatched readback returns 502 `call_volume_not_applied`. A reply that
does not fit its buffer returns 500 `ringer_response_too_long`.

`muted` first asks the core QML hook to enable/disable `AudioState.RingtoneMute`,
just like the device button. The API response waits for the matching GUI
acknowledgment and device readback. Only the GUI sends the mute/unmute device
command; the agent never overrides its audio-state priorities with a raw write.
The GUI acknowledgment alone does not trigger a readback: the stock GUI queues
its hardware write, and an early read can feed the old mute state back into it.
A matching device status event triggers verification; multicast write-command
echoes do not. Matching status received before the GUI acknowledgment is retained
unless superseded by an opposite status. There is at most one event-triggered
readback and one final verification at the existing five-second deadline.
The final verification also handles missing events and already-applied commands.
If the value still differs, the endpoint returns `409 ringer_not_applied`;
an undecodable readback returns `502 ringer_readback_failed`. A GUI acknowledgment
or event alone is not a confirmed device value. There are no retry writes,
periodic reads or extra idle wakeups. Clients must allow enough HTTP time for
the command deadline, device readback and response delivery.
The core QML hook must be updated and loaded; the optional display bridge
pages are not required. A missing GUI returns `503 ringer_gui_unavailable`,
a concurrent command `409 ringer_gui_busy`, and a missing acknowledgment
`504 ringer_gui_timeout` five seconds after GUI command dispatch. Failed/mismatching GUI
acknowledgments never fall back to an unsynchronized device write.

`volume` accepts the C300X UI
range `0..10` and translates it to the OpenWebNet `41` tens code before sending
`*#8**#41*<code>##`. Success requires both a fresh `*#8**41##` readback and
matching readback of the OEM GUI's ringtone volume setting. For volume alone,
the agent reserves the GUI waiter during the bus write, then asks the GUI to
apply the setting; it does not change mute. If the GUI disconnects after the
bus write, a failed response does not imply that the bus value was rolled back.
For a combined mute and volume command, GUI confirmation comes first. If the write ACKs but
the readback still reports a different volume, the endpoint returns
`409 Conflict` with `error: "ringer_volume_not_applied"` and the confirmed
readback value.

### `GET /api/v1/answering-machine`

Authentication: normal API token.

Side effects: reads answering-machine state.

A C100X offers no answering machine and no memos. There, capabilities report
`answering_machine.supported: false` and `memos` with `supported`, `text`,
`voice`, `media`, `watch`, `delete` and `write_text` false, and the agent
reads and watches no message or memo folder. Every
`/api/v1/answering-machine` route, `GET /api/v1/memos`,
`GET /api/v1/memos/voice/{id}/audio`, `POST /api/v1/memos/text/actions/create`
and `POST /api/v1/memos/actions/delete` answer `409` with
`answering_machine_unsupported_model` before any device I/O.

### `POST /api/v1/answering-machine`

Authentication: normal API token.

Side effects: changes answering-machine enabled state.

Request fields:

```json
{"enabled": true}
```

### Smart home panel

Where `smart_home_panel` is true (a C300X on firmware 1.7.19 or 2.0.2 that
offers the [live camera view](#live-camera-view), with an agent built with a
pinned panel program), Home Assistant can run its own program on the station
display. The program draws on the video plane
`/dev/fb0`, makes the GUI's plane transparent itself and talks to Home
Assistant over one upgraded HTTP connection. The agent keeps the program in
RAM, starts it, keeps the guard that shows the GUI again if the agent dies,
and ends the program for a door call.

The agent runs one program only: the agent build compiles in the SHA-256 that
`panel/build-lock.json` names (`binary_sha256`), and the agent's own build
lock covers that file. An agent built without that lock, or with a lock
without a valid checksum, has no panel: `smart_home_panel` is `false`, an
upload and a session answer `409 panel_unsupported`.

Every panel route except `GET /api/v1/panel` takes the API token as
a bearer token in `Authorization`, also when the agent runs with `api.noAuth`;
without it they answer `401 unauthorized` (with `WWW-Authenticate: Bearer`)
and do nothing.

`PUT /api/v1/panel/binary` uploads the program: the raw body (at most 4 MiB,
`Content-Length` required, no chunked encoding, `Content-Type:
application/octet-stream`) and its SHA-256 in `X-C300X-SHA256` as 64 hex
digits. The agent writes it to `/var/volatile/c300x-panel/panel` (directory
and file mode 0700) through a temporary file and a rename, only if the
checksum matches; the program in place stays otherwise. It answers
`200 {"ok":true,"sha256":"<hex>"}`. Errors: `400 panel_invalid_sha256`,
`403 panel_digest_not_allowed` (`X-C300X-SHA256` is not the pinned checksum;
answered on the head, before the body is read),
`400 panel_sha256_mismatch` (the body is read and dropped),
`400 panel_invalid_body`, `411 panel_length_required`,
`413 panel_binary_too_large` (answered before the body is read),
`408 panel_upload_timeout` (ten seconds without data), `409
panel_upload_busy` (one upload at a time), `409 panel_unsupported`,
`500 panel_write_failed`. The body is not read through the request buffer;
the agent reads it beside its other work.

`GET /api/v1/panel/binary` answers `{"ok":true,"sha256":"<hex>"}` or
`{"ok":true,"sha256":null}` without a program. The file stays until the
station restarts; after an agent restart its checksum is read from the file.

`POST /api/v1/panel/config` with `{"enabled":true}` or `{"enabled":false}`
switches the display's request on or off; anything else answers
`400 panel_invalid_config`. The setting lives in RAM only and starts off:
Home Assistant sends it again after an agent start. The reply is the state:

```json
{"ok":true,"supported":true,"enabled":true,"state":"idle","sha256":"<hex>","last_exit":5}
```

`GET /api/v1/panel` answers the same. `last_exit` is the last panel exit
code or `null` before the first exit. The two state endpoints differ:

| Panel | API `state` | Local `GET /ui/panel/state` |
| --- | --- | --- |
| No window | `idle` | `idle` |
| Waiting for Home Assistant to open a session | `requested` | `requested` |
| Connected | `active` | `active` |
| Window still open, connection lost | `offline` | `active` |
| Display going to sleep after inactivity (exit code 5) | `active` | `sleep` |

During the sleep transition the agent keeps the GUI covered for up to
2.75 seconds so the display can turn off without flashing the home screen.
A door call can interrupt this transition. `sleep` is not a resumable session.

The display asks with `POST /ui/panel/open` for the default page or
`POST /ui/panel/alarm` for the panel's Alarm page (loopback only, header
`X-C300X-UI: 1` or `X-C300X-GUI: alerts-v1`, no Origin, else `403
ui_header_required`). With support, the setting on, the pinned program in place, no
session, no live camera view (also none whose guard is still showing the GUI)
and no video of the station's own (`/var/tmp/lcdsink` is not `1`), the agent
answers `202 {"state":"requested"}` and sends Home Assistant the event
`display.panel_open` with the data `{}` (default) or `{"alarm":true}` (Alarm)
and `ttl_seconds` 30, as it sends
`display.wake`. Otherwise it answers `409 {"state":"unavailable"}` and the
display shows its own page. A request that no session follows within ten
seconds falls back to `idle`; a door call or switching the setting off ends
it at once. The local state endpoint returns only the state, for example
`{"state":"requested"}`.

`GET /api/v1/panel/session` with the API token and the headers
`Connection: Upgrade`, `Upgrade: c300x-panel` and `X-C300X-Panel-SHA256:
<hex>` starts a session. It does not need the setting on. Errors (a JSON body,
the connection then closes): `400 panel_upgrade_required`, `400
panel_invalid_sha256`, `409 panel_unsupported`, `409 panel_busy` (a session
runs), `409 panel_binary_mismatch` (no program, or another one than named),
`409 panel_digest_not_allowed` (the program in place is not the pinned one,
for example one an older agent took; upload the pinned program again),
`409 panel_livecam_active`, `409 panel_video_busy`, `500
panel_plane_failed`. Otherwise the agent arms the GUI plane's guard, writes
its marker that the GUI may be hidden and answers

```
HTTP/1.1 101 Switching Protocols
Upgrade: c300x-panel
Connection: Upgrade
```

Then it starts `./panel --live` in `/var/volatile/c300x-panel` with the
connection as stdin and stdout, stderr on `/dev/null` and a private control socket,
in a process group of its own. The program gets none of the agent's
environment: only `PATH`, `HOME`, `LANG` and `TZ` where the agent has them,
and `C300X_PANEL_THEME` (the theme the display asked for, else empty). The API
token and every other setting stay with the agent. From then on the agent neither reads nor
writes the connection until the program has ended; the lines between Home
Assistant and the program are theirs. When the program has ended the agent
makes the GUI's plane opaque, removes the marker, blanks the video plane
(unless the station shows a video of its own) and writes one last line,
`END <code>\n`, if still connected, and closes the connection. `<code>` is the program's exit
status, or 128 plus the signal that ended it; 127 if it could not be started.

If the connection drops, the panel becomes read-only. The agent keeps the
same process alive over its private control socket. The user can leave the
panel, and inactivity or a door call can still close it. An offline exit
updates `last_exit` without sending an `END` line.

`GET /api/v1/panel/resume` requires the same bearer token, upgrade headers
and pinned SHA-256 as `/session`. On `101 Switching Protocols` the agent
passes the new connection to the existing process. Home Assistant sends
the current layout and state again before controls become available.
A resume request never launches a new panel.

The same two `400` header errors apply. A `409` response distinguishes
`panel_busy` (active but not offline), `panel_closed` (no active session),
`panel_unavailable` (unsupported, display guard lost or station video busy)
and `panel_binary_mismatch` (missing or mismatched pinned program).
A failed upgrade response returns `500 panel_send_failed`.

While the panel runs, Home Assistant can open a separate connection for
camera or visitor audio. Send `POST /api/v1/panel/audio` with the API token,
`Connection: Upgrade`, `Upgrade: c300x-audio` and an empty body. Wait for
`101 Switching Protocols` with `Upgrade: c300x-audio` before sending raw
mono PCM (signed 16-bit little-endian, 16000 Hz, 32000 bytes/s, no WAV
header). Pace the stream in real time and scale volume at the sender.
The agent uses the speaker gain of a 50% announcement. It stores no audio
file. The upgrade accepts the stream, not a guarantee of audible playback.

Bad upgrades return 400, an inactive panel or unavailable speaker returns
409 and a failed job launch returns 500. Only one stream or announcement
can play. Close the socket to stop. A call interrupts playback immediately;
panel exit, player failure, five seconds without forwarding progress or
one hour total also end the stream. There is no final message on this socket.

A door call (a bus frame `*8*1#...` or `*8*2#...`, the frames that end a live
camera view), a video of the station's own or a guard that is gone make the
agent send SIGTERM to the program's process group, and SIGKILL two seconds
later (`END 143` or `END 137` unless the program exits with a code of its
own). An agent that is ended does the same before it exits; an agent that is
killed leaves the GUI to the guard and the marker, as for a live camera view.
A session and a live camera view never run at the same time: while a session
runs, `POST /ui/livecam/start` answers `409 livecam_device_busy`.

## Messages and Memos

### `GET /api/v1/answering-machine/messages`

Authentication: normal API token.

Side effects: none.

Returns local video-message metadata. The endpoint must not return private raw
files unless media is explicitly requested through the media endpoint.

### `GET /api/v1/answering-machine/messages/{id}/video`

Authentication: normal API token.

Side effects: returns the selected video-message media stream.

The id is path-bounded by `C300X_MAX_VOICEMAIL_ID_LEN`.

Video-message and voice-memo downloads share four bounded transfer slots. The
agent streams each file through its event loop without waiting on a slow reader,
so call events and API controls remain responsive. A fifth concurrent download
returns `503` with `media_transfers_busy`. A transfer with no socket-write
progress for two seconds is closed; disconnected clients and agent shutdown also
release the socket and file.

### `POST /api/v1/answering-machine/messages/actions/delete`

Authentication: normal API token.

Side effects: deletes one local video message.

Request fields:

```json
{"id": "message_1"}
```

### `GET /api/v1/memos`

Authentication: normal API token.

Side effects: none.

Returns local text and voice memo metadata. `deleted` lists the ids (same
format as `memos[].id`) of the last 32 memos deleted through the agent, oldest
first, until a memo with that id exists again; the display drops a memo it
still shows only once its id is listed there. `/ui/memos` returns the same. On
a C100X the route answers `409 answering_machine_unsupported_model`; its
display asks for no memos.

### `POST /api/v1/memos/text/actions/create`

Authentication: normal API token.

Side effects: has the station save one local text memo, the way its own
display does: the agent writes `message.txt` into `memos.recordsDir`, sends
`*8*87#4*##`, and `bt_answering_machine` numbers the memo, writes its
`msg_info.ini` and moves the file in. The agent then sends the display's list
request `*#8**100#3##`, whose answer the station also sends to the display,
and for `read: true` marks the memo read with `*#8**#101#3#<n>*1##`.
A save the station refuses (it is recording, for example) answers
`502 memo_create_refused`. The station only saves a memo while it is idle
and refuses with the same plain NACK during a call. When the agent itself
sees a call or stream at that moment (its own stream or Ring Call, a Home
Call, or a call on the station's display), the refusal answers
`409 station_busy` instead: nothing was saved, and the request can be
repeated after the call. The agent never refuses on its own; it always asks
the station first. On a C100X the route answers
`409 answering_machine_unsupported_model` before any device I/O. Further `502`
errors of this route:

| `error` | Meaning |
| --- | --- |
| `memo_records_dir_missing` | The records directory is missing and could not be created or opened to the station. Nothing was sent. |
| `memo_create_failed` | `message.txt` could not be written. Nothing was sent. |
| `memo_list_unreadable` | The station answered the list request with something the agent cannot read. |
| `memo_create_unconfirmed` | The station acknowledged the save, but its list names no new memo. |

Request fields:

```json
{"text_b64": "bWVtbyB0ZXh0", "read": false}
```

### `GET /api/v1/memos/voice/{id}/audio`

Authentication: normal API token.

Side effects: returns selected voice memo audio.

The id is percent-decoded and bounded by `C300X_MAX_VOICEMAIL_ID_LEN`.

### `POST /api/v1/memos/actions/delete`

Authentication: normal API token.

Side effects: deletes one local memo.

The station deletes only memos it has listed since it started; it refuses
any other one, which answers `502 memo_delete_refused` at once. The video
message delete answers `502 video_message_delete_refused` the same way.

Request fields:

```json
{"id": "text/memo_1"}
```

## Media and Calls

RTSP video (`/doorbell`, `/doorbell-video`, `/doorbell-recorder`) starts at
a keyframe for every client: a client that starts playing first gets the
newest keyframe group (SPS, PPS, IDR and the frames since, at most 3 s and
1 MiB), sent at once with timestamps 1 ms apart, then the live frames. Without
a complete group it gets no video until the next keyframe; audio starts at
once. A client whose connection cannot take the group within 200 ms (all
clients starting at the same moment share that time) starts at the next
keyframe instead, so a slow client never holds up the others' video and
audio for longer. When a ring's call and an on-demand view deliver video at the
same time, the clients stay on the stream that came first until its session
ends or it pauses for a second, then start at the other's next keyframe; the
end of one session never drops the other's keyframe group. Each client has its own continuous RTP sequence numbers and timestamps,
also when the station's stream restarts. The agent reads the station's stream
from the first media command of an on-demand start.

In some starts the station encodes analog noise until the outdoor unit's
camera signal is there: the stream's first keyframe is then a picture of
noise, several times as large as a real one, and so are the frames after it.
The agent sends such a first keyframe group to no client, on every station
model and firmware (the bound was measured on a Classe 300X with firmware
1.7.19). It judges the first keyframe of every stream, of a view on Low and
on High and of a ring's call, when it has come whole: with more than 94 bytes
of RTP payload per macroblock of the picture (the size is read from the
stream's SPS) it is noise, and the clients start at the stream's second
keyframe, about a second later, with that group from its start. The client
that started a fixed path's view on Low (`/outdoor-units/<id>/video`,
`/cameras/<id>/video`) takes the station's packets as they come, with the
station's numbering: it gets nothing of a stream until that stream's first
keyframe has been judged; a picture then goes out at once, from the start of
the keyframe, and every packet after it as it comes; after noise the client
starts at the second keyframe like the other clients. Only the first group of a stream is ever kept back,
and for 2.5 s at most: a camera whose keyframes are all that large starts its
clients at its second keyframe, or after 2.5 s with the first group when no
second one came. A stream whose SPS cannot be read, or whose picture is
smaller than 352x288, is never kept back: its clients start as before.
`bridge.first_keyframe` of the video status names the last stream's first
keyframe and whether it was kept back. The still of
`/api/v1/video/doorbell/snapshot/high` and the snapshots of the fixed paths
do not come from this group cache and are not changed by it.

### `GET /api/v1/video/doorbell`

Authentication: normal API token.

Side effects: none.

Alias for current doorbell video status.

### `GET /api/v1/video/doorbell/status`

Authentication: normal API token.

Side effects: none.

Returns doorbell video availability, stream paths, media ownership, and bridge
state. The endpoint must reflect agent/device state, not Home Assistant UI
state. `bridge.audio_level` reports the door level and fine adjustment (see
`POST /api/v1/video/doorbell/audio`) and where the door level is applied.
`bridge.ring_hangup_requested` is true while the native ring-call hangup path is
being driven. `bridge.unit_view_clients` counts the connected, unparked
clients of a fixed outdoor-unit or camera path (see Source-specific RTSP
video), in their own view or joined to another view; they are part of
`bridge.clients`. `bridge.ring_preview_clients` counts the connected, unparked
clients of the ring's entrance preview (`/ring-preview/<call_id>/<unit_id>`),
also part of `bridge.clients`. The answer retires them, and a client that
connects to the answered call takes a retired client's place: before the
answer, `clients - ring_preview_clients` of `max_clients` places are taken
for the answered call.

`bridge.view` names the running on-demand view, as a connection would meet
it, without opening one: `null` when no view runs that a connection could
join (also during a ring, a home call or a stop), else
`{"source": <path>, "fixed": <bool>, "station_joins": <bool>}`. `source` is the fixed path whose
connection joins the view, `/outdoor-units/<unit_id>/video` or
`/cameras/<camera_id>/video`, or `null` when no fixed path or more than
one shows it (two units that dial the same address, a unit and a camera
on one address): the agent never guesses which one the view shows. A
client that finds `null` takes the view over instead of joining it; a
connection to any fixed path but `source` may be refused with
`view_other_unit`.
`fixed` is true when a fixed path started the view: a station path
(`/doorbell`, `/doorbell-video`) that shows the same source then joins it
and only listens. `station_joins` tells what a station-path start (an activation without
`unit`, then `/doorbell`) does beside that view, decided as the activation
decides it. Its target is the station path's own: the unit or camera an
activation last named explicitly, else the station path's default address
(see Outdoor units and calls). A fixed path's view never changes that target.
`true`: the view dials what that target dials (the address and TVCC or
not, as a connection compares them; a unit's archive address such as `20#2`
that dials `20` is the same view as the target `20`), so the start keeps it
and its connection joins it and only listens (no backchannel). `false`: the
view dials another unit or a camera, and the start takes it over (`view_taken_over`, the
fixed path's clients lose it) and the station path shows its own target
with a backchannel. The doorbell events' `video.bridge` carries the same
`view`.

`bridge.station_dial` is the address (`a=DEVADDR`) a station-path start
dials now: the unit or camera an activation last named, else the station
path's fallback, else the default address (see Outdoor units and calls);
`null` when that target is no address the station views.
`bridge.station_default` is the default address and
`bridge.station_fallback` the unit dialed in its place after it did not
answer, `null` without one.

`bridge.last_start_failure` keeps why the last on-demand start failed,
separately for the two kinds of start, because `bridge.last_error` is
cleared by every session that starts, also another path's:
`{"station": <failure>, "fixed": <failure>}`, each `null` or
`{"code": <string>, "at": <UTC time>, "address": <string or null>}`.
`station` is the station path's start (`/doorbell`, `/doorbell-video`
after an activation or on its own), `fixed` the start of a fixed
outdoor-unit or camera path. `code` is the start's error code: for
`station` what `last_error` read then (`view_unit_no_answer:<address>`,
`ondemand_sip_setup_failed:<reason>`, `talkback_start_failed`,
`rtp_relay_start_failed`, `media_takeover_failed`), for `fixed` the PLAY's
reject reason (`scoped_sip_answer_481` when the unit did not answer the
view request, `scoped_video_timeout`, ...). `address` is the dialed
`a=DEVADDR`, verbatim (`21`, `20#2`): the address that did not answer, also
when the next start dials the fallback. A record ends only when a start of
the same kind succeeds, also the fallback's; a refused start (`station_busy`,
`view_unit_retry_wait`, `external_session_active`), a start that lost its
view to a ring or a stop, and the agent's restart leave or reset it: it is
kept in memory.

`bridge.first_keyframe` tells how the last video stream started (see Media
and Calls): `null` until a stream's first keyframe has come whole since the
agent's start, else `{"bytes": <int>, "macroblocks": <int or null>,
"bytes_per_macroblock": <int or null>, "skipped": <bool>, "streams": <int>,
"skipped_streams": <int>}`. `bytes` is the RTP payload of the stream's first
keyframe access unit (AUD, SPS, PPS and the IDR), `macroblocks` the picture
size from its SPS (2160 for 960x576, 1290 for 688x480, 450 for 400x288;
`null` with `bytes_per_macroblock` when the SPS could not be read), and
`skipped` is true when that first keyframe group was noise and went to no
client. `streams` counts the streams whose first keyframe came whole since
the agent's start, of views and of rings alike, also those whose SPS could
not be read or whose picture is smaller than 352x288 (these are never
skipped); `skipped_streams` counts the noise starts among them. The values are kept in memory and stay after the stream has ended.

`video.view_changed` (subscribe with `doorbell_video`) goes out when a view
starts and when one whose start went out ends, of the station path or a
fixed path, however it ends: a stop, its last client leaving, the station's
BYE (its 30 s limit), a ring or Home Call taking the station. A fixed path's
view sends no `doorbell.view_requested`, and its end no
`doorbell.media.closed` unless a stop through the API ends it. Its data is
`{"view": <bridge.view>}` as status names it when the event goes out: a
client reads the status anew for everything else.

### `POST /api/v1/video/doorbell/audio`

Authentication: normal API token.

Sets the level, the hum filter and the hum notch bank of the door station's
sound toward Home Assistant (live view, answered calls and the ring recordings
taken from `/doorbell`). Calls with the home (Home Call) keep their level.
The first three fields are required, the levels as whole numbers:

```json
{"door_level_db": 6, "fine_gain_db": 0, "hum_filter": "off",
 "hum_notch": {"step_mhz": 25036, "top_hz": 651}}
```

- `door_level_db`: `0` (stock), `3`, `6`, `9` or `12`.
- `fine_gain_db`: `-10` to `10`.
- `hum_filter`: `"off"`, `"mild"` (high-pass on the door input) or `"strong"`
  (also the lowest equalizer bands off). It works in the audio chip only: on
  a station without the lever (`hum_filter_supported: false`) it is stored
  and reported but nothing is written.
- `hum_notch` (optional): `{"step_mhz": <12000..26000>, "top_hz": <100..800>}`,
  both whole numbers, or `null`; absent is `null`. With it the software stage
  cuts a notch at every multiple `k * step_mhz / 1000` Hz from 60 Hz up to
  `top_hz`, both included, each a peaking filter of -18 dB and 3 Hz bandwidth
  at 8 kHz (at most 62 notches). It works on every station and model, the
  Classe 100X included (`hum_notch_supported: true`), in RAM only: nothing is
  written, and after an agent restart there are no notches until Home
  Assistant sends them again. The same bank sent again keeps running without
  a restart of its filters. `POST /api/v1/video/doorbell/audio/actions/learn-hum`
  finds the values.

Invalid input returns `400 invalid_audio_level` and changes nothing.
If the supported chip filter cannot be applied, the agent returns
`409 audio_level_not_applied`. The gain can still take effect in software;
the reported filter reflects the installed setting.
Success returns `{"ok": true, "audio_level": {...}}` with the object
described below.

The software stage applies the hum notches and then
`fine_gain_db + door_level_db - chip_gain_db` once per packet before the RTSP
fan-out, on every codec (Speex is decoded first, PCMU and PCMA go through the
same curve). Above 0 dB a soft limiter keeps the sound linear up to -6 dBFS
and bends louder peaks toward full scale without clipping; a peak never comes
out quieter than it came in, so the curve joins 0 dB without a step. Without
notches PCMU stays PCMU (a table per byte), and at 0 dB it passes byte for
byte unchanged; with notches PCMU is decoded, cut, through the gain and
encoded once. The notch filters start from rest with every doorbell media
session.

Side effects on a Classe 300X with the audio chip lever (`chip_lever` is not
`unsupported`): a door level above stock or a hum filter lays the agent's version of the
station's empty `/home/root/demo/Audio_State.sh` over that file (see
[Station file patches](#station-file-patches)); the station runs it at every
audio state change. In the state for the app and Home Assistant
(`EN_AUDIO_IP_EU`) it marks the raise in `/run/c300x-sout-raised` (written
whole, then renamed into place) and then raises the chip's output gain from
its stock 11 by one step (about 3 dB) per 3 dB of door level; without the
mark it raises nothing. While the mark is there the agent reads the gain's
live value, so a mark whose raise has not happened yet counts 0 dB, and a mark
that cannot be parsed still counts the live value. The other states the stub
lists set a gain of their own and only drop the mark; `EN_AUDIO_OFF`,
`EN_AUDIO_IP_IU` and any other state (`FAKE`, an empty or unknown argument)
set 11 again while the mark is there. With a hum filter the hook, also in
`EN_AUDIO_IP_EU`, reads the chip words it changes with the station's own chip
tool (one word for `mild`, five for `strong`), writes them whole to
`/run/c300x-hum-filter` (`.new`, then renamed into place) and only then sets
the filter; a word it cannot read leaves the filter out and writes nothing.
Every other state, and `EN_AUDIO_IP_EU` with the filter off, writes the saved
words back and drops that mark; the hook only reads and writes these words.
Without the tool, or when it fails, the level and the exit status stay as
they are. The hook is laid over only while the file in place is the known
stub or already the agent's own. The agent's own hook is a
`#!` script with a `# c300x-agent audio hook v<n>` line, its level in a
`V=` line and its hum filter in an `H=` line (`0` off, `1` mild, `2` strong;
none in `v1`: off); a hook with that line from any agent version counts as
the agent's own. One whose bytes differ from what the running agent writes
for its level and filter is replaced by the current version when the agent
starts (on a station with the lever, and not while the raised or the filter
mark is there: the hook that set them undoes them) or on the next change. A
change lays a new hook over; `door_level_db: 0` with `hum_filter: "off"`
takes it off, lowers a gain a running call still has and writes back the
words a running call still has filtered. A file that is neither the stub nor the agent's hook is never covered
(`hook_foreign`; `hook_missing` without a file).

`audio_level` fields:

- `door_level_db`, `fine_gain_db`, `hum_filter`: the current settings. After
  an agent restart the door level and the hum filter are read back from the
  hook; without the hook they are 0 and `off` until Home Assistant sets them.
- `hum_filter_supported`: `true` on a station with the audio chip lever (the
  same condition as `chip_lever` not `unsupported`), else `false`.
- `chip_lever`: `ready` (the hook carries the door level), `off` (stock door
  level; the station's stub in place unless a hum filter is set), `not_installed`, `unsupported` (no audio chip
  lever: another model, an unknown `IP_PE.cr`, no `amixer` or no readable
  control; the door level is applied in software), `hook_foreign`,
  `hook_missing` or `write_failed`.
- `door_level_path`, `chip_gain_db`, `software_gain_db` describe the running
  door call (sound toward Home Assistant within the last second, until the
  session ends). Without one nothing is applied and they read `none`, `0` and
  `0`.
- `door_level_path`: where the door level goes in the running call: `chip`,
  `software`, `chip_and_software` (a level changed during a call), or `none`
  for a stock door level or no running call.
- `chip_gain_db`: what the chip adds right now, read from the control while
  sound flows: at every packet (at most every 10 ms) for the first 2 s after
  a call starts (a session start or end, or the first packet after 100 ms
  without one), every 500 ms after that. Before the hook has raised the gain
  in a call it is 0 and the software stage carries the door level.
- `software_gain_db`: what the software stage applies in the running call.
- `hum_notch`: the notch bank in use, `{"step_mhz": <int>, "top_hz": <int>,
  "notches": <int>}`, or `null` without one. `notches` counts the filters.
- `hum_notch_supported`: always `true`: the notches run in the software stage
  on every station.

### `POST /api/v1/video/doorbell/audio/actions/learn-hum`

Authentication: normal API token.

Learns the hum of the door sound: narrow lines at multiples of a grid near
25 Hz (or 12.5 Hz). Request (optional; an empty body learns 20 seconds):

```json
{"seconds": 20}
```

`seconds` is a whole number from `10` to `30`; anything else is answered
`400` with `invalid_seconds`. While a ring call (also before the answer) or a
Home Call runs, or a learning runs already, it is answered `409` with
`hum_learn_busy`; without video `503` with `video_unavailable`.

Otherwise it answers `202` at once with
`{"ok": true, "hum_learning": {...}}` (the object of
`GET /api/v1/video/doorbell/audio/hum-learning`, `state: "running"`) and the
learning runs beside the API. It listens to the door sound toward Home
Assistant after the codec, before the notches and the gain. When doorbell
media runs (a live view), it only listens to that. When none runs, it does
what an activation with `audio: true` does and starts agent-owned on-demand
doorbell media itself, with no client (`doorbell.view_requested` and
`video.view_changed` go out as for any view), and stops it when the
learning ends, unless a client has joined it meanwhile:
that client keeps it and ends it when it leaves. A stop through the API ends
the learning's media as any other view. A ring that starts during the
learning ends it as `failed` with `interrupted`: the ring always wins.

The analysis runs on a worker thread, in RAM only (about 100 KB while it
runs, freed after); nothing is written to flash or files. It takes the
Welch spectrum (8192-point FFT, Hann window, 50 % overlap, 0.977 Hz bins)
and finds lines: local maxima of 40 to 1000 Hz at least 8 dB above the
median of the bins 4 to 12 below and above, their frequency interpolated
from the logarithm of the three bins around. The lines within 0.5 Hz of a
multiple n of 25 Hz give the fundamental `f0 = sum(p * f * n) / sum(p * n^2)`
(`p` the line's prominence in dB); with fewer than two such lines or `f0`
outside 24.5 to 25.5 Hz there is no hum. When at least two lines lie within
0.5 Hz of odd multiples of `f0 / 2`, the grid's step is `f0 / 2`, else `f0`.
The hum's lines are the lines within 0.5 Hz of a multiple of the step.
`top_hz` is always 800: weaker lines of the comb show only at times, so the
notches reach above the highest line the learning saw.

### `GET /api/v1/video/doorbell/audio/hum-learning`

Authentication: normal API token.

Side effects: none.

```json
{"ok": true, "hum_learning": {"state": "done", "error": null, "seconds": 20,
 "result": {"step_mhz": 25036, "top_hz": 800, "lines": 22,
            "strongest_db": 21.3, "reduction_db": 18.1}}}
```

- `state`: `idle` (none since the agent started), `running`, `done` or
  `failed`. The last learning's state and result stay until the next one
  starts or the agent restarts.
- `error`: `null`, or why the learning failed: `interrupted` (a ring came,
  the sound stopped for 3 s, or the agent stopped), `no_audio` (no sound
  within 15 s of the start), `media_start_failed` (the on-demand media did
  not start) or `out_of_memory`.
- `seconds`: the whole seconds of sound taken so far.
- `result`: `null` unless `state` is `done`. `step_mhz` and `top_hz` are the
  values for `hum_notch` of `POST /api/v1/video/doorbell/audio`; both are
  `null` with `lines: 0` when no hum was found. `lines` counts the hum's
  lines, `strongest_db` is the prominence of the strongest of them and
  `reduction_db` how much the bank lowers their summed power (its response
  at each line), both to 0.1 dB and `0.0` without hum. The learning does
  not apply the result: Home Assistant sends it with the level.

### `POST /api/v1/video/doorbell/actions/activate`

Authentication: normal API token.

Side effects: starts or renews agent-owned on-demand doorbell media.

Request fields:

```json
{"audio": true}
```

A success that had to end a running view of another target first (see the
optional `unit` in Outdoor units and calls, and `bridge.view.station_joins`
for a start without `unit`) adds `"view_taken_over": true`; the clients of
that view lost it. A success after which a station-path connection joins a
running fixed view and only listens (no backchannel) adds
`"view_joined": true`, decided as `bridge.view.station_joins` is: the
start's outcome, where `station_joins` read before the start may be stale.

The endpoint may return `409 Conflict` with `external_session_active` when
another media owner is active, for example a call answered on the station's
display; that guard lasts for the whole display call (at least 65 s, renewed by
each view frame) unless the call's end frame clears it earlier.

While the station is busy it answers `503` with `error`
`video_activate_failed` and `last_error` `station_busy`, and does not call
the station; an RTSP `PLAY` that would start on-demand media
gets `503` (reason `ondemand_start_refused`). The guard is set when the
station answers the on-demand call with `486 Busy`, lasts up to 65 s and is
freed at once by the next call-end bus frame.

When the outdoor unit at the dialed address does not answer the station's
view request, a station-path start fails with `last_error`
`view_unit_no_answer:<address>` (`PLAY` gets `500`, reason
`media_start_failed`). `<address>` is the dialed `a=DEVADDR` with `_` for
`#` (`20`, `21_2`). The station sends `*8*4#1<own>*<DEVADDR>##` for the
INVITE, waits 1.9 s for the unit and then declines the INVITE with SIP 481:
no outdoor unit is at that address, or it is not reachable or busy. Any
other SIP failure of the start reads `ondemand_sip_setup_failed:<reason>`
(`register_<status>`, `answer_<status>`, `answer_timeout`, `register_io`,
`invite_io`, `setup`).

After `view_unit_no_answer` the agent does not call the station again for
that target for 65 s, so a client that redials every few seconds does not
put a view request on the bus each time: an activation that would dial it
answers `503` with `error` `video_activate_failed` and `last_error`
`view_unit_retry_wait` (also `bridge.last_block_reason`), an RTSP `PLAY`
that would start it gets `503` (reason `ondemand_start_refused`). The
window is the busy guard's: a unit busy with another call is free again
within it, and a unit that is not there answers no retry. No bus frame ends
it early. The agent holds up to four such targets at a time. An activation
that names another unit, the station path's start at its fallback (see
Outdoor units and calls) and the fixed unit and camera paths are not held
back; when the fallback does not answer either, both addresses wait and
`last_error` names the fallback's. Rings and answered calls never pass
this guard.

### Named surveillance cameras

The camera catalog is read on request. Each item has `id`, `name`, `where`,
`type` (`tvcc` or `vde_camera`) and boolean `executable`. For example,
`tvcc_21_2` is TVCC at `21#2`, not the door or lock at that address.
Only named bus-camera instances of archive objects 10061 and 10051 are
listed. No inferred default, IP camera, lock child, or manually supplied
address is accepted. Missing or malformed archives yield no items.
The agent also checks view frames against that catalog. A qualified or
unqualified camera echo, even after media teardown, is not a door address.
While such a view is attributed only to a camera, implicit current-unit
unlock is refused. A separately addressed lock is unaffected.

Activation re-reads the catalog. Unknown IDs return 404; unsupported media
or a conflicting call returns 409. A 200 echoes the selected `source_id`,
not proof of video. The unqualified doorbell warmup preserves that selection.
In the stock C300X 1.7.19/2.0.2/3.0.6 and C100X 1.5.8 answering machines,
TVCC adds the session SDP attribute `a=TVCC:1`: the station issues
`*8*86#1<own>*<DEVADDR>##` instead of the ordinary view's WHAT 4.

The doorbell video status reports `bridge.source_id` only for an established,
agent-owned named media session. It is null for a selection awaiting PLAY,
an outdoor-unit view, ring, home call, or stopped session. It identifies the
SIP request, not the physical source of every frame. The shared RTSP path,
snapshot and stop action are not bound to that ID. Do not use them as
source-guarded operations. No cycle action is advertised: stock dialog
camera sliding is not an unqualified request to start the next camera.

### Source-specific RTSP video

When `capabilities.unit_stream` is true the station RTSP listener also
accepts these paths under its existing access policy:

| Path | ID comes from | Required on the item |
| --- | --- | --- |
| `/outdoor-units/<id>/video` | `GET /api/v1/outdoor-units`, including bus-learned units | `unit_stream_supported: true` |
| `/cameras/<id>/video` | `GET /api/v1/cameras`, including VDE and TVCC | `executable: true` |

Pass the inventory ID, not a lock address or an inferred camera number.
An outdoor unit's ID can be `20` while its archive address is `20#2`.
For an archive default behind an apartment interface, the full address
identifies the entrance but the SIP dial address can be the configured
station default (`20`). A scoped view uses that mapping only when the
station's explicit default, complete archive and learned addresses agree
unambiguously. Otherwise no such default view is offered. The agent checks
both identity and destination again at PLAY. Other entrances, including a
bus-learned `21`, keep their full address; there is no fallback to `20`.
The general `on_demand_supported` field does **not** guarantee a fixed stream.
Do not send these URLs to older agents that do not advertise `unit_stream`.

DESCRIBE lists a PCMU audio track (`streamid=0`) and an H.264 track
(`streamid=1`); for a unit whose `video` is `false` it lists no video track,
and PLAY then needs the audio track. A unit whose `video` is `true` or
`null` is offered with video: the station's SIP answer decides. When it
declines the video (`m=video 0`, or no `m=video`), PLAY goes on with the
door audio and the backchannel, the video track stays without packets and
the unit's `video` becomes `false`. For `/outdoor-units/<id>/video`, and when
`capabilities.unit_stream_talk` is true, it also lists the station path's
backchannel track (`streamid=2`, `a=sendonly`, PCMA or PCMU 8000 Hz). A
camera path (`/cameras/<id>/video`) has none: the station does not take
audio into a TVCC view, and a camera has no speaker. SETUP uses
interleaved TCP, once per track; the channel pairs must not overlap
(`461`). The video track is required (the audio track for a unit without
a camera, which has no video track to set up), the other tracks are
optional. Any
other track or a refused SETUP ends the connection. PLAY rechecks the
target and starts a view on an idle station: the door audio of that dialog
goes to the client. It does not answer a ring or open a lock. The client
receives only audio and video authenticated for its own SIP session, not a
previous viewer's keyframe cache. A client that did not set up the audio
track receives video only. The scoped client releases its own session on
teardown or disconnect.

The client that starts an outdoor unit's view talks to that unit the way
the station path's client does: the RTP it sends on the backchannel
channel after PLAY goes, in the station's configured codec (Speex or
PCMU), into the view's own SIP dialog; while it sends nothing, the dialog
carries silence, as the station path's view does. The view's dialog never
takes the microphone of a ring call: a ring ends the view first, and a
camera's view sends no audio.

Toward the station, a view, an answered ring and a call with the home send
the talk audio the way the vendor app does: 20 ms frames on a 20 ms grid
of the monotonic clock (50 packets a second), the RTP timestamp 160 on per
frame, consecutive sequence numbers, no marker bit; a client's marker bits
are not passed on. When the client's audio runs out, the silence that
follows starts on a later grid slot, and the timestamp moves over the
slots in between. The agent holds up to 12 frames (240 ms) of a client
that sends in bursts, such as go2rtc's 1024-byte G.711 packets, and drops
the oldest frame beyond that. A media loop that is late sends up to five
due frames at once; after a longer delay it sends the newest five and moves
the timestamp over the rest.

The station has one on-demand view at a time. A connection that needs the
view already running joins it instead of starting another; the view's SIP
dialog dials the same `a=DEVADDR` (and TVCC or not) as the new connection
would. The view's source counts from the moment it starts, also while its
dialog is still being set up:

- A fixed path joins the station path's running view of its source with
  the SDP above (no backchannel): the door audio and video of that view,
  or video only (the H.264 track alone) when the station path's clients
  are video-only (`/doorbell-video`). It keeps the view after the station
  path's clients have left and is closed when the view ends or the agent
  stops it.
- A station path (`/doorbell`, `/doorbell-video`) joins a fixed path's
  running view when the station path shows that source: the unit selected
  by the last activation or by that fixed view, else the default unit.
  `/doorbell` gets the SDP above (no backchannel) and the view's door audio
  and video, `/doorbell-video` its video-only SDP and the video; each is
  numbered on its own and starts at a keyframe. It is closed when that view
  ends, also when its fixed client leaves.
- Another connection to a fixed path whose view runs joins that view the
  same way, for example a second consumer of the same outdoor unit, and is
  closed when the view ends.
- A joined client's SETUP of a backchannel track answers `461`; the
  connection goes on. Only the client that started the view talks; a
  client that joins listens.

A fixed path that starts its own view on an idle station ends the station
path clients that an explicit stop parked: they belonged to the ended view.

A connection that needs another source while a view runs is refused at its
first request with `453` and the header `X-C300X-Refusal: view_other_unit`;
`bridge.last_rtsp_reject_reason` reads `view_other_unit`. Every `453` names
its reason in `X-C300X-Refusal`: also `view_busy` (a fixed path while
station path clients are connected without a view it could join),
`client_capacity`, and `incompatible_path` (a DESCRIBE whose audio mode
differs from the clients already sharing the view). Only an activation
for another view ends the running view (`view_taken_over` in its answer):
one whose target dials another address than the running view, with a
`unit` or without one (then `bridge.view.station_joins` is `false`). A
target that dials the running view keeps it. An RTSP
connection never does.

#### Outdoor ring preview

With `capabilities.ring_preview_scoped: true`, use
`rtsp://<agent>/ring-preview/<call_id>/<unit_id>` for a preview of an already
active unanswered ring. Admission requires the current ring and
its confirmed caller, not a default attribution. DESCRIBE and PLAY cannot
start another view. If the caller changes, another press invalidates that
association, or the SIP dialog ends, the agent closes this preview. It
does not rebind an ambiguous dialog to a different entrance. The station's
ordinary ring stream is unchanged.

The SDP has two tracks: the station's H.264 video (`streamid=1`) and a
silent PCMU/8000 audio track (`streamid=0`, payload type 0). The station
sends no door audio before the ring is answered; the audio track exists for
players that do not start without one. Set up only the tracks you want,
over TCP interleaved (`SETUP` over UDP is answered `461`). A client that
sets up `streamid=0` receives one RTP packet every 20 ms: 160 bytes of
`0xFF`, timestamps 160 apart on an 8 kHz clock, its own sequence numbers
and SSRC (the one in the `SETUP` answer), no marker and no RTCP. Frames a
late agent leaves out still advance the timestamp. A client that sets up
video only receives no audio packets. The silent track does not depend on
the station's talk codec (PCMU or Speex). When the ring is answered or ends,
the preview closes as described above, its audio with it.

#### Passive scoped snapshots

Use these API-bearer authenticated GETs only when `capabilities.scoped_video_snapshot`
is literal `true`, and only while the exact fixed outdoor-unit or TVCC view
is playing. Use the same canonical ID as in the scoped RTSP URL. Named VDE
cameras, rings, the default station camera, and shared video are not sources
for these endpoints. A configured API bearer is required even in no-auth
bootstrap mode; the capability is absent when video or the API token is
not configured.

A successful response is `200`, `Content-Type: video/h264`,
`Cache-Control: no-store`, and `X-C300X-Video-Generation` containing a
positive decimal station-process view generation. The body is one Annex B
H.264 IDR access unit with its in-band SPS and PPS, at most 262144 bytes
including start codes. The frame must be no more than 10 seconds old at the
time of the read. Only the successful snapshot exposes this generation; it
is not a boot ID, an artifact identifier, or a value to compare with a
separate status request. Clients must still discard results if their own
exact playback session is no longer current.

Unknown or unsupported IDs return `404 scoped_snapshot_source_not_found`.
A supported source with no exact live owner or no complete recent frame
returns `409 scoped_snapshot_unavailable`. The read does not open, change,
or wait for a stream, write files, request an IDR, or fall back to another
camera. Firmware that does not supply a complete bounded in-band frame
is unavailable rather than substituted.

For a refused authenticated PLAY, check `bridge.rtsp_play_failures` and
`bridge.last_rtsp_reject_reason` in `GET /api/v1/video/doorbell`.
`scoped_busy` means local admission failed; `view_other_unit` that a view
of another source runs (also for a refused DESCRIBE); `scoped_sip_register_403` and
`scoped_sip_answer_486` are examples of numeric SIP refusals.
`scoped_sdp_unusable` means the accepted dialog had no usable negotiated media.
`scoped_video_timeout` means no eligible authenticated source video arrived
before the deadline; `scoped_generation_revoked` means the view lost ownership
during admission or setup. The reason describes the last rejection, not a history.

After SIP setup fails or the answer has no usable media, the same fixed
RTSP path refuses DESCRIBE for five seconds with `503`, `Retry-After` in
seconds and the diagnostic reason `scoped_retry_wait`. Retries do not extend
the pause. Other paths are not put on hold. The original start error remains
in `last_start_failure.fixed` until the next fixed start result.

### `POST /api/v1/video/doorbell/actions/stop`

Authentication: normal API token.

Side effects: stops agent-owned on-demand doorbell media.

### `GET`, `POST /api/v1/video/picture`

Authentication: normal API token.

Side effects: POST changes one picture control of the active video source.

A connected GUI advertising `picture=1` provides the legacy ring-only path.
An eligible C300X (firmware 1.7.19; 2.0.2 with a bound ADV7180 video decoder,
HW rev 2/3, or TVP5150, HW rev 1/4; 3.0.6 with its bound TVP5150, as the 3.0.6
package requires HW rev 4), or a C100X on firmware 1.5.8 with its bound
TVP5150 (the HW rev 4 capture path), can also report
`bridge.picture_controls_scope: "ring_and_on_demand"` with
`bridge.picture_controls_supported: true`. The model is the station's own
(the agent detects it at runtime), not the configured one. Model and firmware alone do not
enable it: an authenticated status or capability request during owned media
checks the capture source on the bounded media worker. The read result is
cached for that media session; no source is opened while idle.
`camera_picture.supported` reports whether either path is available.
Missing or unknown scope does not extend GUI support beyond ring calls.

`GET` returns brightness, contrast and saturation; POST accepts one `control`
with a percentage `value` (0 through 100 in steps of 10). Direct success returns
source readback; legacy success returns the GUI object's values. Neither
measures the rendered picture.
Direct control requires a supported source and valid readings for all
three controls. If any reading is unavailable, the agent refuses direct
control for the rest of the session. Ring calls may use the GUI instead.
After a restart, the station may need to set contrast once before all
three controls become available. On C100X, off-grid values are reported
as the nearest daytime step.

A successful contrast read-back on TVP5150 does not prove that the picture
changed. Only brightness and saturation have independent read-back on
that decoder. The agent reports a change as not applied and attempts to
restore the previous value if the write fails, verification fails or the
750 ms deadline expires.
Changes last for the current media session; the station applies its own
values again when the next session starts. 3.0.6, the 2.0.2 path and the
C100X are not yet tested on a device; 1.7.19 is.
Direct operations check media ownership and session identity during execution.
A failed direct write returns an error; it is not retried through the GUI.
When the write or its read-back fails, the agent writes the previous value
back while the media session is still its own.
No extra idle poll, recording, configuration write or media restart is needed.

Errors:

| Status | `error` | Meaning |
| --- | --- | --- |
| `400` | `invalid_picture_control` | A POST without a body, or a JSON object whose `control` is not `brightness`, `contrast` or `saturation`, or whose `value` is not an integer 0 through 100 in steps of 10. |
| `400` | `invalid_json` | The body is not a JSON object. The agent's request parser answers this for every route before the route runs. |
| `405` | `method_not_allowed` | The method is neither `GET` nor `POST`. |
| `409` | `media_busy` | The media worker is busy with another job; nothing was changed. Unlike the media actions, this route answers `409`. |
| `409` | `picture_controls_unavailable` | Neither the direct nor the GUI path is available for the current media, or the GUI answered with missing or out-of-range values. |
| `409` | `picture_not_applied` | Direct path: the write failed, a re-read failed, the value read back differs, or the 750 ms verification deadline passed; the previous value is written back while the agent still owns the media. Legacy path: the GUI read back a different value than the one sent. |
| `409` | `picture_gui_busy` | The GUI is still handling an earlier ringer or picture command. |
| `500` | `ringer_gui_id_failed` | The agent could not create a command id for the GUI (reading `/dev/urandom` failed). |
| `503` | `picture_gui_unavailable` | No GUI listener for the legacy path. |
| `503` | `ringer_gui_unavailable` | The command could not be handed to the GUI listener, or the agent shut down before the GUI answered. |
| `504` | `picture_gui_timeout` | The GUI did not acknowledge within five seconds. |

### `GET /api/v1/calls/doorbell`

Authentication: normal API token.

Side effects: none.

Alias for doorbell ring-call status.

### `GET /api/v1/calls/doorbell/status`

Authentication: normal API token.

Side effects: none.

Returns active ring-call status, media ownership, capture readiness, and
`hangup_requested` while the native ring-call hangup path is being driven.
`talkback_ready` is true only while the answered ring-call audio and UDP listener
are active and the HTTP caller's peer has a live, unparked RTSP connection after
PLAY. HA waits for this before sending an announcement. This field uses the same
peer-admission check as UDP media; it does not reserve a connection or replace
per-packet checks. Older agents omit it and retain their legacy readiness behavior.

### Station inventory

`GET /api/v1/station/inventory` requires the API bearer token, even if
unauthenticated API access is otherwise enabled. It returns the installed
station configuration as read-only metadata. The response contains `archive` (read status),
`partial`, `truncated` and `items`. Each item describes one configured
function by `type`, numeric `class_id`, display `name` and `address`.
An identified variant can also have a numeric `variant_id`.
A missing address is not replaced
with that of a nearby outdoor unit. Configuration templates alone are not
installed devices. No network credentials or video URLs are returned.

Use this list to show users what is configured. Membership is **not**
permission to open a lock, make a call or request video. For playable
sources use the dedicated camera and outdoor-unit endpoints and their
capability flags. Bus-learned entrances can appear in `/outdoor-units`
even when absent from the archive. An unreadable archive is not evidence
of an empty installation. A file containing no bytes or only XML whitespace
reports `archive: "empty"`, not an authoritative empty equipment list. The
agent bounds each read to 128 KiB and each
response to 128 records. An unrecognized structure is reported as partial;
reaching the row limit also marks the response truncated.

### Outdoor units and calls

Capabilities report `api_version: "2"`, `capabilities.outdoor_units` and
`capabilities.calls`; `capabilities.unit_stream` and
`capabilities.unit_stream_talk` (the backchannel of an outdoor unit's view)
are true with configured video. `capabilities.intercom_calls` is
`{"supported": true, "call": true, "call_external": true, "call_peer_kind": true, "call_general": true, "call_pager": true, "hangup": true, "hangup_instance": true}`:
`supported`, the agent reports the station's intercom calls; `call`, it
offers `POST /api/v1/intercom/actions/call`; `call_external`, that route also
calls external intercom units; `call_peer_kind`, it checks a peer's expected
kind and address before dialing; `call_general` and `call_pager`, it also makes
the general call and the pager call; `hangup`, `POST
/api/v1/intercom/actions/hangup` for the manual button; `hangup_instance`,
the call-bound route for a card displaying one intercom call (see below).

- `GET /api/v1/outdoor-units`: the units (`id`, `where`, `action_where`,
  `on_demand_supported` (boolean: configured video and a supported target),
  `lock_where` (the unit's lock: its `action_where`), `name`, `source`,
  `default`, `door`), `default_unit` and
  `archive`. The `seen` units and the full `where` that a unit without an
  archive entry took from a caller frame are kept in `outdoor-units-seen`
  next to the agent's configuration, so they survive an agent restart. `door` is `null` for a unit without a door contact, else
  `{"state": "open"|"closed"|null, "age_ms": N|null}`: the state and the
  time since its last change, `null` while no frame came since the agent
  started. A unit has a door contact once a door frame of it was seen
  (bt_vct: `*8*66*<where>##` opened, `*8*65*<where>##` closed, `<where>`
  the plain unit address such as `20`; a frame of a unit not known yet adds
  it as `seen`); the agent keeps that in `outdoor-units-doors` next to its
  configuration. The station has no query for the state. `video` is
  `true` for a unit with a camera, `false` for an audio-only unit and `null`
  while the agent has not learned it: the station stores this nowhere and
  takes it per call from the mode of the bus frames (`4` audio and video,
  `2` audio only; the view, answer and end frames of such a unit carry `2`
  too, for example `*8*1#5#2#23*112##` and `*8*3#5#2*4112##`). The agent
  learns it only from calls of this station. A ring INVITE without video can
  fill an unknown capability with `false` only for the uniquely identified
  caller of the first press. It does not update a default fallback, a later
  press or a different caller, or override known media capabilities.
  The agent also learns `false` from an accepted ring's caller
  frame in mode `2` (`*8*9#1#2*<where>##`) and from a mode `2` view frame
  that names the station's own internal unit (`*8*1#5#2#<where>*<own>##`,
  `<own>` from `conf.xml`), `true` from a ring's caller frame in mode `4`,
  and from the station's answer to its own view of the unit: `false` when
  it declines the video, else `true`, which also corrects a unit kept as
  audio-only. The view frames of another indoor unit and a view's caller
  frame (`*8*9#5#2*<where>##`, it names no indoor unit) count for nothing.
  Learning from a caller or view frame requires an exact qualified address
  or a unique plain one. An archive sibling beyond the 16 listed outdoor
  units still makes its plain address ambiguous. The agent also remembers
  up to 16 omitted bus-discovered addresses in memory to reject conflicting
  plain callers. This includes qualifiers folded into a plain archive row
  even below the table limit (for example `21#2` and `21#3` at archive
  address `21`). These exclusions do not create units or prove a qualified
  match. Beyond that bound only qualified addresses can establish
  media capability from frames or ring audio for the rest of that agent run.
  The agent keeps it in `outdoor-units-media` next to its configuration.
  `500 out_of_memory` when the agent cannot allocate the answer.
- `GET /api/v1/calls`: `boot_id` (drawn at agent start), `current_call_id`,
  `caller_frames_ignored`, `station_state` and live calls plus calls ended in
  the last 60 s. Each call carries `can_hangup`: `true` while a hang-up of it
  would be taken (see below), `false` for an ended call and for one the agent
  holds no leg of. Each call also carries `display_other`: `true` once any view
  frame (`*8*1#5#…`) since the call started showed something other than the
  call's `unit` (another unit, a camera, an address no unit has, or a view
  frame the agent cannot read), once a caller frame named another unit than
  an earlier caller frame of the call (in the same press or a later one), and
  while the call names no unit; else `false`. It covers every press of a
  ring: a frame of the first press's unit marks a later press of another
  unit. A frame after the call ended no longer counts for it. The agent sees
  every bus frame, also one whose event Home Assistant never received.
  `media_unit_confirmed` is separate from the action target: only an exact
  qualified address or a unique plain address confirms that unit for media.
  A pending or defaulted call has no such proof. Without affirmative proof,
  use the current dialog's negotiated media, not a selected unit's camera capability.
  `keepalives` counts the keep-alive frames of the call that the station
  took, `keepalive_errors` those it refused or the agent could not send
  (see Length of a conversation below); both are `0` for a call that gets
  none.
  `station_state` is the station's own call state from its frame
  `*#8**35*<code>*0*0##` on the bus events (`{"code", "state", "age_ms"}`),
  `null` until one was seen. While none was seen, the first request sends
  the station the question (`*#8**35##`) unless the agent's own is still out
  (see [Quiet station](#quiet-station)). It waits neither for the answer
  nor for the OpenWebNet waiting places: it is answered with
  `station_state: null`, and the station's answer comes on the bus events
  like every change of the state, so a later request has it. Without the
  bus events (`events.udp.enabled` false) the state stays `null` and nothing
  is asked. `state` by `code`:
  `0` `idle`, `1` `setup` (a ring or view is set up), `2` `ringing` (the ringtone plays), `3` `viewing` (a view
  without a ring), `4` `waiting` (the ringtone is over, timed out or muted,
  and the call still waits), `5` `calling` (the station placed a call itself,
  an intercom call, and waits for the answer), `6` `conversation`, `7` `answering_machine`
  (it took the call), `8` `greeting`, `9` `recording`, `12` `playback` (it plays
  a stored message or a stream to an app); any other code has
  `state: null`. A ringing call is answered when the station reports `6`
  or the answer frame `*8*2#1#…` comes (`answered_by` `ha` while Home
  Assistant answered the ring leg, `display` for a confirmed monitor
  answer, `app` for a remote answer in Smartphone mode, otherwise
  `station`), when it reports `7`
  (`answering_machine`) and when the agent answers its ring leg for Home
  Assistant (`ha`). An on-demand view during a ring answers nothing: every
  on-demand view reports `3`, then `6` (after `*8*2#5#…`), so `6` answers
  no ring while the agent's own on-demand view runs and it has no ring leg;
  the answer frame `*8*2#1#…` still does. A
  media close ends only its own call: the close of the agent's ring leg or
  the bus end frame `*8*3#1#…` the ring call, the close of the agent's
  on-demand view, the bus end frame `*8*3#5#…` or `*7*0*##` a view call; a
  view that ends during a ring leaves the ring call ringing. A bus end frame
  is a media close only while the agent has media of that call: its ring leg
  or view, or the display's or the app's after their answer or view. The end
  frame of a ring that nobody answered and that the agent has no ring leg of
  (only the bus rang) ends nothing: that call ends on the station's idle
  (1.5 s after `*#8**35*0`) or after 90 s without a change
  (`reason: "timeout"`). A call
  the station holds stays live while its state is not `idle`; once it is `idle`, a call that was live
  then and that nothing else ended within 1.5 s ends with
  `reason: "station_idle"`. `intercom` is the station's intercom call: the
  live one, else the last one since the agent started, `null` before the
  first (see Intercom calls below). An intercom call is never in `calls`
  and never `current_call_id`.
- `POST /api/v1/calls/{call_id}/actions/answer`, `.../hangup`: answer or hang
  up the current call: the live ring call, else the live on-demand view, which
  a hang-up stops (an answer of a view gets `409 call_not_ringing`). A
  hang-up ends only a call the agent holds a leg of: its ring leg (ringing,
  or answered by Home Assistant) or its own on-demand view. A ring call that
  the display, the app or the answering machine answered and a view that the
  display or the app holds get `409 station_busy`; a ringing call without the
  agent's ring leg (only the bus rang, for example with smartphone
  forwarding) gets `409 ring_call_not_active`, as its answer does. Nothing
  reaches the station then, the call goes on and stays current, and a
  running on-demand view goes on: a ring call's hang-up never stops a view.
  The ring leg of an outdoor unit without a camera has audio only: the
  station invites with one `m=audio` and no `m=video` (its ring in mode
  `2`), and the agent's `183` and `200` carry audio only; answering and
  talking work as for any ring.
  A call id
  that is unknown, ended or not current gets `409 call_not_current` with
  `current_call_id`; nothing reaches the station. Success bodies are those of
  the 3.0 unscoped routes, which are gone.
- `POST /api/v1/outdoor-units/{unit_id}/actions/unlock-call` requires an
  explicit unit and `{"call_id":"<id>"}`. At bus dispatch the current ring
  must still be ringing or answered, confirmed since its last press by a caller frame for that
  unit, and not closing. Otherwise no unlock is sent. A queued request is
  checked again. Never fall back to ordinary unlock on error.
- `POST /api/v1/outdoor-units/{unit_id}/actions/unlock-recorded-ring` also
  requires a positive integer `press_seq` matching the confirmed press at
  dispatch. Once Home Assistant answers and hangs up, the same press remains
  eligible for up to 60 seconds, only if that call was the latest and no call
  is active. A newer press or a replacement call invalidates that recording's
  unlock. `GET /api/v1/calls` reports the press sequence.
- `POST /api/v1/outdoor-units/{unit_id}/actions/unlock`, `{unit_id}` may be
  `current`; optional body `{"call_id": "..."}`, which must be a call of that
  unit, live or ended less than 60 s ago (else `409 call_not_current`).
  `404 unknown_unit` for an unknown unit. While the ring call's unit is not
  known yet (from the ring until its caller frame, at most 1 s, then the
  default unit stands in, also for a ring answered before then), `current` is no unit: `409 call_unit_pending` with
  the ring's `call_id` and `retry_after_ms` (the time left until the default
  unit stands in, 1-1000); nothing reaches the station, and the request can
  be repeated then or after `call.caller_identified`.
- `POST /api/v1/video/doorbell/actions/activate` takes an optional `unit`
  (without it: the current ring's unit, else the selected view, else the default unit; while the ring
  call's unit is not known yet, `409 call_unit_pending` as for the unlock,
  unless the ring's own video answers). During a ring an explicit unit must
  match the identified caller; otherwise it gets 409. On
  demand, the INVITE's `a=DEVADDR` names the unit: the station path's default
  address (see below) without a named unit, the unit's full address (`where`,
  verbatim, e.g. `21` or `20#2`) for any other. The station's bt_answering_machine sends a
  view (`*8*4#1<own>*<DEVADDR>##`) for a DEVADDR that starts with `2` and
  whose number after that `2`, up to `#`, is below 96 (`21`, `210`,
  `295#1`; not `296`); it reads an empty number as 0. The agent refuses a
  DEVADDR without a unit address after the `2` (`2`, `2#1`), which names no
  unit. Another unit gets
  `409 unit_video_unsupported`, also while a view runs, which then goes on.
- The station path (an activation without `unit`, a `PLAY` of `/doorbell`
  or `/doorbell-video` without one) dials the station's default unit, the
  one `default_unit` names: `conf.xml` `p_default`, without one
  `video.sip.devaddr`, without that `20`; by the default address itself
  (`20` for a default unit `20#2`) and whether or not `archive.xml` lists a
  unit there, because the archive only has the units someone added on the
  display. For this rule the agent reads `conf.xml` and `archive.xml` once,
  at the first use at which the station's `conf.xml` is there and whole (the
  station writes it while it boots), and keeps what it read while it runs:
  an installation that was changed takes an agent restart. Before that read
  the configured address is dialed and nothing is learned or stored.
  Only after the default address did not answer a view request
  (`view_unit_no_answer`) and while nothing shows a unit there, the next
  station-path start dials another unit the station knows, the fallback,
  instead of waiting. A unit is known at the default address when
  `archive.xml` lists it, when it rang or reported its door (a caller frame
  `*8*9#1#<mode>*<where>##` or a door frame; never the view frame, which a
  view request may cause), or when a view of it started; the last two are
  kept in `station-view-default-known` next to the agent's configuration
  (one line, the address; written once). With a known unit an unanswered
  request means busy or out of reach: the guard and no fallback, so another
  flat's call never moves the station path to the other entrance. The
  fallback is the first unit of
  `archive.xml`, then the first `seen` unit, that the station can view (see
  the rule above), that is at another address than the default and that did
  not itself fail to answer in the last 65 s. A view request cannot add a
  `seen` unit: it names the default address or a unit that is in the list
  already. Without such a unit the default address stays. The fallback is
  kept while it works, also across agent restarts and reboots, in
  `station-view-fallback` next to the agent's configuration (one line: the
  default address and the fallback; written when the fallback changes,
  never per start). A file for another default address, or with any other
  content, counts as none and is removed when the agent starts. The
  fallback ends when it does not answer itself and when the default unit
  rings, reports its door or a view of it starts (its fixed path, or an
  activation that names the default unit).
  An activation that names a unit always dials that unit, also the default
  unit.
  A running view of another unit ends first
  (BYE, its cached frames dropped, `doorbell.media.closed`, the view call
  ends); the RTSP clients stay connected and get the new unit's view. The unit
  stays selected for later streams until the next activation. An activation
  that waits for its media operation keeps the unit it started with: a ring
  or a display view that comes meanwhile changes neither its unit nor its
  answer.

With `star_key: true`, the C300X monitor publishes `star_key.pressed` and
`star_key.released` with empty data, independently of the default action.

The separate wired apartment bell publishes `floor_bell.pressed` with
empty `data` on the press edge. Subscribe when the flat capability
`floor_bell` is true. This signal has no call ID or outdoor unit. Key
release and repeat do not publish events or change the station call state.

Events: `doorbell.pressed` carries `call_id`, `press_seq`, `unit` and `attribution`.
The first accepted press of a call has `press_seq: 1`. Another accepted press
increments it and starts with no confirmed unit, even within the same call.
Match the caller event by both fields; duplicate bus frames are not new presses.
Other events are
`call.caller_identified`, `call.answered`, `call.view_started`, `call.ended`,
`station.call_state` (`code`, `state` as above, on every change),
`intercom.call` (see Intercom calls),
`door.opened` and `door.closed` (`unit`, `where`, `raw`; on a change of the
unit's door state, the first frame of a unit also sends
`outdoor_units.changed`) and `outdoor_units.changed` (also when a unit's
`video` changes); `door_unlock.*` and `doorbell.view_requested`
carry `unit` and `call_id` when they belong to a unit. The
`doorbell.view_requested` of a view frame (`*8*1#5#…`) also carries `shows`:
what the display shows, as the agent resolved that frame (the camera archive,
then the outdoor units): `"unit"` with `shows_unit`, the unit id, `"camera"`,
or `"unknown"`. `doorbell.media.closed`
carries `kind` (`ring` for the close of the agent's ring leg or the bus end
frame `*8*3#1#…`, else `view`) and `call_id`, the live call that media
belongs to (the ring call, or the newest view), `null` when none is live.
`call.caller_identified` (`call_id`, `press_seq`, `unit`, `where`, `action_where`,
`attribution`, `raw`) names the ring call's unit: its caller frame
(`attribution: "caller_frame"`), else 1 s after the ring the default unit
(`"default_fallback"`, `raw: null`), whether the call still rings or was
answered before then. This event and `call.view_started` include the initial
media proof. If only that proof changes, `video.view_changed` carries
`call_id`, `press_seq` (0 for a view), `unit` and `media_unit_confirmed`;
this is not another caller or view start.

#### Length of a conversation

The station ends a conversation 60 s after the outdoor unit's last answer
frame. For a ring call that Home Assistant answered (`answered_by: "ha"`,
also a recording's or a quick reply's answer) the agent asks the unit for
another one with the station's own keep-alive frame `*8*67*<where>##`, sent
on the OpenWebNet command channel 51 s, 102 s and 120 s after the answer.
The station then ends the call itself 180 s after the answer; a hang-up ends
it at once, as before. `<where>` is the address of the call's caller frame.

A frame goes out only while the agent's ring leg is up, no hang-up runs and
the station's call state is `conversation`. No frame goes to a call that
still rings, to one the display, the app or the answering machine answered,
to an intercom call, to a call whose unit no caller frame named (the default
unit stands in for it), or to another address than the first frame of the
call went to. Such a call ends after 60 s as before. Each call of
`GET /api/v1/calls` counts its frames in `keepalives` and
`keepalive_errors`.

### Intercom calls

A call between indoor units (the station's **Intercom** page, or another
indoor unit calling the station) is no door call: it has audio on the bus
only, the agent has no media of it, and it creates no ring, no ring preview,
no view, no snapshot and no entry in `calls`. The agent follows one intercom
call at a time and sends the event `intercom.call` on every change:

```json
{"phase": "ringing", "direction": "incoming", "kind": "internal", "requested_kind": null, "peer": "12",
 "call_seq": 3, "intercom_call_id": "a1b2c3d4-3", "answered": false, "update": true}
```

- `phase`: `ringing` (the call was placed and nobody answered yet),
  `answered`, `ended`. An `ended` event also carries `reason`: `end_frame`
  (the bus end frame), `station_idle` (the station's call state went back to
  `idle`) or `timeout` (neither came: 90 s while ringing, 30 min once
  answered).
- `direction`: `incoming` (another unit calls this station) or `outgoing`
  (this station calls).
- `kind`: what the bus did: `internal` (one indoor unit of the same
  apartment), `external` (another apartment, through an apartment
  interface), `general` (every indoor unit), `pager`; `null` for an outgoing
  call whose start frame the agent did not see.
- `requested_kind`: `external` when the call was placed as an external call
  and ran as an internal one, else `null`. bt_vct keeps kind `7` only when an
  active apartment interface takes the call within 220 ms; otherwise it
  places it as an ordinary internal call, and the answer and end frames of
  that call say kind `6`. The answer turns `kind` into `internal` and sets
  `requested_kind`. An unanswered call keeps `kind: "external"`: the calling
  station sees no kind-`6` frame before an answer.
- `peer`: the where of the other indoor unit (`1N` is indoor unit `N`; a
  unit on the public riser, an external intercom, is `1N#2`, as the station's
  archive names it, and the `#2` is kept), `null` while it is not known. An incoming call starts with `null` and gets
  its caller up to 10 s later; an outgoing general or pager call has `null`
  until a unit answers. An event with the same `phase` and the peer filled
  in follows then (`update: true`); the same content is never sent twice.
- `call_seq`: counts the intercom calls since the agent started; all events
  of one call carry the same number.
- `intercom_call_id`: the agent's boot ID and this intercom sequence. It is
  unchanged on peer/phase updates and is not an ID in the door call table.
- `answered`: whether the call was answered, also in its `ended` event: an
  `ended` call with `answered: false` was missed or not taken.
- `update`: `false` for the event of a new `phase`, `true` when the phase is
  the one already reported and only `peer` or `kind` were filled in or
  changed.

`intercom` of `GET /api/v1/calls` has the same fields without `update`, plus
`reason` (`null` while the call is live) and `age_ms` since the call started.

What the agent reads (bt_vct call kinds `6` internal and general, `7`
external, `14` pager, media type `2`; the home call of the app is kind `15`
and no intercom call):

| Frame or state | Meaning |
| --- | --- |
| `*8*1#<kind>#2#<placeholder>*<own>##` on `OPEN` | incoming call; target `4` instead of the own where: general or pager call |
| `*8*9#<kind>#2*<caller>##` | the caller of the incoming call (`<caller>` with its `#2` for a unit on the public riser) |
| `*8*1#<kind>#2#<own>*<target>##` on `aswm` | the display starts an outgoing call (target `4`: general or pager) |
| `*8*1#<kind>#2#<own>*<own>##` | a call between two stations at the same address, see below: on `aswm` with call state `5` this station calls (`peer` the own where), on `OPEN` the other station calls this one |
| call state `5` (`calling`) | an outgoing call waits for its answer; without the display's frame it starts the call with `kind` and `peer` `null` |
| call state `1` or `2` | an incoming call rings at this station (read only at the own where `125`, see below) |
| `*8*2#<kind>#<mt>*<where>##` | answered by the expected peer; for an outgoing general or pager call, the first matching responder becomes the peer. State `5` alone does not identify a responder. A matching kind `6` answer to an external call means it runs as an internal call |
| call state `6` | an incoming call was answered at this station; for an outgoing call it is no answer (the calling station also reports `6` when its user hangs up before an answer) |
| `*8*3#<kind>#<mt>*4<own>##`, or call state `0` after another state | ended (kind `6` in a call that started as `external`: as for the answer) |

The station's multicast has two channels: `OPEN`, which the agent reads for
everything, and `aswm` (what bt_answering_machine is sent). From `aswm` the
agent takes only the display's start frame of an outgoing intercom call, in
exactly the form above, with the station's own where (from `conf.xml`) in
front and another where as target; every other `aswm` frame is dropped,
except at the own where `125` and for a call to the same address.
A station at address `25` has the own where `125`, the placeholder of an
incoming internal, external or general call: there a start frame with `125`
in front and another target can also be the station's outgoing call, so
the agent waits for the call state. State `5` may identify an outgoing
call to that target. States `1` or `2` confirm an incoming call only for
an eligible destination observed on `OPEN`, never another station's unicast.
A frame waits for the state for up to 5 s. An `aswm` echo does not extend
the incoming `OPEN` window. Without a fresh start frame, state `5` starts
the call with `kind` and `peer` `null`.
Incoming starts require the stock placeholder (`125` for kinds `6` and
`7`, `21` for pager) and the exact local where, or target `4` for a general
call or pager. Without a known local where only the latter can be identified.
Two stations at one address (several stations at one address all ring for
the door) call each other with `*8*1#6#2#<own>*<own>##`, which names no
direction. The calling station has it on `aswm` only, then call state `5`:
the frame waits for the state as at `125`, and the call is outgoing with
`peer` the own where. The called station has it on `aswm`, call state `1`
and the same frame on `OPEN`: incoming, its caller follows in `*8*9`. In the
outgoing call the answer frame `*8*2#6#2*<own>##` is the other station's
answer; both sides end with `*8*3#6#2*4<own>##` or call state `0`, and the
hang-up sends that frame on either side.
`*8*80#6#2*<own>##` and `*8*3#6#2*4<own>##` also go with every app and Home
Assistant call: without a live intercom call they mean nothing. An answer
frame of an incoming call can also be another unit at the same address
answering; the end frame follows it at once then.

### `POST /api/v1/intercom/actions/call`

Authentication: normal API token. For one unit, send
`{"kind": "internal", "address": "18"}` or `{"kind": "external", "address": "18#2"}`.
The kind and exact address must still match in the archive when the station is
ready to dial. Home Assistant's individual Call buttons require
`intercom_calls.call_peer_kind: true` and never retry with an untyped address.
Older agents cannot dial this form: it has no legacy `peer` field.

Direct clients may still send `{"peer": "18"}` or `{"peer": "18#2"}` to let
the current archive select the kind. For every unit, use `{"kind": "general"}`
or `{"kind": "pager"}` alone.

The station calls one of its intercom units, as its display's **Intercom**
page does: the agent sends `*8*1#<kind>#2#<own where>*<peer>##` on the
OpenWebNet command port, kind `6` for an internal unit and `7` for an
external one (the station's display chooses the kind the same way, by the
unit's class only). The station takes it like the display's own frame
(it goes to `aswm` as well), reports call state `5` and the unit rings;
unanswered, the station ends the call after about 30 s. Talking happens at
the station: the agent has no media of an intercom call. The call is followed
like any other (`intercom.call` with `direction: "outgoing"`, the kind sent,
`peer` the requested unit).

`peer` is the where of an indoor unit exactly as the station's `archive.xml`
lists it as an internal intercom unit (class `10052`, dev `1`) or an external
one (class `10053`, dev `1`): `1N` is unit `N`; an external unit created on
the display is on the public riser, `1N#2`, one written by the app may lack
the `#2` and is `1N` then. The `#2` is sent as it is. An internal and an
external unit can share `N`: `18` and `18#2` are two units. When the archive
lists the same where in both classes the agent refuses instead of guessing
(`ambiguous_peer`). The own where is the station's from `conf.xml`
(communication dev and address, `11` for dev 1, address 1). It is a peer
too when the archive lists an intercom unit there: another station at the
same address (several stations at one address all ring for the door). The
display calls it with `*8*1#6#2#<own where>*<own where>##`, and so does the
agent; without such an archive entry the own where is `unknown_peer`.
Before sending, the agent asks the station for its call state (`*#8**35##`).

`{"kind": "general"}` makes the general call: `*8*1#6#2#<own where>*4##`,
the frame the display sends for its general intercom item (archive class
`10052` with where `4`, or dev `4`), and bt_vct rings every internal unit.
`{"kind": "pager"}` makes the pager call: `*8*1#14#2#<own where>*4##`, the
frame of the display's pager (`VideoDoorEntryDevice::pagerCall`, archive
class `10059`). Each is offered only when the station's archive has its
item, as on the display. The first unit that answers talks with the
station; the call is followed as `kind: "general"` or `"pager"` with `peer`
`null` until a unit answers. The firmware has no external general call and
no external pager: both always reach the units of the own riser, so there
is no such request.

An external call needs an active apartment interface in the installation:
without one that takes it within 220 ms, the station places the call as an
internal one to the same where; the request still answers `kind: "external"`, and the
events report the call as it ran once it is answered (`kind: "internal"`,
`requested_kind: "external"`, see Intercom calls).

```json
{"ok": true, "kind": "external", "peer": "18#2"}
```

`kind` is the call sent, `internal`, `external`, `general` or `pager`;
`peer` is `null` for the general call and the pager.

Errors:

| Status | `error` | When |
| --- | --- | --- |
| 400 | `invalid_peer` | the individual address is not a string of the form `1` followed by one or two digits and optionally `#2`, or no target was supplied |
| 404 | `unknown_peer` | the archive has no internal or external intercom unit at exactly `peer` (also for the station's own where) |
| 400 | `invalid_kind` | the kind is unknown or the request mixes target forms |
| 409 | `peer_kind_mismatch` | the exact address now has a different kind from the requested one |
| 404 | `not_configured` | the archive has no general intercom item (`general`) or no pager (`pager`) |
| 409 | `ambiguous_peer` | the archive lists `peer` both as an internal and as an external intercom unit |
| 409 | `peer_inventory_incomplete` | an individual peer's kind cannot be verified because the inventory is partial, exceeds 128 rows, or an intercom row has no usable address |
| 409 | `station_busy` | a ring, a view, an intercom call or the agent's media is live, the station's call state is not `0` (`idle`), or a call of this route went out less than 5 s ago (before the station reports it) |
| 503 | `own_where_unknown` | `conf.xml` has no own where of the station |
| 503 | `station_state_unknown` | the station did not answer the call state query |
| 502 | `command_refused` | the station answered the command with `*#*0##` |
| 502 | bus error, e.g. `openwebnet_command_timeout` | the command did not reach the station |

### `POST /api/v1/intercom/actions/hangup`

The card uses a separate, authenticated route:
`POST /api/v1/intercom/calls/{intercom_call_id}/actions/hangup` with `{}`,
when `intercom_calls.hangup_instance` is true. Keep the ID of the
displayed event. A replacement call, even to the same peer, is never
substituted. A mismatched ID or revocation before the bus write is
refused with `409 call_not_current`; an ended call is not a target.
The station button keeps the unqualified action below.

Authentication: normal API token. Body: `{}`.

The station ends its live intercom call, as its display does: the agent
sends `*8*3#<kind>#2*4<own where>##` on the OpenWebNet command port, with the
kind the call started with (`7` external, `14` pager, else `6`) and the
station's own where from `conf.xml`. On a ringing call the station
answers `*7*55*##` and goes to call state `0`, and the other unit stops
ringing; the agent reports the end with `intercom.call` as for any other end
(`reason: "station_idle"` or `"end_frame"`), not from the request. A door
ring or a view is never ended through this route.

An external call that ran as an internal one (`requested_kind:
"external"`) is ended with kind `7` as well, the frame the station's display
sends for it: the calling station ends the call at once, while the other
unit, which rings an internal call, may ring on until its own timeout
(about 30 s) when the call was not answered yet, exactly as after a hang-up
at the display.

```json
{"ok": true, "kind": "internal"}
```

`kind` is the kind the call started with, the one sent (`null` for a call
the station placed without the display's frame).

Errors:

| Status | `error` | When |
| --- | --- | --- |
| 409 | `no_intercom_call` | the agent follows no live intercom call (none, or it ended) |
| 409 | `station_busy` | a door ring or a view is live |
| 503 | `own_where_unknown` | `conf.xml` has no own where of the station |
| 502 | `openwebnet_busy` | another bus request is running or waiting; this hang-up was neither sent nor queued |
| 502 | `command_refused` | the station answered the command with `*#*0##` |
| 502 | bus error, e.g. `openwebnet_command_timeout` | the command did not reach the station |

### `GET /api/v1/calls/home`

Authentication: normal API token.

Side effects: none.

Alias for Home Call status.

### `GET /api/v1/calls/home/status`

Authentication: normal API token.

Side effects: none.

Returns local Home Call status.

### `POST /api/v1/calls/home/actions/start`

Authentication: normal API token.

Side effects: starts a local Home Call.

Request fields:

```json
{"duration_seconds": 60}
```

`duration_seconds` is optional. If omitted, the agent uses its default call
duration behavior.

### `POST /api/v1/calls/home/actions/stop`

Authentication: normal API token.

Side effects: stops the local Home Call.

## Device User and Routing

### `GET` and `POST /api/v1/maintenance/wlan-filter`

GET reports `supported`, `profile`, `enabled` (stored selection), `active`
(registered WLAN hook) and `reason` (off, active, not_applied or not_supported).
The filter is disabled by default. POST requires `confirm: set_wlan_filter`
and a boolean `enabled`. Only enabling requires `module`, the Base64-encoded
zlib-compressed module for the reported profile. A matching monitor, firmware,
kernel release, configuration SHA-256 and module SHA-256 are required.
No arbitrary path, module options or alternate hashes are accepted.
Disabling unloads the filter and deletes its local copy. No reboot is required.
An invalid request returns 400, an unsupported or failed change 409.

### `GET` and `POST /api/v1/maintenance/display-channel`

Advertised by `maintenance.display_channel`. POST requires
`{"confirm":"set_display_channel","enabled":true}` (or `false` to restore).
Both return `ok`, `supported`, `enabled`, `changed`, `state` and `reason`.
`enabled` is the stored choice; `active` and `off` require a matching running
service. `unconfirmed` means the current executable was not confirmed.
`skipped` carries a reason: `not_supported`, `anchor_mismatch` or `not_applied`.
The device-user report exposes these as `display_channel_state` and
`display_channel_reason`. Rejected writes return 409 with `error` instead of
`reason`; a busy maintenance job returns 409 `maintenance_busy`.
Invalid confirmation or boolean returns 400. Only a changed setting needs a
separate idle-only station reboot. No user account or forwarding change is required.

### `GET /api/v1/device-user`

Authentication: normal API token.

Side effects: none.

Returns non-sensitive Flexisip device-user and routing status. Important fields:

- `supported`
- `domain_present`
- `homeassistant_user_present`
- `accounts_homeassistant_present`
- `route_int_homeassistant_present`
- `route_ext_homeassistant_present`
- `smartphone_ring_ha_supported`: the station has a recognized local
  smartphone route with separate TLS forwarding for its phone aliases.
- `smartphone_ring_ha`: that route includes the managed local HA recipient.
- `route_conf_homeassistant_present`
- `route_conf_is_symlink`
- `writable_files_present`
- `media_identity_available`
- `routes_consistent`
- `device_routing_supported`, `device_routing_applied`, `device_routing_current`
- `device_routing_state`
- `device_routing_error`

The endpoint must derive the local SIP/domain state from device files. It must
not hardcode device-specific SIP domains or account ids.

An active route must use the recognized internal or external route symlink.
Otherwise the status reports `supported: false` and `routes_consistent: false`,
with `error` `foreign_active_route` for a regular active-route file (another
tool replaced the link) and `unsupported_active_route` for an unrecognized link
or a route that cannot be read; ensure refuses with the same `detail`. Internal readiness
requires the HA destination in the active route. The external route is
phone-only unless the local HA recipient was explicitly enabled. The
forwarding mode reported by the station remains `smartphone` in both cases.

### `POST /api/v1/maintenance/device-user/actions/ensure-homeassistant`

Authentication: maintenance.

Side effects: applies media routing setup and creates or repairs the dedicated
Home Assistant media user.

Request fields:

```json
{
  "confirm": "ensure_homeassistant_user",
  "account_label": "Home Assistant"
}
```

`account_label` is optional.

Optional boolean `smartphone_ring_ha`: `true` adds the dedicated local SIP
account to the existing external route's `alluser` destinations; `false`
removes the managed addition. Omit it to preserve the choice during repair.
It does not change the selected forwarding mode, send the routes file to
the cloud, or edit the phone alias's upstream destination. An unrecognized
phone route cannot be opted in (`409 unsupported_smartphone_route`).
Restore and removal also remove the managed addition. Updating an active
external route requests a registrar reread, not a restart or cache flush.
The reread goes to the registrar's worker process, found in the process list
(the registrar program whose parent is the registrar program too): the
station's registrar cannot write its pid file. Without exactly one such
worker the route is put back and the request is answered `500`
`device_user_update_failed` with detail `smartphone_route_reload_failed`.
After opt-out, the stock registrar may still fork an INVITE to its cached
local destination until that record expires. Its presence in the cache
does not authorize the agent to accept calls in Smartphone mode.

Unrecognized active routing is rejected before modifying routing binaries or SIP
files. Applying the binary patch requires a complete known firmware hash, not
only matching file ranges. These checks do not authorize replacing
third-party routing files with stock configuration.

The routing patch is made from the station's original program and laid over
it (see [Station file patches](#station-file-patches)); restore takes it off.
On firmware 1.7.19 and 2.0.2 the program also reads as patched when the whole
file on the station is exactly this agent's patched build. Ensure then lays
nothing over; restore cannot take that file back and fails with `500`
`device_routing_restore_failed`, detail `routing_restore_failed`.

When the media user cannot be set up after the routing patch was laid over by
this request, the patch is taken off again before the error is returned.

`device_routing_applied` describes the program file in place.
`device_routing_current` is true if the running program is that file, false if
a program started before the patch was laid over or taken off still runs, or
null if no instance could be identified. A false value calls for a station
reboot, not a second setup request.

The label is then written by `qml_patch.sh media-user-label-apply` (not on a
Qt 5 display), as a QML write job: the request stays open, other maintenance
requests get `409 maintenance_busy`, and the agent keeps serving everything
else. A script that fails, or reports `"ok":false`, is answered `500` with
`media_user_label_setup_failed`. A script still running after the 30-second
QML write deadline gets `SIGTERM` for its process group and the same 15
seconds for its rollback trap before `SIGKILL`; the request is answered once
the script has ended, with `504`:

```json
{"ok": false, "error": "media_user_label_timeout", "rolled_back": true}
```

`rolled_back` has the meaning it has for `qml_patch_timeout`: `true` only for
exit status 130, the display files as before. The media user
and the routing set up by this request stay; a repeated ensure writes the
label. Agent shutdown during the label write sends the `SIGTERM` once and
waits up to the 15 seconds; the request is closed without an answer.

### `POST /api/v1/maintenance/device-user/actions/restore-homeassistant-setup`

Authentication: maintenance.

Side effects: takes the media-user label, the managed smartphone addition
and the routing patch off. The Home Assistant media user stays.

The label is put back first, by `qml_patch.sh media-user-label-restore`. When
that script fails, or exits zero and reports `"ok":false` (a display restart
that failed, after which it put the labelled files back), the agent answers
`500` with `media_user_label_restore_failed` and leaves the media user and the
routing as they are. A script that prints no JSON counts by its exit status.
The script runs as the same QML write job as the label write of ensure: past
30 seconds it is answered `504` with `media_user_label_timeout` as described
there, and the media user and the routing are left as they are.

Request fields:

```json
{"confirm": "restore_ha_user_setup"}
```

## Maintenance Auth and Bootstrap Config

### `GET /api/v1/maintenance/auth`

Authentication: API token or maintenance token; also readable during API noAuth
bootstrap. Reading does not authorize configuration changes.

Side effects: none.

Returns auth/bootstrap configuration without token values. Important fields:

- `noAuth` / `no_auth`
- `api_token_configured`
- `api_token_fingerprint`
- `maintenance_token_configured`
- `maintenance_token_fingerprint` (empty without maintenance authorization)
- `maintenance_enabled`
- `maintenance_no_auth_allowed`
- feature enabled flags, for example `video_enabled`, `events_enabled`,
  `display_bridge_enabled`, `firewall_enabled`, and `ipv6_firewall_enabled`

### `POST /api/v1/maintenance/auth`

Authentication: the existing maintenance token, even if maintenance actions are
disabled. A normal API token is insufficient. Token-free bootstrap requires
`api.noAuth`, `maintenance.enabled`, and `maintenance.allowNoAuth` together.

Side effects: writes local agent config.

Common request fields:

```json
{
  "setupComplete": true,
  "noAuth": false,
  "apiToken": "not-returned-by-status-endpoints",
  "maintenanceToken": "not-returned-by-status-endpoints",
  "maintenanceEnabled": true,
  "maintenanceNoAuthAllowed": false,
  "listenHost": "127.0.0.1",
  "apiPort": 8091,
  "uiPort": 8090,
  "allowLan": false,
  "videoEnabled": true,
  "displayBridgeEnabled": true,
  "eventsEnabled": true,
  "memosEnabled": true,
  "videoMessagesEnabled": true,
  "systemMetricsEnabled": true,
  "mdnsEnabled": true,
  "firewallEnabled": true,
  "ipv6FirewallEnabled": true,
  "stairLightDefaultAddress": "11"
}
```

`stairLightDefaultAddress` replaces the configured address when it is given;
`""` clears it, so the stair light is at the station's own address again.
When its entry is set up with the agent reachable (also after every options
save), Home Assistant sends it if it differs from the entry's: the address of
**Stair light address** Manual, or `""` for Automatic.

Validation examples:

- `invalid_api_port`
- `invalid_ui_port`
- `invalid_stair_light_address`
- `invalid_activation_address`
- `lan_binding_requires_allow_lan`
- `api_token_required`
- `maintenance_token_required`

## Maintenance Actions

Execution is hybrid; **not every operation is off the HTTP loop yet**.
QML status/patch, GUI reload, the read-only device-user
status script, SSH probe/start/stop and SSH-before-reboot/removal share one
asynchronous job slot. Connections stay open until the existing response
boundary; no new job ID, queue or early-success response is introduced.

While that slot is occupied, authorized maintenance POSTs and competing QML or
device-user status reads return `409` with `error: maintenance_busy`. An enabled,
authorized SSH GET instead waits in an existing bounded input slot, without a
new busy status or execution deadline. The 500ms receive deadline (longer for
[update files](#agent-self-update)) applies to incomplete input, not a
complete deferred SSH request. Unauthorized and disabled
SSH requests are not deferred. Retrying a busy request must wait for completion.

QML status and standalone GUI reload retain a 10-second script deadline (the
reload is not killed at it, see below); QML
writes retain 30 seconds for a failed start, rollback and restart of the previous
GUI. Their failed execution, timeout and overflowing 4096-byte output retain
the existing `502` responses, with one exception: a QML write (apply,
apply-core, restore-core, restore) past its 30 seconds gets `SIGTERM` for its
process group first, not `SIGKILL`. A QML write whose output overflows gets the
same `SIGTERM` and grace period, and is then answered `502` with
`state: script_failed`. A write that ended by itself is answered with its own
result even when the agent reaps it only on the deadline tick. The script's trap then lays the
display files from before over again and restarts the display when the write
had restarted it. The agent gives it 15 seconds for that and sends `SIGKILL`
only after them. The request stays open until the script has really
ended and is then answered with `504`:

```json
{"ok": false, "available": true, "error": "qml_patch_timeout", "rolled_back": true}
```

`rolled_back` is `true` only when the script exited with status 130: it
stopped on the signal before it laid anything over, or with the display files
and the start script from before laid over again. The script exits 131 when
the signal came after the write had been laid over and the display restarted,
or when the files from before could not be laid over again. `false` means
such a 131 or a script that had to be killed;
`GET /api/v1/maintenance/qml-patch` then says what the device has.
Graceful agent shutdown during a QML write sends that `SIGTERM` once, as the
first step of its clean-up, and waits up to the same 15 seconds before
`SIGKILL` at the end of it; that request is closed without an answer. The init
script's own stop sends `SIGKILL` to the agent after 20 seconds (200 waits
of 100 ms), so that grace ends first; the script, in
a process group of its own, has its signal by then and still finishes its
rollback. A write cut off even so is finished at the next agent start.

After its start the agent runs `qml_patch.sh recover` once when QML maintenance
is enabled and the script exists, as soon as the station is quiet (see
[Quiet station](#quiet-station)): a job without a client, with the QML write
deadline and grace period. A write that changes the display leaves a note in
`$TMPDIR` (default `/tmp`, RAM on the device) until it has ended; when the write it names is no
longer running, `recover` restarts the display (on firmware 3.0.x after laying
the working copy over again) and removes the note. Whatever a write laid over
is whole, so nothing else is left to finish. Nothing reads the job's answer:
on firmware 1.7.19 and 2.0.2 the script prints only
`{"ok":true,"available":true}` and computes no status; on 3.0.6 it prints the
full status, because the status read there also takes up a waiting display
restart. Meanwhile other maintenance requests get `409 maintenance_busy`, like
during any other job. The device-user label writes (ensure, restore) are QML
write jobs with the same deadline and grace period. A `SIGTERM` during the
display restart of `recover` repeats the restart once on firmware 1.7.19 and
2.0.2 and exits 131. Device-user status alone also has a 10-second
deadline and a 4096-byte bounded-prefix capture; script failure retains HTTP 200
with unavailable/unknown label status. SSH start and stop have a 60-second
deadline and SSH status a 15-second one; at the deadline the process group is
killed with `SIGKILL`; an action then fails like a failed command and a
status reads the factory dropbear as unknown (`factory_running: null`), so a hanging script no longer holds maintenance. They discard output.

Device-user native routing/user mutations are **synchronous**: they run inside
the request. Label apply/restore is not: it is a QML write job with an
8192-byte bounded-prefix capture, the 30-second deadline and the 15-second
grace period. The agent keeps serving other requests while the script runs; a
script still running at the deadline gets `SIGTERM` for its rollback and the
request is answered `504` with `media_user_label_timeout` (see the device-user
actions). A client timeout or disconnect does not abort or replay a physical
write.

Only after the write phase finishes does device-user start its asynchronous
read-only status phase. Ensure requires successful label-script exit and JSON
`ok:true`; restore requires a successful exit and, when the script prints
JSON, `ok:true`. Native codec file mutation also remains synchronous; only its
reboot tail uses jobs. Shutdown cancels an active asynchronous job without
invoking its completion or advancing another phase. A QML write job, label
writes included, gets `SIGTERM` and its grace period at its deadline and at
shutdown (see above); one that is killed even so leaves its note, and the
next agent start restarts the display.

All endpoints in this section require maintenance authorization. Mutating
endpoints require exact confirmation tokens so accidental browser/script calls
do not perform device writes.

### Station File Patches

The agent never writes the station's root file system. Every change it makes to one
(door level hook, audio codec, camera settings and media program, firewall
scripts, call routing program, display pages, the display start script, the
portal program's start, the Classe 100X pages) is kept as a
patch in the agent's folder (`/home/bticino/cfg/extra/c300x-native-agent/overlay/`,
data partition) and laid over the original by a bind mount from a tmpfs,
read-only like the root it covers. Of a file the station has, the patch keeps
only its changes to the original; the patched file is built from the original
whenever it is laid over, so no copy of a station file goes to the data
partition. A file the station has not is one of the agent's own pages, of the
same name below its `qml/` folder; the patch keeps nothing of it and reads it
from there (the Classe 100X pages lie in `qml/.c100x-<generation>/`). A display
patch whose page the agent has replaced since, with an agent update, stays off
until the display patch is written again; if the display does not start with
a new page, the original pages come back. A change lays its patch over at once, except the Classe 100X pages, which wait
for the next start. The start script (`c300x-agent-native --overlay boot`)
lays every kept patch over again at each start, before the station's own
programs start. A patch whose original is not the file it was made for stays
off. A change that gives a file its original content takes its patch off. A
program that had the file open keeps the content it opened until it restarts.
The originals stay untouched on the read-only root: without the agent's start
script the station starts as delivered.

Portal program (Classe 300X; the Classe 100X has none): the files of the
station's portal program `/home/bticino/bin/bt_mhportal` are written again
every few minutes, mostly with the content they already have. At each start the agent writes
`c300x-unchanged-save.so` into its folder when it differs and lays a start
script over the program, which starts the original under the same name with
that library preloaded (`c300x-agent-native --portal-saves start` does the
same by hand). The library leaves out a save whose content the file already
has; every other save is made as before. It takes effect when the station
starts the program again, at the latest at its next start.

Boot guard: each start with patches is counted, and the count is cleared once
the display program has run for three minutes without a restart. After three
starts in a row that never got that far, the station starts without the
patches and keeps them off: `patches_held` in
[diagnostics](#get-apiv1diagnostics) is true, and every change that would lay
a patch over fails (`detail` `overlay_held` for the audio codec and the
routing, `camera_quality_overlay_held`, `chip_lever` `write_failed`). The
agent still adds its firewall rules at its start. `POST
/api/v1/maintenance/reboot` with `"retry_patches": true` lifts the hold for
the next start; a start that fails again holds them off again.

Patches an earlier agent wrote into the root file system, with the originals
under `/home/bticino/cfg/extra/c300x-device-file-backups/original` (or
`c100x-display`), are taken over at a start of the station, before its own
programs run (they keep the patched files open): the patched content becomes a
kept patch, the original goes back to the root and the folder of originals is
removed. The Qt 4 display library (swipe threshold) only goes back to its
original and keeps no patch: the start script of the Display patch sets the
threshold, laid over when Home Assistant applies the Display patch again after
the update. What could not be taken over is tried again at the next start. Only
`legacy-mqtt/` stays under that folder; without it the folder goes too. After
an update the agent starts the station once for this by itself, as soon as the
station is quiet (with `maintenance.reboot.enabled`; see
[Quiet station](#quiet-station)). The reboot that activates the C100X display
waits for the same; a takeover that fails at that start does not
start it again. Until the takeover `agent.takeover_pending` in the
[capabilities](#get-apiv1capabilities) is true and every change that would lay
a patch over fails (`overlay_takeover_pending`): the root does not hold the
originals yet.

### SSH

`GET /api/v1/maintenance/ssh`

Returns SSH service status:

```json
{"ok": true, "enabled": true, "running": true, "state": "running",
 "listening": true, "factory_running": true, "manager": null}
```

- `factory_running`: the factory dropbear runs (pidfile `/var/run/dropbear.pid`,
  executable `/usr/sbin/dropbear`, as the stock init script starts it on
  1.7.19, 2.0.2, 3.0.6 and the C100X 1.5.8); `null` when the probe failed or
  timed out.
- `listening`: a TCP or TCP6 socket listens on port 22 (`/proc/net/tcp`,
  `/proc/net/tcp6`).
- `manager`: a third-party service that keeps SSH running on its own, found by
  its init script: `c300x-ssh` (own dropbear and pidfile), `c100x-ssh` (own
  dropbear; the factory init script is disabled with `NO_START=1`) or
  `bt_service_watchdog` (restarts the factory dropbear every 60 s). `unknown`
  when port 22 listens without the factory dropbear and without a known tool;
  `null` otherwise.
- `state`: `managed_externally` when port 22 listens and either a manager is
  installed or the factory dropbear is not the listener; `running` when port 22
  listens or the factory dropbear runs; `stopped` otherwise. `running` and
  `enabled` are true unless the state is `stopped`.

`POST /api/v1/maintenance/ssh`

Starts or stops SSH through a boolean request:

```json
{"enabled": true}
```

`POST /api/v1/maintenance/ssh/actions/start`

```json
{"confirm": "start_ssh"}
```

`POST /api/v1/maintenance/ssh/actions/stop`

```json
{"confirm": "stop_ssh"}
```

While port 22 listens and a known manager is installed, the three SSH writes
start and stop nothing and answer `409`
`{"ok":false,"error":"ssh_managed_externally","manager":"c300x-ssh"}`. The
factory init script only ever stops the dropbear of the factory pidfile, so a
foreign dropbear is never stopped.

### Reboot, Agent, GUI

`POST /api/v1/maintenance/reboot`

```json
{"confirm": "reboot"}
```

Schedules a device reboot. With `"retry_patches": true` it first lifts the
boot guard's hold on the agent's patches for the next start (see
[Station file patches](#station-file-patches)); when that fails it answers
`500` with `patches_release_failed` and schedules nothing. With
`"only_if_idle": true` it reboots only a quiet station (see
[Quiet station](#quiet-station)) and otherwise answers `409` with
`{"ok":false,"error":"station_busy"}` and schedules nothing; the request can be
sent again later. Without it the reboot goes ahead whatever runs.

`POST /api/v1/maintenance/agent/actions/remove`

```json
{"confirm": "remove_agent"}
```

Starts SSH and schedules `remove_agent.sh`. The script stops the agent, takes
the managed Home Assistant addition out of the smartphone route
(`c300x-agent-native --remove-smartphone-route`), gives the legacy MQTT bridge
its execute bits back, deletes the start link, the start script, the agent
folder and `/home/bticino/cfg/extra/c300x-device-file-backups`, and reboots
the station, which then starts without the agent's patches. A failure before
the start link is gone leaves the agent installed and starts it again; so do
originals of an earlier agent that were not taken over yet (reboot the
station first).

`POST /api/v1/maintenance/agent/actions/restart`

```json
{"confirm": "restart_agent"}
```

Restarts the native agent. With `"only_if_idle": true` it restarts only while
the station is quiet (see [Quiet station](#quiet-station)) and otherwise
answers `409` with `{"ok":false,"error":"station_busy"}`.

#### Quiet station

Every restart the agent starts by itself, and the reboot and agent restart
with `"only_if_idle": true`, wait for one verdict. The station is quiet when:

- the bus frames are heard (the agent's multicast listener joined), and the
  station's call state (`*#8**35*<state>*0*0##`) is known: the station sends
  it on every change, and the agent asks for it (`*#8**35##`) once after its
  start, again every 30 seconds while no answer came. The question waits for
  nothing: the station sends its answer on the bus events too, where the
  agent takes it. Until then the verdict
  is `call_state_unknown`, so a call that began before the agent started is
  never cut off;
- the call state is `0` (`idle`) and no call start frame (`*8*1#...`,
  `*8*2#...`) is open: its end frame (`*8*3#...`) closes it, and it counts as
  open for at most ten minutes (`call_active` otherwise);
- no call frame (`*8*<what>#...` other than locks and lights, 19 to 22) and
  no change of the call state came in the last two minutes (`call_recent`);
- no ring, view, intercom call, agent media or RTSP client, no announcement,
  no microphone capture and no maintenance job of the agent runs
  (`station_busy`).

The automatic restarts are: the station reboot that takes over the patches of
an earlier agent after an update, the reboot that activates or restores the
C100X display pages, and the display restart of `qml_patch.sh recover` after
the agent's start.

`POST /api/v1/maintenance/gui/actions/reload`

```json
{"confirm": "reload_gui"}
```

Reloads the C300X graphical interface. Failures are answered `502` with
`{"ok": false, "error": "reload_failed"}` (`reload_script_missing` without the
script). A reload past its 10 seconds gets `SIGTERM` for its process group and
the 15-second grace period of a QML write, not `SIGKILL` at once: the signal
can fall between the stop and the start of the GUI, so the script repeats the
restart once and exits 131. The request stays open until the script has ended
and is then answered with the same `502 reload_failed`, up to 25 seconds after
it was sent; `gui_running` of `GET /api/v1/maintenance/qml-patch` says whether
the display is up. Not offered on the C100X: its display
program cannot be restarted.

### C100X Display Activation

C100X only; the routes exist when the agent runs on a C100X and need the
maintenance token and the reboot permission (`404 maintenance_disabled`
otherwise).

`GET /api/v1/maintenance/c100x-display` returns `{"ok":true,"c100x_display":{...}}`
with `status_known`, `busy`, `phase` (`unknown`, `stock`, `installed`,
`prepared`, `trial`), `trial_switched`, `confirmed`, `generation`,
`available`, `last_result`, `last_error`, `reboot_pending`, `reboot_blocked`,
`activate`, `restore` and `alert_sound` (always false). The same
object is the `c100x_display` capability. `available` is the adapter next to
the agent, `generation` the installed one; `activate` is true for a stock
display and for confirmed pages of another adapter. After an agent update the
adapter is read again, and `busy` is true until that has ended.

`POST /api/v1/maintenance/c100x-display/actions/activate`

```json
{"confirm": "activate_c100x_display"}
```

`POST /api/v1/maintenance/c100x-display/actions/restore`

```json
{"confirm": "restore_c100x_display"}
```

Both answer `202` with `{"ok":true,"action":"...","scheduled":true}`. The agent
keeps the new state for the next start and reboots the station once it has been
idle;
`reboot_blocked` names what it waits for (`waiting_for_idle`, `call_active`,
`call_recent`, `station_busy`, `display_busy`, `starting`, `reboot_disabled`,
`call_state_unknown`). `call_state_unknown`, `call_active`, `call_recent` and
`station_busy` are the verdict of every automatic restart (see
[Quiet station](#quiet-station)); `station_busy` also covers the display job
itself. On top of it the reboot waits for the display's own report of a call
(`display_busy`), for the station to be up two minutes (`starting`) and for two
quiet minutes in a row (`waiting_for_idle`). The trial boot confirms the pages; otherwise the next
start brings back those from before. Restore of an already stock station answers `200` with
`"changed":false`. Errors: `409` `c100x_display_busy`,
`c100x_display_trial_pending` (activate); `503` `c100x_display_status_unknown`.
The pages reach the agent on `listen.uiPort` as it was at activation.

### Agent Self-Update

The self-update API stages files first, validates hashes, then applies them.
The agent accepts only known release-bundle paths. The staging area is
`/run/c300x-agent-update` in RAM; only the files that differ from the installed
ones are written to the data partition.

`GET /api/v1/maintenance/update/status`

Reads staged update state.

`POST /api/v1/maintenance/update/prepare`

```json
{
  "bundle_hash": "sha256:...",
  "agent_version": "2.4.0"
}
```

Creates or resets the staging area.

`POST /api/v1/maintenance/update/file`

```json
{
  "path": "device_agent/armhf/c300x-agent-native",
  "sha256": "hex-encoded-file-sha256",
  "mode": "0755",
  "offset": 0,
  "data": "base64-chunk",
  "final": false
}
```

Allowed staged paths:

- `device_agent/armhf/c300x-agent-native`
- `device_agent/scripts/qml_patch.sh`
- `device_agent/scripts/remove_agent.sh`
- `device_agent/scripts/bootstrap_firewall.sh`
- `device_agent/init/c300x-native-agent`
- `device_agent/bundle.json`
- staged QML files and QML JavaScript files copied by the release bundle

Once the headers of a request to this route have arrived and pass both of
its gates (API and maintenance authorization), each further part that arrives
extends its deadline to 1500 ms, up to 4 seconds after the connection was
accepted. Before that, and for a request that does not pass them, the normal
500 ms deadline applies. `offset` 0 starts the file over; after a lost answer
Home Assistant sends that file once more from there.

`POST /api/v1/maintenance/update/apply`

```json
{
  "bundle_hash": "sha256:...",
  "confirm": "update_agent"
}
```

Validates the staged manifest/hash, installs files, refreshes firewall state
when needed, and returns update status.

The staging area lies in RAM (`/run`). An authorized and confirmed apply
removes it whatever its outcome before it answers, and so does an upload
chunk that fails (`update_file_write_failed`, `update_file_hash_mismatch`):
each new attempt starts with `prepare`. Once the answer arrives,
`update/status` reports `"staged":false`.

Errors:

| Status | `error` | Meaning |
| --- | --- | --- |
| `400` | `maintenance_confirmation_required` | The body does not carry `"confirm": "update_agent"`. |
| `400` | `invalid_update_metadata` | `bundle_hash` is missing or does not start with `sha256:`. |
| `400` | `update_manifest_missing` | The staged `device_agent/bundle.json` is missing, empty or only line breaks, unreadable or 8 KiB or larger. |
| `400` | `update_bundle_hash_mismatch` | `bundle_hash` differs from the hash in the staged manifest. |
| `400` | `update_model_incompatible` | The staged manifest does not fit this station: a C100X-only package on another model, or a package on a C100X that does not declare itself C100X-compatible. |
| `403` | `maintenance_unauthorized` | Maintenance is disabled, or the maintenance token is missing or wrong. |
| `409` | `update_root_already_writable` | `/` was already writable before the update (by someone else, or left so by the agent and still busy); the agent refuses to install and leaves the mount as it is. |
| `500` | `update_root_readonly_failed` | The update could not make `/` read-only again after writing to it. |
| `500` | `update_apply_failed` | Validation or installation failed. |
| `500` | `update_restart_failed` | The new files are in place, but the agent could not schedule its restart; the old agent keeps running until the next start. |
| `500` | `out_of_memory` | The agent could not allocate the memory for the update. |
| `500` | `invalid_agent_dir` | The staging path of the manifest cannot be built from the configured agent directory. |

### Config Normalize

`POST /api/v1/maintenance/config/actions/normalize`

```json
{"confirm": "normalize_config"}
```

Rewrites the device config with the current schema and normalized values.

### MQTT

`GET /api/v1/maintenance/mqtt`

Reads native MQTT bridge state.

`POST /api/v1/maintenance/mqtt`

```json
{"enabled": true}
```

Enables or disables the native MQTT bridge. Optional config fields accepted by
the endpoint include `host`, `port`, `username`, `password`, `clientId`,
`client_id`, `commandHost`, `command_host`, `commandPort`, `command_port`,
`commandTopic`, `eventTopic`, `jsonEventTopic`, `statusTopic`,
`availabilityTopic`, `keepaliveSeconds`, `keepalive_seconds`,
`reconnectInitialSeconds`, `reconnect_initial_seconds`, `reconnectMaxSeconds`,
and `reconnect_max_seconds`.

Send commands with QoS 0 and retain disabled. The bridge ignores deliveries
marked as retained, including replays after reconnecting.

The endpoint must not vendor or execute third-party MQTT scripts.

`POST /api/v1/maintenance/mqtt/actions/migrate-legacy`

```json
{"confirm": "migrate_legacy_mqtt"}
```

Imports supported values from the legacy on-device MQTT setup into the native
bridge. It does not copy legacy scripts into this repository.

`GET /api/v1/maintenance/legacy-mqtt`

Reads legacy MQTT script state.

`POST /api/v1/maintenance/legacy-mqtt`

```json
{"enabled": false}
```

Enables or disables the legacy script path on the device. Off removes the
`S99TcpDump2Mqtt` start link, stops the bridge and clears the execute bits of
`/etc/tcpdump2mqtt/TcpDump2Mqtt`, so a watchdog that starts it again (such as
`/etc/init.d/bt_service_watchdog` of fquinto's MQTT extras, which also keeps
dropbear running and is left untouched) cannot run it, also after a reboot.
The previous mode is kept in
`/home/bticino/cfg/extra/c300x-device-file-backups/legacy-mqtt/bridge-mode`;
on puts exactly that mode back unless the bridge was made executable again in
the meantime, which then wins. Without that record (an agent installed again
after a removal) on makes the read bits of a bridge without execute bits its
execute bits. Removing the agent gives the bridge its recorded mode back the
same way before the record is deleted. A bridge that is a
symbolic link is not changed. Off changes the bridge before it removes the
start link and on changes it before it creates the link; when the link step
fails the bridge gets its previous mode back, and the request is answered
`500` with `legacy_mqtt_disable_failed` or `legacy_mqtt_enable_failed`. The
migration to the native bridge (`migrate-legacy`) disables it the same way.

Status fields added for this: `bridge_blocked` (the bridge is there and not
executable since that block) and `watchdog` (an installed
`/etc/init.d/bt_service_watchdog` runs the bridge).

### Firewall

`GET /api/v1/maintenance/firewall`

Reads the persistent IPv4 firewall patch state.

`POST /api/v1/maintenance/firewall/actions/apply`

```json
{"confirm": "apply_firewall"}
```

`POST /api/v1/maintenance/firewall/actions/restore`

```json
{"confirm": "restore_firewall"}
```

The IPv4 firewall endpoints manage one explicit block in
`/etc/network/if-pre-up.d/iptables`. They do not accept arbitrary iptables rules
or shell commands. Apply adds the block to the vendor's original script and
lays the result over it (see [Station file patches](#station-file-patches));
restore takes it off. When iptables refuses the new rules at once, apply lays
the previous script over again (IPv4 and IPv6 alike). Apply on a script whose
original (see [Station file patches](#station-file-patches)) already holds a
begin marker without its end answers `409 firewall_partial_patch` and changes
nothing; every other failure of apply or restore, also refused rules, answers
`502 firewall_action_failed`. The status, and the self test, read a script with
only one of the two marker lines (a begin without its end, or an end without a
begin) as `partial`. The station runs the script before the patches are laid over,
so the agent adds the rules of a kept block itself when it starts.

The SSH installation opens the ports before the agent runs, through
`bootstrap_firewall.sh <api port>` (`C300X_RTSP_PORT`, `C300X_VIDEO_ENABLED`).
The script calls `c300x-agent-native --firewall-bootstrap <boot script>
<api port> <rtsp port> <media 0|1>`, which runs the code of apply with those
three settings: the block depends on nothing else, so a later apply with the
same API port, RTSP port and media setting finds nothing to change. It prints
`changed_files=0` or `1`. Wrong arguments exit `2`, any other failure `1`,
also a missing boot script (`firewall: missing` on stderr; the installer
skips the bootstrap where the station has none).

### IPv6 Firewall

`GET /api/v1/maintenance/ipv6-firewall`

Reads the persistent IPv6 firewall patch state.

`POST /api/v1/maintenance/ipv6-firewall/actions/apply`

```json
{"confirm": "apply_ipv6_firewall"}
```

`POST /api/v1/maintenance/ipv6-firewall/actions/restore`

```json
{"confirm": "restore_ipv6_firewall"}
```

The IPv6 firewall block allows `ipv6-icmp` and the configured API TCP port as
destination and source port, using idempotent `ip6tables -C` checks before
inserting rules.

The capability `ipv6_firewall_hook` says whether the configured IPv6 firewall
start script exists on the station. Firmware 3.0.x has none
(`/etc/network/if-pre-up.d/iptables6`), so it reports `false` there and Home
Assistant does not offer the IPv6 firewall switch; apply would answer
`missing`.

### QML Patch

`GET /api/v1/maintenance/qml-patch`

Reads both optional Display patch state and required core media-hook state.
`home_buttons` names the home page button layout installed on the device:
`"stock"` (the stock layout), `"side_by_side"` (the fixed pair), or `null`
when the home page carries neither layout. On firmware 3.0.x it is also `null`
while the overlay is not active (`qt5_overlay` other than `active`): the
display then shows the vendor home page.

On firmware 3.0.x, `gui_restart` says whether a display restart is still
queued or running (`"pending"`) or not (`"idle"`). A write whose restart had
not ended when its wait on the station ended answers `200` with
`"gui_restart":"pending"`; that is not a failure, and `gui_running` and
`qt5_overlay` in that answer describe the moment of the answer. Read the
status until `gui_restart` is `"idle"` for the outcome. Home Assistant, the
SSH installer and the media-user label write handle it so; the label write
accepts a pending restart because the label is already written.

On firmware 3.0.x, `qt5_unsupported` names why the station's display program or
start script is not one the agent knows (`display_program_unknown`,
`display_resource_missing`, `display_file_unsupported`,
`display_wrapper_unknown`). The apply actions then change nothing and answer
`200` with `"ok":false,"error":"display_unsupported"` and the status fields; the
agent runs without the display pages. The field stays until an apply finds a
known display again.

On firmware 1.7.x and 2.0.x, `"start_script":"unknown"` says that the
station's display start script is not one the agent knows, while the pages are
installed. The script then stays as it is: the display restarts by a stop and
a new start, and the swipe threshold is not raised.

Every QML write builds the whole display patch in a staging folder in
`$TMPDIR` from the station's original files and the agent's sources, never
from the files in place, and lays it over in one step (see
[Station file patches](#station-file-patches)). On firmware 1.7.x and 2.0.x
the patch lies over the GUI folder `/home/bticino/bin/gui/skins/default`.

The swipe threshold of the Qt 4 display (firmware 1.7.x and 2.0.x) follows
the Display patch: as delivered, a touch that moves 4 pixels already counts
as a swipe. With the
full Display patch the display start script starts the display program with
`c300x-swipe-threshold.so` from the agent's folder in `LD_PRELOAD`, ahead of
any library preloaded already; the library sets the threshold to 16 pixels as
the program loads. The agent carries the library and writes it there
(`c300x-agent-native --display-touch library PATH` writes it when the file
differs and prints `{"ok":true,"changed":true|false}`, or
`{"ok":false,"error":"library_missing"|"library_not_written"}`). A write whose
start script or library is not as the patch wants it lays both over with a
display restart, also when the pages stay as they are. Without the full patch
(core hook only, or none) the start script preloads nothing. The station's
display library itself stays as it is.

The display start script `bin/BtClass_qws` is laid over with every display
patch (on firmware 1.7.x and 2.0.x only together with a display restart). It
is the vendor's, with one addition: when the agent restarts the display, the
start script that bt_daemon started stays and starts the display again itself,
under the same PID and command line. bt_daemon reaps none of its children, so
a start script that ended stayed a zombie under it until the next start of the
station. A display that ends without the agent's request still ends its start
script, as before. A station whose running start script is still the vendor's
(the first display restart after installing the agent) is restarted as before. On
firmware 3.0.x the pages are files inside the display program: the agent keeps
only its changes to them and references to its own pages
(`overlay/display-qt5.pages`), and the resource file the display loads with
the agent's preload library is made from them in RAM
(`/var/volatile/c300x-overlay/display-qt5/pages.rcc`), at every start of the
station before the display and at every write; only the display start script
is laid over. While a write runs, a display that starts starts as shipped. The
working copy (`display-qt5/skins/default` in the same RAM folder) is filled from
the firmware before every apply and after a start, and dropped when the
firmware's files change. A page that comes out as it is in the firmware is no
part of the patch. When the display does not start again after a write, the
patch from before is laid over again and the write answers `"ok":false` with
`"state":"reload_failed"`; if its pages are no longer the agent's (after an
agent update), the display gets the original pages. The files an agent before
4.0.0 kept for this on the data partition (`display-qt5/`, `display-qt5.rcc`)
are removed at its first display action.

`POST /api/v1/maintenance/qml-patch/actions/apply-core`

```json
{"confirm": "apply_qml_core_patch"}
```

Applies the core EventManager hook: the media-close notification required for
reliable doorbell video ownership tracking and the `C300XRingerControl.qml`
command channel used by `POST /api/v1/ringer`.

On C300X, optional boolean `suppress_star` disables the original star key
action when true and restores it when false. Omitting it preserves the
installed setting. The patch status reports `star_suppressed` when the
key hooks are installed.

`POST /api/v1/maintenance/qml-patch/actions/restore-core`

```json
{"confirm": "restore_qml_core_patch"}
```

Restores the core media hook.

`POST /api/v1/maintenance/qml-patch/actions/apply`

```json
{
  "confirm": "apply_qml_patch",
  "display_mode": "qml",
  "dynamic_homepage": false
}
```

Applies the core hook plus the optional Display patch: MainApp navigation,
HomePage unread memo/video-message badges, MemoPage external-delete refresh,
the Settings > Integration tab with its Status messages switch, the touch-tone
control in Settings > General (`Components/Settings/GeneralsChoice.qml`, which
reports the station's own setting to the agent), the Alarmo, Home Assistant
and energy pages (`Alarm.qml`, `HomeAssistant.qml`, `C300XEnergy.qml`) and the
local QML JavaScript bridge.

`display_mode` is optional and independent of the button layout. The full
apply accepts exactly one of `"qml"`, `"app"` or `"renderer"` and passes it
to the patch script as `C300X_QML_DISPLAY_MODE`. A duplicate or invalid mode
returns HTTP 400 before the script runs. Omitting the field leaves the
variable unset, preserving the installed mode even when the agent inherited
a value. The patch status reports the installed mode as `display_mode`.

`dynamic_homepage` chooses the home page button layout: `true` installs the
Alarm and Home Assistant buttons among the station's own buttons (shown only when
needed), `false` the fixed pair side by side. Without the field the layout
on the device is kept; a device without the Display patch gets the `true`
layout.

`POST /api/v1/maintenance/qml-patch/actions/restore`

```json
{"confirm": "restore_qml_patch"}
```

Restores the optional Display patch while keeping the core hook. Full core-hook
restore is reserved for explicit core restore or agent removal.

### Video Resolution

`GET /api/v1/maintenance/video-resolution` returns
`{"ok":true,"live_high":true,"ring_high":true}`, with only the fields the
station offers. `POST` sends one or both boolean fields; a field left out keeps
its value. It returns the same body as `GET`. `live_high` (`video.av.highResolution`) is
the station camera started on demand and, on 1.7.19 and 2.0.2, an outdoor
unit's view (`/outdoor-units/{id}/video`); it is read when the view starts and
kept until it stops. `ring_high` (`video.av.ringHighResolution`) is the live picture of a
doorbell call. Both are `true` by default and apply from the next stream,
without a restart.

Capabilities advertise each field. `maintenance.video_resolution_live`: with
video enabled where the camera's resolution is not fixed (every Qt 4 C300X, as
the former `camera_resolution`). `maintenance.video_resolution_ring`: with
video enabled on C300X 1.7.19 and 2.0.2, decided by the firmware version the
station declares. With neither the endpoint answers `409` with
`error: "video_resolution_unsupported"`; a `POST` with a field the station does
not offer answers the same `409` with `"field"` naming it (`live_high` or
`ring_high`) and saves nothing. Missing or non-boolean values answer `400`
`invalid_video_resolution`. On firmware 3.0.x and the Classe 100X every view
uses the low stream. A
doorbell call on High and an outdoor unit's view with `live_high` read the
station's local High stream once the dialog's own video arrived, and hold that
Low video meanwhile; when High does not arrive within about 2 s, they stay on
the dialog's Low video. The local stream follows the station's active camera:
a station-side switch to another entrance ends the unit's view, as on Low.
Clients that joined the view get the same High picture, from a keyframe, and
the view's still (`/outdoor-units/{id}/video/snapshot`) is then a High frame.
A TVCC camera's view stays on Low. SIP call handling, audio and the app feed
are unchanged.

### Camera Quality

`GET /api/v1/maintenance/camera-quality` returns size, bit rate and frame rate
of the camera stream Home Assistant receives. That is the high-resolution
stream (`"stream": "high"`), and on firmware 3.0.x (Qt 5 display), which sends
only the low-resolution stream, that one (`"stream": "low"`):

```json
{"ok": true, "supported": true, "stream": "high", "bitrate_kbps": 800, "fps": 15,
 "size": "688x480", "running_bitrate_kbps": 800, "running_fps": 15,
 "running_size": "688x480", "bitrate_min": 300, "bitrate_max": 3000,
 "fps_min": 5, "fps_max": 30, "sizes": ["688x480", "704x576", "800x480", "960x576"],
 "restart_required": false, "changed": false, "rebooting": false}
```

`bitrate_kbps`, `fps` and `size` are the saved values, `running_*` the ones
the device started with (`0` and `""` when the agent cannot tell), and
`restart_required` is `true` while the two differ. When the file could not be
read at the agent's start, the agent takes the values the file has before its
first change as the running ones. `sizes` lists the sizes a
request may choose. `800x480` and `960x576` are included only for the exact verified C300X
1.7.19 and 2.0.2 media executables, either original or patched. Each build
is patched only from the station's own original of that build; build IDs are
not normalized away. Other builds retain the
legacy High sizes. The high stream takes 300–3000 kbit/s and 5–30 fps.
Home Assistant recommends 25 fps for a PAL camera. The frame rate setting
does not guarantee that the camera supplies that many distinct pictures.
The low stream takes 100–2000 kbit/s (the device lowers the bit rate
at run time and raises it again only up to 2000) and 5–25 fps, in the sizes
320x240, 352x288, 400x288 (from the factory), 480x288, 640x384, 640x480,
704x576, 720x432 and 720x576. The added 480x288, 640x384 and 720x432 choices have the LCD's
5:3 ratio; 320x240 is a compact 4:3 choice. The 3.0.6 Low sizes are not yet
tested on a device. Sizes other than 400x288, their framing and
performance are not yet tested on a device. Low writes only configuration;
it does not patch the executable or change the LCD window. 960x576 is never
offered for the Low path.

On C300X 1.7.19 and 2.0.2, `maintenance.camera_quality_low` advertises
`GET /api/v1/maintenance/camera-quality/low` and the corresponding `POST`.
They use the same request and response format but read and write Low values
only. Selectable sizes are 400x288, 480x288 and 640x384. The app also uses Low.
The original route continues
to address High on these devices and Low on Low-only devices.

`POST` with `{"confirm": "apply_camera_quality", "size": "960x576",
"bitrate_kbps": 3000, "fps": 24}` saves new values and returns the same body;
each value may be left out and then stays as it is. Like the audio codec
switch, the agent then restarts the device when the saved values differ from
the running ones, unless the request sends `"reboot": false` or reboot
maintenance is disabled; `rebooting` says whether it does. A bit rate or frame
rate outside the limits is answered `400` with
`error: "camera_quality_out_of_range"`, a size not in `sizes` with
`camera_quality_invalid_size`, a value that is not a whole number with
`camera_quality_invalid_bitrate` or `camera_quality_invalid_fps`, and a
request with no value with `camera_quality_value_required`. A value the file
already has may stay even when it is outside the limits.
An active or starting media session rejects changes with `409` and
`camera_quality_media_session_active`. Geometry changes additionally require
an exact known executable over a verified original; unknown files are never
covered.
Concurrent camera maintenance is rejected with `409` and
`camera_quality_update_busy`, without changing configuration or the executable.

Saved changes take effect after the station restarts.
High `800x480` and `960x576` require a verified media executable.
Choosing a legacy size takes the executable's patch off. Low changes only the configuration. The live stream size
does not determine the answering-machine recording format.

Saved geometry and running geometry are distinguished using the actual running
executable and process generation, including after an agent-only restart.
If the running geometry cannot be verified, `running_size` is empty. Unknown
status alone does not trigger a reboot; confirmed changes remain pending until
the device has restarted. There is no periodic geometry polling.

The agent changes the file only when each of the four values is there exactly
once, replaces those numbers and nothing else, lays the changed file over
the original (see [Station file patches](#station-file-patches)) and reads the
result back; a file without the values is left alone. Only recognized
executables are patched.

Capabilities advertise the setting as `maintenance.camera_quality` whenever
video is enabled. A `POST` is answered `409` with
`error: "camera_quality_unsupported"` when the file does not hold the values,
and `GET` then reports `"supported": false`.

### Audio Codec

`GET /api/v1/maintenance/audio-codec` reads the codec state.

`POST /api/v1/maintenance/audio-codec/actions/apply` with
`{"confirm": "apply_audio_codec_patch"}` switches to PCMU;
`POST /api/v1/maintenance/audio-codec/actions/restore` with
`{"confirm": "restore_audio_codec_patch"}` switches to speex. Both change the
same lines of `stack_open.xml` and `linphone.conf` in opposite directions, so
speex is available also on firmware 3.0.6, which comes with PCMU (not yet
tested on a 3.0.6 device). The changed files are laid over the originals (see
[Station file patches](#station-file-patches)); a file that comes out as its
original has its patch taken off. When the second file cannot be laid over,
the first gets its content from before the switch back. The codec takes effect after a reboot. When one is needed, the agent starts SSH and reboots the
device, unless the request sends `"reboot": false` or reboot maintenance is
disabled. A failed write returns `500` with `error: "audio_codec_apply_failed"`
or `"audio_codec_restore_failed"`.

## Loopback UI API

The UI listener is intended for local QML pages. Routes accept only GET, except
the guarded POST routes for preferences, touch-tone reports, station maintenance, the live camera view and the smart home panel. Routes forwarding
requests to Home Assistant require an active display bridge.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health` | UI listener health. |
| `GET` | `/ui/memos` | Memo metadata for QML pages. |
| `GET` | `/ui/answering-machine/messages` | Video-message metadata for QML pages. |
| `GET` | `/ui/events/status` | Event revision and listener counters; answered at once. |
| `GET` | `/ui/events/next` | Long poll for the next event of the named topics. |
| `GET` | `/ui/media-closed` | Display call-end hook: only wakes the display pages; does not publish `doorbell.media.closed` (the hook also fires when HA answers a ring). |
| `GET` | `/ui/ringer/next` | Core GUI ringer command/acknowledgment channel. |
| `GET` | `/ui/alerts/next` | One sleeping GUI alert delivery connection; no acknowledgement or queue. |
| `GET`, `POST` | `/ui/preferences` | Local display feedback preference, independent of HA registration. |
| `GET` | `/ui/status` | Local facts for the station's Integration tab: agent and firmware version, whether Home Assistant is registered or has switched the display bridge off, its address as scheme, host and port, and the age of the last contact. |
| `GET` | `/ui/maintenance` | Availability of SSH, reboot and removal on this station. |
| `GET`, `POST` | `/ui/maintenance/ssh` | Read SSH status or request `{"enabled":true}` or `{"enabled":false}`. A write checks the resulting state and fails with `502` when SSH does not end up as requested; SSH kept by another tool answers `409` `ssh_managed_externally`. |
| `POST` | `/ui/maintenance/reboot` | Schedule a reboot with `{"confirm":"reboot"}`; leaves SSH unchanged. |
| `POST` | `/ui/maintenance/remove` | Schedule the agent removal script with `{"confirm":"remove_agent"}`. Every `/ui/maintenance` request answers `409` `maintenance_busy` while a maintenance job runs, and every write also while a C100X display job changes the display files, as the API's maintenance routes do. |
| `GET` | `/ui/touch-tone/next` | One sleeping GUI command connection; initial `enabled=0/1`, then matching `completed` ID and actual state acknowledge a command. |
| `POST` | `/ui/touch-tone/state` | Reports changes to the original GUI setting as `{"enabled":true}`. |
| `GET` | `/ui/livecam/status` | The live camera view's state and the names of the cameras, as `GET /api/v1/display/live-cameras`. |
| `GET` | `/ui/livecam/dashboard-still` | Loopback only. Fetches the registered dashboard image over authenticated HTTPS; one request at a time, five seconds, up to 2 MiB. No destination parameter. |
| `POST` | `/ui/livecam/start` | Starts the view of a named camera: `{"id":"camera.front_door"}`, optionally `"plane":"alpha"` or `"page"`. The dashboard binds `X-C300X-Touch-View` here and repeats it on keepalive and stop. |
| `POST` | `/ui/livecam/keepalive` | Says that the page still shows the view; returns the state. |
| `POST` | `/ui/livecam/stop` | Ends the view. |
| `POST` | `/ui/panel/open` | The display asks for the smart home panel; requires `X-C300X-UI: 1` or `X-C300X-GUI: alerts-v1` and no Origin. `202 {"state":"requested"}` or `409 {"state":"unavailable"}`. |
| `POST` | `/ui/panel/alarm` | Same requirements and responses as `/ui/panel/open`; requests the Alarm page without changing control permissions. |
| `GET` | `/ui/panel/state` | Local state only: `idle`, `requested`, `active` (also while offline) or `sleep`. |
| `POST` | `/ui/dashboard-touch` | Only on loopback while the bound `ha_dashboard` page is playing; requires `X-C300X-UI: 1`, the renderer URL in `X-C300X-Touch-URL`, and `X-C300X-Gesture: <view>/<finger>`. No query or Origin. Body is a finger event, `{"type":"back"}` or `{"type":"alarm"}`. |
| `GET` | `/ui/c100x/presence/next`, `/status`, `/probe` | C100X display adapter only, loopback: the adapter's sleeping presence lease, its status and the readiness challenge the trial boot checks. |
| `GET` | `/ui/state` | Display bridge state. |
| `GET` | `/ui/alarm/status` | Alarm status alias. |
| `GET` | `/homeassistant` | Render Home Assistant dashboard payload for QML. |
| `GET` | `/ui/action` | Execute configured display action. |
| `GET` | `/ui/alarm/command` | Execute configured alarm command. Waits at least 7 s for Home Assistant, which answers after up to 5 s whether the alarm changed its state. |

Home Assistant proxy endpoints use the display bridge and shared secret
configured through the API listener. Local metadata, preferences and core GUI
hooks do not require that registration. No route exposes configured token values.

Display events have one revision counter for all topics; it starts at zero
with the agent. `GET /ui/events/status` returns it at once:

```json
{"ok":true,"revision":41,"waiters":1,"max_waiters":4,"waiter_overflows":0,"waiters_woken":7}
```

`waiters` is the number of sleeping long polls, `waiters_woken` counts the
long polls that an event has answered since the agent started. A page starts
its watch with this request, reads what it shows, and then waits with

`GET /ui/events/next?since=<revision>&topics=<a>,<b>`

`topics` is a comma separated list of event names (lowercase letters, digits
and `_.-`, at most 189 characters in all; anything else is `400`
`invalid_topics`). Without it every topic counts. The request is answered at
once when one of these topics had an event after `since`, otherwise when the
next such event arrives. Events of other topics advance the revision and leave
the listener asleep. After 60 seconds without one it is answered with
`"changed":false` and the current revision, which the page uses for its next
request.

```json
{"ok":true,"changed":true,"revision":44,"topics":["notifications","memos"],"reset":false}
```

`topics` names the listener's topics that changed after `since`. `reset` is
true when the agent cannot tell: `since` is larger than its revision (a number
from before an agent restart), or an event had a topic the agent keeps no
record for (it remembers the last revision of 12 topics). The page then treats
all its topics as changed. The topics in use are `alarm`, `notifications`,
`display_bridge.state` and `assist` from Home Assistant, and `memos`,
`answering_machine.messages` and `media.closed` from the station. The home
page asks for `notifications`, `assist`, `display_bridge.state`, `memos` and
`answering_machine.messages`, only while it is shown and the screen is on; the
alarm page for `alarm`, `notifications` and `display_bridge.state`; the
dashboard for these three and `media.closed`.

`GET /ui/status` is answered by the agent alone, so it also works while Home
Assistant cannot be reached. It requires a loopback client and returns

```json
{"ok":true,"version":"2.9.2","firmware":"1.7.19","registered":true,"disabled":false,"home_assistant":"http://192.0.2.10:8123","last_contact_age":42}
```

`home_assistant` is cut from the registered callback URL and carries scheme,
host and port only. Path, query and fragment are never returned, because the
path holds the webhook id; a URL with user information or any character
outside letters, digits and `.-:[]` in its host part gives an empty string, and
so does a missing registration. A host name with `_` and an IPv6 address with
a zone id (`%eth0`) are such cases: the station shows `-` for them, the
connection itself is not affected. `registered` is false until Home Assistant
has registered since the agent started. `disabled` is true while Home
Assistant has switched the display bridge off (`POST /api/v1/display-bridge`
with `"enabled":false`); the bridge requests of the station are answered with
HTTP 404 in both cases, and this flag tells them apart. `last_contact_age` is the number of seconds
since the last contact with Home Assistant in this run, or `null` if there was
none yet. Four things count as a contact: Home Assistant registering its event
subscription, Home Assistant posting a display event
(`POST /api/v1/display-bridge/events`),
an event callback that Home Assistant accepted, and a display bridge request
that Home Assistant answered. Other authenticated API requests do not count.
The age is measured on the monotonic clock, so a time sync or a changed date
on the station does not move it. No token, secret or webhook id is part of the
answer.

`GET /homeassistant?domain=c300x&service=setting&entities=<key>&option=<value>`
forwards `{"type":"display_setting","key":"<key>","value":"<value>"}` to Home
Assistant and returns its answer. Key and value are at most 48 characters of
letters, digits and `_.:-`; anything else is answered with HTTP 400
`invalid_action_id` and not forwarded. Which keys and values exist is decided
by Home Assistant alone, which accepts `dashboard_prevent_return` (`on`,
`off`) and `dashboard_navigation` (`pager`, `tabs`) and rejects everything
else with `invalid_display_setting`.

Station maintenance works without HA. It requires the local maintenance and
per-action permissions, no browser Origin, the `X-C300X-UI: settings-v1`
header, and a loopback client socket owned by the unique trusted station GUI.
The socket must belong to UID 0. The GUI and wrapper must have root real,
effective, saved and filesystem UIDs and GIDs. Stock SysV startup runs
`bin/bt_daemon` from `/home/bticino`; its GUI entry in `stack_open.xml`
starts `bin/BtClass_qws`, whose shell waits for its direct `bin/gui/BtClass`
child. The Qt 5 display pages' start script runs `bin/gui/BtClass` inside a
pipeline instead, so up to two forks of the wrapper shell may sit between the
two; each must carry the same shell, working directory, wrapper argv and
credentials as the wrapper above it. The alternate launch from
`qml_patch.sh reload_gui` uses the absolute wrapper path and is accepted once
init has adopted the wrapper. A display restart in place keeps the wrapper,
its command line and its parent: the wrapper starts itself again with
`exec /usr/bin/env "$0"` and so opens the start script laid over at that moment (see
[QML Patch](#qml-patch)). Both paths require the expected shell, working
directory, complete wrapper argv and open script inode on the wrapper itself,
with read-only firmware files. A standalone GUI process, an
ambiguous instance or incomplete process evidence is denied, even with the
header. This identifies a local privileged process, not a physical gesture,
and does not protect against another root process. A scheduled reboot or removal returns 202:
it does not certify that the reboot or the removal has already completed.

`GET /ui/alerts/next` requires loopback and `X-C300X-GUI: alerts-v1`, with no
`Origin` or request body. The optional exact query `protected=1` reports a
protected screen or call; all other query strings are rejected. Only one waiter
is retained; another receives
`409 display_alerts_listener_busy`. Idle waiting has no polling timer. Delivery
closes the connection and adds `remaining_ms`, `expires` (Unix milliseconds)
and `message_expires` (Unix milliseconds) to the validated alert. Delivery
freshness is limited to five seconds or the shorter notice lifetime. The GUI
checks freshness, deduplication, revision and safe-context rules before effects;
the connection is not a physical-effect acknowledgement. Failed listener
connections reconnect after a delay, without replaying past alerts.
The GUI reconnects when its protection state changes. Protection belongs to
that live connection and is cleared when it closes; it is not a persistent flag.

`GET /ui/preferences` returns `{"ok":true,"feedback_enabled":true}` by default.
Both `/ui/touch-tone/` routes require loopback, `X-C300X-UI: 1` and no `Origin`
header. Commands carry a random 32-hex-character ID and expiry; mismatched,
expired or missing acknowledgements never confirm an API write. The agent
stores only the current GUI state in memory and publishes
`display.touch_tone_changed` with `enabled` and `available`. GUI queries and
reports also carry a 32-hex-character `session` ordering identifier and an
increasing integer `revision`; older reports cannot replace newer confirmed
state, including across GUI restarts. No firmware or
agent configuration file is changed by these routes; the GUI applies the stock
`global.beepEnabled` setter. Idle operation has no poll expiry or periodic reads.

`POST /ui/preferences` accepts a boolean `feedback_enabled`, requires
`X-C300X-UI: 1` and rejects requests with an `Origin` header. Only the loopback UI
listener exposes it; browser preflight and other methods are rejected. The
agent persists changes as `displayBridge.feedbackEnabled`, preserving unrelated
pending configuration. Reads and unchanged values cause no filesystem writes.
A failed save leaves the live preference unchanged and returns HTTP 500. QML
only updates the switch after confirmation; an ambiguous timeout requires a
fresh read before another write.

The `/ui/livecam/` routes are the display page's side of the
[live camera view](#live-camera-view) and independent of display-bridge
registration. All of them require loopback (`403 loopback_required`); the
POST routes also require `X-C300X-UI: 1` and no `Origin` header (`403
ui_header_required`); another method answers `405 method_not_allowed`, another
action `404 not_found`. Every successful answer is the status of
`GET /api/v1/display/live-cameras`: camera names and state, never an address,
path or token.

`POST /ui/livecam/start` with `{"id": "camera.front_door"}` starts the view of
a camera Home Assistant has named and answers at once with `state`
`starting`; a view that is shown is ended first (`replaced`). `"plane"` is
`"alpha"` (the default: the agent makes the video visible and the whole GUI
invisible) or `"page"` (the page does it). The page then calls
`POST /ui/livecam/keepalive` every few seconds, at least every ten: the
answer's `state` tells it when the picture is there (`playing`) and when the
view has ended (`idle`, with `result`). A keepalive without a view starts
nothing. The page calls `POST /ui/livecam/stop` when it is left, on a touch
and when the screen goes off. Errors of a start: `400 livecam_invalid_id`,
`400 livecam_invalid_plane`, `404 livecam_unknown_camera`, `409
livecam_unsupported`, `409 livecam_device_busy` (the station shows a video of
its own), `502 livecam_plane_failed`, `502 livecam_player_failed`, `502
livecam_unreachable`, `502 livecam_out_of_memory`. A camera that cannot be
reached is otherwise told by the view's `result`, not by the start.

For touch, the dashboard starts `ha_dashboard` with `"plane":"page"` and a fresh
`X-C300X-Touch-View` (32 lowercase hex digits). Its keepalive and stop use
that same header; a missing or mismatched ID cannot keep or stop the active
bound view (`409 livecam_replaced`). Starting without a view ID enables no touch.

`POST /ui/dashboard-touch` takes `{"type":"down","x":799,"y":479}`, then
`move` or `up`; coordinates are integers in 0–799 and 0–479. For each down
the GUI increases its positive decimal finger number (1–10 digits, no leading
zero); old numbers cannot reopen a finger. All events for that finger carry `X-C300X-Gesture: <view>/<finger>`
and the original `X-C300X-Touch-URL`. A `204` means the paired renderer
accepted the event. Invalid data gives `400`; a stopped/foreign view or
failed request guard gives `403`; a busy relay or no matching held finger
gives `409`; renderer failure gives `502`.

While a confirmed finger rests, the dashboard sends `{"type":"hold"}` after 2.4
seconds without touch traffic. The same view, finger, URL and credentials
must still own the held connection. The relay sends only a non-input
`pair_check` on that TLS connection, never a new connection or a synthetic
move. It does not change the last acknowledged coordinates. There are no
hold requests before an acknowledged touch or after the finger is lifted.

A ring, page exit, replacement or player stop discards unsent input. If the
renderer acknowledged down, the relay ends that finger with one ordinary
`up` at its last acknowledged coordinates on the original TLS connection.
It waits for an in-flight down or move result, never releases an unconfirmed
down, and never repeats an attempted up. A lost connection is not reopened
to finish a gesture on a possibly different renderer.

The Alarm shortcut sends `{"type":"alarm"}` without coordinates on the paired
view. Only the renderer selects the configured dashboard. A successful
navigation returns 204; a refused navigation returns 409.

The round back button sends `{"type":"back"}` (no coordinates) with the same
headers and a positive finger number. It is a new input, never part of a
finger: a held finger or a busy relay refuses it with `409`, and it does not
use the down numbering. The relay sends `{"type":"back"}` to the renderer.
The renderer answers `204` when its browser went back one page, or `409` with
an empty body (`Content-Length: 0`, connection kept) when there is nowhere to
go back. The route then returns `200 {"ok":true,"back":true}` or
`200 {"ok":true,"back":false}`; on `false` the display leaves the dashboard. Any
other renderer reply, or an empty `409` to a finger event, is a renderer
failure (`502`) and closes the TLS connection. Invalid data gives `400`; a
stopped/foreign view or failed request guard gives `403`.

The core `/ui/ringer/next` endpoint is independent of display-bridge registration.
It accepts only loopback GETs with `X-C300X-GUI: ringer-v1`; no CORS preflight
is allowed. One connection waits indefinitely without periodic device reads.
The GUI advertises volume support with `volume_sync=1` on each wait. An
authorized API ringer request delivers `ok`, `id`, `expires` and the requested
`muted` and/or `volume` fields. The ID is a fresh 128-bit random identifier;
`expires` is a Unix-millisecond deadline. The GUI applies unexpired commands
and reconnects with `completed=<id>` and the corresponding readbacks:
`muted=0|1` for mute, `volume=0..10` for volume, or both for a combined command. Stale,
incorrect and missing confirmations cannot complete another command. The
five-second monotonic deadline starts when the agent dispatches the GUI command.
For volume-only requests, the bus write and readback happen before that timer
starts, so five seconds is not an end-to-end HTTP timeout. Diagnostics expose
`ringer_gui_ready` and `ringer_command_pending`, but never command identifiers.

## Compatibility

The agent retains self-test contract `api_version: "1.1"` for firmware families
`1.7.x`, `2.0.x` and `3.0.x`; a C100X firmware reads `1.5.x`. `firmware_family` is derived from the station's firmware
info (`device.firmware`); it is `unknown` when that is not readable. Of
the `2.0.x` family only `2.0.2` is supported, of `3.0.x` only `3.0.6`.
The release notes list the agent changes of each version.
