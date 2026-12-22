# Reference

This page lists what each model offers, every option, entity, action and
event. How to use them: [Classe 300X](classe-300x/2-use.md),
[Classe 100X](classe-100x/2-use.md).
Updating from 3.0.x? See the [3.1 migration guide](migrate-to-3.1.md) for
replacements for older events, actions and entities.

[Models](#models-and-features) · [Options](#options) · [Entities](#entities) ·
[Multiple monitors](#using-more-than-one-indoor-monitor) · [Actions](#actions) · [Notify](#notify-fields) · [Recordings](#recording-clips) ·
[Assist](#assist-satellite) · [Events and automation example](#events)

## Models and Features

Supported firmware: Classe 300X `1.7.19`, `2.0.2` and `3.0.6`; Classe 100X
`1.5.8`. **Yes** means the integration
offers the feature; **No** means it does not. Some features require specific
wiring, equipment or display activation, as noted below.

| Feature | Classe 300X | Classe 100X 1.5.8 |
| --- | --- | --- |
| Outdoor units as devices, door contact, station call state | Yes | Yes |
| Door unlock, stair light, activations | Yes | Yes |
| Live video, Ring Call, Home Call, talking | Yes | Yes |
| Intercom calls: Intercom call event, **Call** on an intercom, General call, Pager call, Hang up intercom call | Yes | Yes |
| Forwarding select | Yes | Yes |
| Picture controls | Yes; tested on `1.7.19` | Yes |
| Camera quality | Yes; `3.0.6` only the low stream | Yes; low stream only |
| Video resolution, 960x576 | **Live view** on `1.7.19` and `2.0.2`; **Doorbell calls** and 960x576 on `1.7.19` and `2.0.2` only | No |
| Visitor images, ring recordings | Yes | Yes |
| Audio codec setting | `1.7.19` and `2.0.2`; `3.0.6` already runs PCMU | No; the browser still gets PCMU |
| [Quick replies](classe-300x/2-use.md#quick-replies) and [visitor reception](classe-300x/2-use.md#visitor-reception) | Requires a matching PyAV encoder. PCMU recommended. | Requires a working Speex encoder in PyAV |
| Announcement in a ring recording (`announcement_path`) | With the PCMU audio codec: `3.0.6` always; `1.7.19` and `2.0.2` with **Audio codec** set to **PCMU** | No; the station's codec is Speex |
| Door level | In the station's audio chip; in software where the chip cannot be used | Yes; in software |
| Fine adjustment | Yes | Yes |
| Hum filter | Off, Mild, Strong and Learned where available | Off and Learned where available |
| Star key events and optional suppression of the default action | Yes | No |
| [Release the video channel while the screen is on](#using-more-than-one-indoor-monitor) | Yes | Yes |
| Ringer volume | Yes | Yes; after the display activation |
| Ringer mute | Yes | Yes; after the display activation |
| Answering machine, video messages, voice memos | Yes | No |
| Text memos | Yes | No |
| Delete latest message or memo | With the Display patch | No |
| Speaker, `tts.speak`, spoken notices | Yes; tested on `1.7.19` | No |
| [Assist satellite](#assist-satellite) (push-to-talk) | Where the agent reports the station's microphone and the Speaker; tested on `1.7.19`, not on `2.0.2`; on `3.0.6` built from the station's own route for recording a voice memo and not yet confirmed on a station | No |
| Display pages | Display patch | Yes; activation by reboot, keys only |
| [Visitors on the monitor](classe-300x/3-display.md#visitors) | Optional, off by default | [Optional, off by default](classe-100x/3-display.md#visitors) |
| Display notices (Send alert `display`) | With the display pages | Yes; after the activation, without a tone |
| Touch tone switch | With the Display patch | Yes; after the activation |
| Wi-Fi signal, Wi-Fi power save switch | Yes | Yes |
| Soft busy tone switch | Yes; tested on `1.7.19` | Yes; not yet confirmed on a station |
| Message LED (Send alert `led`) | Where the station has one | No |
| Home page buttons, Reload device display | Yes | No |
| Agent install, update and removal | Yes | Yes |

## Options

Use **Configure** to change how a monitor works. Submit each form, then return to the main menu and choose **Done**.
The station applies pending camera, codec, network and access settings
at that point. Camera quality, codec and video channel changes share a
single station restart when needed. Closing the dialog discards pending
station changes. Agent removal is a separate, confirmed action.

**Calls and forwarding** controls video and audio access. With video and audio enabled,
you also see **Video > Visitor images** and the door audio levels.
The available picture settings depend on the monitor's firmware.

**Reconfigure** on the integration changes the connection: Address; Port
(`8091`); Access key; Maintenance key; Address of Home Assistant (optional);
Rotate shared secret. It writes to the station only when HTTP/HTTPS of the
address in use changes (with the field empty: Home Assistant's internal URL):
the agent restarts once no call runs.

| Area | Fields (default) | Writes to the station |
| --- | --- | --- |
| Doors and lights > Buttons by entrance | Choose a lock, light and actuator for each entrance. **Automatic** keeps the default shortcuts; **None** hides a shortcut. | No. |
| Calls and forwarding | Door station video and audio (on, includes automatic media access). | The media access during setup or its Repair. |
| Calls and forwarding | **Also ring Home Assistant when forwarding to the smartphone** (off by default; needs HA media access). | On a supported smartphone route, adds HA as a local ring recipient. Does not select a different forwarding mode. [Setup and use](classe-300x/2-use.md#ring-both-destinations). |
| Doors and lights | Choose **Stair light address**, **Edit manual functions**, **Event filters** or **Device inventory**. Set the stair light timer in seconds (0 disables tracking). | Viewing inventory does not change the station. |
| Video > Picture quality > Video resolution (C300X `1.7.19` and `2.0.2`) | **Live view** (High): the station camera; on `1.7.19` and `2.0.2` also the outdoor units' **Camera**. **Doorbell calls** (High, `1.7.19` and `2.0.2` only): the live picture of a ring call and its visitor image. | Saves on the station; applies on the next stream. No restart or SIP audio change. |
| Video > Picture quality > Camera quality (High) (C300X `1.7.19` and `2.0.2`) | Picture size, bit rate and frame rate for the views set to High under **Video resolution**. | Yes; a changed setting restarts the station. |
| Video > Picture quality > Camera quality (Low) (C300X `1.7.19` and `2.0.2`) | Picture size, bit rate and frame rate for the manufacturer's app and the views set to Low under **Video resolution**. | Yes; a changed setting restarts the station. |
| Video > Picture quality (C300X 3.0.6 and C100X) | Picture size, bit rate and frame rate for Low, the only available stream. | Yes; a changed setting restarts the station. |
| Video > Live picture connection | Connection paths for the live picture (recommended). | No. |
| Audio > Levels and talking | Door level (Stock); Fine adjustment (0 dB, −10 to +10); Hum filter (Off); Talk through the Home Assistant camera view (off). | **Mild** and **Strong** on the Classe 300X also affect calls in the manufacturer's app. **Learned** uses the measured profile for audio delivered by the agent. |
| Audio > Audio codec (C300X 1.7.19 and 2.0.2) | Audio codec (station restart): Speex or PCMU, read from the station when the area opens. | Yes; a changed codec restarts the station. |
| Video > Visitor images | Width 64-800 (`800`); height 64-480 (`480`); delay 1-300 s (`3`); keep 1-365 days (`14`); date and time in the image (on). | No. |
| Display > Display mode (C300X) | [Smart Home panel, Display pages (QML, Legacy) or HA dashboard (renderer)](classe-300x/3-display.md). Both home buttons use the same mode. | Yes: changing the mode reloads the display. |
| Display > Smart Home (App) | Allow editing on the wall display (on); Locks and alarms with controls (empty): grant lock and alarm control separately. Configure the header and expand each page to edit its entities and, with the pencil, their tile settings. Under **Pages on the display**, drag pages into display order. Use **Add** for a page or **Add room** for a Home Assistant area. **Tile scripts** and **Import dashboard tiles** are below the pages. | No; reopen the panel. |
| Display > Home buttons and actions (App or Renderer) | Button layout and allowed notification actions. These settings are shared with QML. | Only a button layout change restarts the display. |
| Display > Display and Display patch | Home Assistant pages on the display; Allowed actions; Keep the page open on screen standby; Page navigation; Home page buttons (Stock view). | Yes: the Display patch is applied or restored. Changing the home page buttons applies it again and restarts the display once. |
| Display > Display pages, Display tiles | Pages, their entities, weather and tile sizes. On a C300X `1.7.19` or `2.0.2` a camera tile also has a **Live stream address** (empty): the camera's H.264 stream over RTSP with a numeric IPv4 address, `rtsp://[name:password@]a.b.c.d[:port]/path`, at most 255 characters, for up to 8 tiles. The station reads this stream itself and stretches it to its 800x480 display, so use a stream of about that size, usually the camera's sub stream. A stream that is not H.264 or is much larger has to be converted by your own means. The station logs in with Basic login only; for a camera that asks for Digest login, enter the RTSP address of a restream such as the go2rtc add-on (the go2rtc built into Home Assistant serves RTSP to Home Assistant only). | No; the display asks Home Assistant, which names the cameras to the station. |
| Display > Alarm (Alarmo) | Alarmo alarm panel; Quick action. | No. |
| Speech and AI | Text-to-speech engine; Language (both where the station can play sound). AI Task entity (empty: off); Instructions (empty: built-in, at most 1,000 characters). [Visitor description](classe-300x/2-use.md#visitor-description). Speech-to-text entity (empty: off). [Transcription](classe-300x/2-use.md#transcription). | No. |
| System and maintenance | **Network** for discovery and firewalls, **Access and security** for SSH and authentication, **Remove device agent** for removal. | Choose **Done** to apply settings. Confirm removal separately. |
| System and maintenance > Advanced settings | Release the video channel while the screen is on (off). [When to use it](#using-more-than-one-indoor-monitor). | **Done** restarts the station if changed. |
| System and maintenance > Star key (C300X) | Disable the default star key action (off). | **Done** restarts the display interface if changed. The setting applies even when Home Assistant is offline. |

Removing the integration, the package or the device agent:
[Remove the integration](classe-300x/5-update-and-removal.md#remove-the-integration).

On a Classe 100X the display area is called **Home Assistant pages on the
display**, has no home page buttons, and turning it off restores the original
display with one reboot. Before the display activation the menu shows
**Alarmo** in place of **Display**.

### Which functions appear?

**Doors and lights > Device inventory** shows what the installer configured on this
station, not a checklist of everything the model could support. In addition
to entrances, cameras, intercoms and locks, a configured installation can
include call destinations, lighting, automation, heating and cooling,
energy meters and loads, alarm functions, audio sources, groups and scenes.
A general call or a group can be a real function without a bus address.
An empty firmware template does not appear as an installed device.

In the integration's **Devices** list, configured hardware with
its own bus address, such as a standalone camera or an intercom, has a
device page linked to the indoor station. Look for the configured name,
bus address and the device type or variant identified by the firmware.
Under **Diagnostics**, **Bus address** shows the address with an icon for
the equipment type. The icon belongs to the diagnostic, not to the device
header. A firmware class or variant describes how the station identifies
the equipment; it is not the manufacturer's product article number.
Groups, scenes and call functions stay in the overview; they are not
separate devices. An outdoor unit keeps its existing device and lock.

Inventory and control are separate: seeing a camera or intercom in this
list does not promise a playable stream. Only an internal intercom with a
bus address such as `18`, and an external intercom with one such as
`18#2`, gets a **Call** button. If the
configuration cannot be fully read, the overview says so. You do not have
to add those devices manually or change the stair light address.

An empty station archive (`archive.xml`) does not mean there is no
equipment. Start with the default entrance and camera path reported by
the station, if shown. This is not proof of a working camera. Ring once
at each entrance, use other devices normally, then choose **Read
inventory again**. Entrances can be identified from bus activity, but
not every kind of device announces itself on the bus.

## Connection Paths for the Live Picture

Which addresses Home Assistant's WebRTC provider may offer the browser for
the live picture. The default is **IPv4 and local IPv6 (ULA) -
recommended** (`prefer_ipv4_ula`). Change it only when the picture does not
connect, then close the stream and open it again.

| Choice | Value | Address groups removed | When useful |
| --- | --- | --- | --- |
| All addresses | `all` | None | To compare without filtering. |
| Without link-local addresses (fe80::, 169.254.x.x) | `drop_link_local` | IPv4 link-local; IPv6 link-local | Keep IPv6, drop addresses that cannot cross subnets. |
| IPv4 and local IPv6 (ULA) - recommended | `prefer_ipv4_ula` | IPv4 link-local; IPv6 link-local; Other IPv6 | Default. It filters addresses, not their priority. |
| IPv4 only | `ipv4_only` | IPv4 link-local; IPv6 link-local; Other IPv6; IPv6 ULA | Networks where only IPv4 works. |

- IPv4 link-local is `169.254.0.0/16`, IPv6 link-local `fe80::/10`, IPv6 ULA
  `fc00::/7`. **Other IPv6** is every other IPv6 address, not just globally
  routable ones. IPv4-mapped IPv6 addresses count as IPv4.
- Every choice keeps TURN relay candidates, mDNS `.local` candidates, unknown
  addresses and unparseable candidate lines. IPv4 only is not a guarantee of
  an IPv4-only connection.
- Only provider-to-browser candidates are filtered, in the answer SDP and as
  trickled candidates. Browser-to-provider candidates are not filtered.
- Saving it does not install a device patch and changes nothing on the
  station.

## Allowed Actions

**Allowed actions (for experts)** is a JSON object, one entry per action ID
(letters, digits, `_ . : -`) with `domain`, `service` and optional `target`,
`data`, `name` and `dashboard`:

```json
{
  "entry_light": {
    "domain": "light",
    "service": "toggle",
    "data": {"entity_id": "light.entry"}
  }
}
```

Each action becomes a tile on the display, by default on an extra page.
`dashboard` can set `page`, `name`, `type` (`button`, `switch`, `image`),
`order`, `state_entity_id`, `state_label`, `source` (picture address of an
image tile), `width` and `height`. Leave home and display notices can only
offer actions from this list.

## Entities

The station is one device. Every outdoor unit the station knows is its own
device below it, also when there is only one. It takes the unit's name from
the station's configuration, else **Outdoor unit** and its address (for
example **Outdoor unit 21**). A unit that is not configured on the station
appears with its first ring.

On a Classe 100X in module mode, ringing and opening a live view are separate:
an entrance can ring and support two-way audio even if it is missing from the
station's camera list. In that case you can answer the call, but you cannot
start a live view of that entrance while idle. If two views show the same
entrance, try cycling cameras on the monitor itself before changing HA settings.

Outdoor unit entities:

| Entity | Type | Notes | Classe 100X |
| --- | --- | --- | --- |
| Doorbell ring event | event | Fires `ring` when a visitor rang at this unit, as soon as the station names the caller (about 0.3 s, at most 1 s). | Yes |
| Door | event | Fires `opened` when the station reports this unit's lock opened, whatever opened it. | Yes |
| Camera | camera | Requests this entrance's video and sound and, like the station camera, talks through your microphone; shows only its saved still. It can exist on the default unit even when it is the only entrance. It uses the stream **Live view** sets on `1.7.19` and `2.0.2`, else Low. Attribute `video`: `false` for a unit without a camera, whose view is sound and talk only, `true` with a camera, empty while not learned yet. | Yes |
| Door unlock | button | Opens this unit's door lock. Its name is that of the lock activation you added at the lock's address, else the station's name for the lock, as on its display (for example **Hoftor**); without a name, or with the unit's own name, **Door unlock**. Attributes `lock_address` (for example `20`) and `lock_name`. | Yes |
| Call | sensor | `idle`, `ringing`, `answered` or `viewing`; attributes `call_id`, `attribution`, `answered_by`. | Yes |
| Door contact | binary sensor | Only on a unit wired with a door contact; appears with the unit's first door message. Unknown after an agent restart until the door opens or closes again. | Yes |
| Save images | switch | Configuration. Saves this unit's images: its camera's stills and the station's images of its rings and views (these also need the station's switch). Off also hides the ones already saved, everywhere including the media browser; the files stay until they expire. | Yes |

Entities on configured equipment:

| Entity | Type | Notes | Classe 100X |
| --- | --- | --- | --- |
| Bus address | sensor | Diagnostic on the equipment device. Its icon identifies the equipment type; the address is not a control. | Yes |
| Call | button | On an internal intercom device whose bus address is `1` and one or two digits (for example `18`), and on an external intercom device with such an address, usually with `#2` (for example `18#2`). The station calls that indoor unit, which rings as for a call from the station's display; two stations with the same address, which both ring for the door, can call each other this way. You talk at the station, Home Assistant carries no intercom sound. The station's **Intercom call** event follows the call with `peer` set to this address. An external call needs an apartment interface in the installation; without one the station makes it as an internal call to the same number, and if it is hung up before it is answered, the other unit can keep ringing for up to 30 seconds, as after a hang-up at the station's display. Refused with the reason while the station is in a call, rings or shows a camera, within 5 seconds of a call started here, when the station does not list the unit, or when it lists the address as an internal and an external unit. | Yes |
| Configured camera | camera | Named VDE or TVCC camera that supports an addressed video stream. On demand, with any sound the station sends for it (listen only); neither a call nor a lock. It shows only its own saved still. A device listing alone does not imply stream support. | Yes |
| Save images | switch | Configuration, on a VDE or TVCC accessory device that holds a named camera. Saves and shows that camera's stills, as on an outdoor unit. A camera without a device of its own follows the station's switch. | Yes |

Station entities:

| Entity | Type | Notes | Classe 100X |
| --- | --- | --- | --- |
| Monitor | notify | Send a message using `notify.send_message`. Select the monitor’s notification entity. | With display pages |
| Smart Home message | notify | One line of up to 48 characters in the [Smart Home panel](classe-300x/panel-entities.md#messages-from-home-assistant) for 12 seconds; opens a closed panel first. | No |
| Speaker | media player | The station's loudspeaker. | No |
| Assist satellite | Assist satellite | The station's microphone and speaker for Assist: `idle`, `listening`, `processing`, `responding`. Announces, starts conversations and asks questions. [Assist Satellite](#assist-satellite) | No |
| Talk to Assist | button | Opens the microphone for one request to Assist. | No |
| Assistant, Finished speaking detection | select | Configuration. The Assist pipeline the station talks to, and how long a pause ends what was said. | No |
| Listening tone | switch | Configuration, on by default. The station plays a tone right before its microphone opens and right after it closes. | No |
| Doorbell camera | camera | Follows the ringing entrance. Starting live video without a ring shows the default entrance; the idle preview is the station's latest saved preview. | Yes |
| Station ring | event | Fires `ring` for a call from any outdoor entrance, before the calling unit is known. | Yes |
| Active session | sensor | `idle`, `outdoor_call` or `view`. Includes `call_id`, `unit`, `phase` and `answered_by` during a session. Times in this sensor and `previous_session` reflect what Home Assistant observed. | Yes |
| Missed calls | sensor | Confirmed missed rings still in the visitor history. The count can fall as visits expire. | Yes |
| Star key | event | C300X only. Fires `pressed` and `released` on the monitor. **System and maintenance > Star key** lets you disable the original action, even while Home Assistant is offline. **Done** restarts the display interface after a change. | No |
| Floor bell | event | The separately wired apartment door button was pressed. Only shown when the agent detects a supported input; disabled by default, enable it when a floor bell is wired. | Yes |
| Stair light | event | Fires `activated` with every stair light press on the bus and, when timed tracking is enabled, `deactivated` when that address's timer ends. | Yes |
| Intercom call | event | A call between the station and another indoor unit: fires `incoming` or `outgoing`, `peer_identified`, `answered` and `ended`. An intercom's **Call** button, **General call** and **Pager call** start one and **Hang up intercom call** ends it; Home Assistant cannot answer it or talk. | Yes |
| General call, Pager call | button | The station calls every indoor unit at once, with its general call or its pager, as from its display; the first unit that answers talks with the station. Refused with the reason while the station is in a call, rings or shows a camera, within 5 seconds of a call started here, or when the station has no general call or no pager set up. | Yes |
| Hang up intercom call | button | Ends the station's intercom call, with whichever unit, ringing or in conversation. Available while the station is connected; without an intercom call a press is refused with a message. It does not end door calls or camera views. | Yes |
| Station call state | sensor | What the station does with a call: `idle`, `setup`, `ringing`, `viewing`, `waiting`, `calling` (the station placed a call itself, for example an intercom call), `conversation`, `answering_machine`, `greeting`, `recording`, `playback` (it plays a stored message or a stream to an app); attribute `code`. | Yes |
| Visitor description | sensor | Only while an AI Task entity is chosen under **Configure > Speech and AI**: the sentence that describes the visitor image of the latest described ring; attributes `visit_id`, `call_id`, `unit`, `described_at`, `media_content_id`. [Visitor description](classe-300x/2-use.md#visitor-description) | Yes |
| Media readiness | sensor | Ready, Warning, Blocked or Unavailable. | Yes |
| Device agent status | sensor | Agent health and update status. Download diagnostics from the integration for the detailed report. | Yes |
| Device CPU, Device temperature, Device memory | sensor | Device CPU shows the load averages as attributes (`load_1m_percent` … `load_average_15m`, not recorded). Memory disabled by default. | Yes |
| Learn hum filter | button | Press once while the door is quiet. The station measures about 20 seconds of audio. A successful measurement selects **Learned**. | Yes |
| Hum profile | sensor | When the filter was learned. Unknown until the first successful measurement. Attributes include the fundamental frequency, highest filtered frequency and measured reduction. | Yes |
| Station started | sensor | Diagnostic: when the station started last. | Yes |
| Flash writes since start | sensor | Diagnostic: what the station wrote to its flash since its last start. Attributes `written_since_agent_start_bytes` and `overlay_ram_bytes` (memory that the integration's changes to the station's files take). | Yes |
| Wi-Fi signal | sensor | Signal in dBm. Attributes: `frequency_mhz`, `band`, `transmit_rate_mbps`, `receive_rate_mbps`. | Yes |
| Video messages, Text memos, Voice memos | sensor | Counts and latest item. With a speech-to-text entity chosen under **Configure > Speech and AI**, Video messages also has `latest_message_transcript` and `latest_message_transcribed_at`. | No |
| Home call active | binary sensor | On during a Home Call. | Yes |
| Screen on | binary sensor | On while the display is lit, including when dimmed or kept awake by a call. Unavailable if the monitor cannot confirm its state. | After the display activation |
| Display | event | Fires `wake` when the screen changes from off to on. Use **Display woke up** as the automation trigger. | After the display activation |
| Open Smart Home on display | button | Opens the configured pages without changing the default page. An incoming call takes priority. | After the display activation |
| Forwarding | select | Smartphone, Home Assistant, Blocked. Ringing HA alongside the manufacturer's app is an optional setting under Smartphone, not a fourth mode. | Yes |
| Ringer volume | number | `0` to `10`. | After the display activation |
| Outdoor call volume, Indoor call volume | number | Monitor speaker volume for door and intercom calls respectively, `0` to `10`. Only shown for levels the monitor reports. | After the display activation |
| Display brightness | number | Adjusts the lit screen, not the camera. Unavailable in standby. | No |
| Ringer mute | switch | | After the display activation |
| Touch tone | switch | Needs the Display patch. | After the display activation |
| Wi-Fi power save | switch | On: as delivered. Off: the agent keeps the station's Wi-Fi power save off. [Wi-Fi](classe-300x/2-use.md#wi-fi) | Yes |
| Soft busy tone | switch | Configuration. On: a short, soft tone instead of the station's busy and fast beeps. Off: as delivered. [Soft busy tone](classe-300x/2-use.md#soft-busy-tone) | Yes |
| Answering machine | switch | | No |
| Save images | switch | Configuration. The station takes every display image: off, it takes none, also for a ring of an outdoor unit whose switch is on. Saves and shows the station's own images (a ring or view without a named outdoor unit) and the stills of cameras without a device of their own; off also hides the ones already saved, the units' display images included. Attribute `last_failure`. | Yes |
| MQTT bridge | select | Local MQTT: **Off**, **Agent's own** or **Legacy** (fquinto's old bridge). Only one runs at a time. | Yes |
| Stair light, one per activation | button | **Stair light** switches the station's stair light; a stair light activation at another address has a button of its own. The lock of an outdoor unit is that unit's **Door unlock**, not an activation of the station. An item of the station without a name there is named by its type and address, for example **Actuator 25**. An activation of the station at the address of a configured device is on that device. An activation has the attributes `activation_id`, `activation_type`, `address_mode`, `address`, `source` (`config` or `station`) and `unit`. | Yes |
| Reboot, Restart device agent | button | Maintenance. | Yes |
| Reload device display | button | Restarts the station's display. | No |
| Activate display pages, Restore original display | button | Display pages on or off with one reboot. | Classe 100X only |
| Delete latest video message, text memo, voice memo | button | Need the Display patch. | No |

Disabled by default on new installations: **Device memory**, **Wi-Fi signal**,
**Floor bell**, **Text memos**, **Voice memos**, **Flash writes since start**,
**Pager call**, **Restart device
agent**, **Reload device display**, **MQTT bridge** and the three buttons
that delete the latest message or memo. Enable the ones you need on the
device page.

Use **Configure > System and maintenance** for access, discovery, firewall
and removal. Manage display pages under **Display** and media access under
**Calls and forwarding**. If an enabled Classe 300X display patch failed, confirm **Retry
display patch** under **Settings > System > Repairs**.

## Actions

In **Developer tools → Actions**, choose the action, then under **Targets**
choose **Device** and select the monitor, for example **Hallway** or
**Basement**. To answer only calls from the front door, select that outdoor
unit instead of its monitor. When playing a voice memo, select the monitor
that holds the memo as the target and the speaker separately as the media player.
To open a specific door manually, use that outdoor unit's unlock button.

Use `bticino_c300x.<name>`. For display, Home Call, messages and stopping
live video, select the indoor monitor. For a ring, choose the monitor for
all entrances or one outdoor unit for that entrance only. For picture
settings, choose the live camera. The call-specific unlock needs the door
button and the call ID. Use one target, not an area, floor or label.
With multiple monitors always specify the target.

| Action | Does | Main fields |
| --- | --- | --- |
| `unlock_call` | Opens only the confirmed caller's door during that incoming call. Select the unit's **Door unlock** button explicitly, even on a single-station system. A changed call, unknown caller or mismatched door is refused; it never falls back to an ordinary button press. | `entity_id`, `call_id` (both required) |
| `stop_doorbell_video` | Stops the monitor’s live view. To end an answered ring use `hangup_call`. | None |
| `activate_doorbell_video` | Starts live video of the targeted unit, else of the unit of the current call, else of the default unit. For about a minute after an outdoor unit did not answer the station, a new start of that unit is refused with "The outdoor unit did not answer the station's request for its picture", and nothing is sent to the station. | `audio` |
| `answer_call`, `hangup_call` | Answers or ends the current Ring Call; without a ring, `hangup_call` ends a view that Home Assistant started. A call answered from Home Assistant lasts up to three minutes; the station ends it then. A view that the station's display or the manufacturer's app holds is refused with "The station is busy with a call", and nothing is sent. With `call_id`, a call that is over or no longer current is refused, and with an outdoor unit as target a call of another unit; nothing is sent then. Right after a ring a unit target waits until the station has named the calling unit (at most about 1 s). | `call_id` |
| `reply_to_call` | Answers the ringing call, says `message` to the visitor at the outdoor unit with text-to-speech and hangs up ([Quick replies](classe-300x/2-use.md#quick-replies)). Returns `call_id`, `played` and `duration` (seconds of speech). The sentence is made before the call is answered: without a ringing call, without a usable text-to-speech engine or while the station is busy, the call is refused and keeps ringing. Home Assistant must be able to encode the station's codec (PCMU or Speex), otherwise the action is refused before answering (`reply_codec_unavailable`). After the answer the call is always hung up, also when the sentence could not be played. One reply per station at a time, and not during a ring recording. | `message` (required, up to 200 characters), `call_id`, `press_seq` (for an automatic reply to that ring only), `tts_engine`, `language` |
| `receive_visitor` | [Visitor reception](classe-300x/2-use.md#visitor-reception) asks one question on this exact press and selects a fixed response. Requires administrator access, the same encoder as quick replies, FFmpeg and Wyoming speech engines. No voice commands or unlocking. | `call_id`, `press_seq`, `pipeline_id`, `greeting`, `phrase`, `reply`, `fallback` (required; texts up to 200 characters), `listen_seconds` (2–15, default 8) |
| `start_home_call`, `stop_home_call` | Home Call to the station display. | `duration_seconds` |
| `camera_picture` | Reads or sets brightness, contrast or saturation for the current live picture. A change the station confirms is kept for the outdoor unit of the video and set again in its next videos. `reset` forgets the kept values of the targeted unit, else of the unit in the video, and during its video puts back the values the station showed at its start. | `control`, `value` (0-100, steps of 10), `reset` |
| `send_alert` | Shows a notice, speaks a message or signals with the LED. | `message`, [alert options](#notify-fields) |
| `show_display_notification` | Quiet notice on the display. Set `wake_duration` to wake a supported display. | `notification_id`, `title`, `message`, `wake_duration` (0-300 s), `icon` (`info`, `warning`, `calendar`), `priority` (`normal`, `important`, `urgent`), `expires_in` (1-604800 s), `actions` (up to two allowed actions) |
| `dismiss_display_notification` | Removes that notice. | `notification_id` |
| `panel_message` | Shows one line for 12 seconds in the open [Smart Home panel](classe-300x/panel-entities.md#messages-from-home-assistant). A closed panel is refused unless `wake` opens it like **Open Smart Home on display**. Classe 300X only. | `message` (required, up to 48 characters on one line), `wake` (default `false`) |
| `capture_doorbell_call` | Records a clip ([below](#recording-clips)). | |
| `evaluate_ring_analysis` | Checks the transcript of a ring recording (by default the latest) for an exact phrase; needs a speech-to-text entity under **Configure > Speech and AI**. The whole transcript must be the phrase: upper and lower case, punctuation and extra blanks are ignored (`Open the door.` is `open the door`), more or fewer words never match. An unlock requires a recording tied to the confirmed press and entrance. If Home Assistant answered and ended the call, the same press can still be used briefly, provided no other call has started. An on-demand recording, another entrance or a newer press cannot unlock. | `expected_phrase` (required), `capture_path`, `decision_path`, `unlock_on_match` |
| `play_message` | Plays the latest video message or voice memo. Classe 300X only. | `message_type` (`video_message` or `voice_memo`), `media_player_entity_id` |
| `write_text_memo` | Writes a text memo. Classe 300X only; not during a call. | `text`, `read` |

Door, stair light, activations, deleting the latest
message or memo, reboot and display reload are buttons: press them with
`button.press`. Also: the Notify action (`notify.send_message`) and
`tts.speak` on the **Speaker**.

**Permissions for these actions:** non-admin users need control of the
station's doorbell camera for video and calls, `reply_to_call` included.
`receive_visitor` is admin-only. `unlock_call`
requires control of the specific door button; camera access is not enough.
The remaining integration actions in the
table require an admin when called by a user. See also
[stored media access](../SECURITY.md#stored-media-access).

**Saved camera history:** Reading the unfiltered archive requires read access
to the indoor station's **Doorbell camera**. It can include media from any
entrance or configured camera on that station. A reader with access only to
an entrance or a named camera can read only that camera's history through
the integration: both listing and playback require its exact camera permission
and the same `unit_id` or `source_id` filter. Only files whose source was
established at capture appear there; older files without that evidence stay
in the station archive. This does not change the HA media browser's permissions.

## Notify Fields

For a simple message, use `notify.send_message` with the monitor's
notification entity. Sending from a user account requires admin access. For additional options use `bticino_c300x.send_alert`,
target the monitor and put the following fields directly in `data` with
`message` and an optional `title`.

| Field in `data` | Values |
| --- | --- |
| `display`, `tts`, `led` | `true` or `false`; at least one `true`. |
| `severity` | `info` (default), `warning`, `error`. |
| `wake_duration`, `sound_duration` | 0-300 s, default 30. Only with `display`. |
| `expires_in` | 1 s to 7 days, default one hour. |
| `notification_id` | Optional; the same ID replaces a notice. |
| `tts_engine`, `language` | Only with `tts`. Defaults come from **Configure > Speech and AI**. |

- `title` up to 80 characters, `message` up to 500.
- With `display` and `tts` there is no tone.
- With only `tts` nothing is stored, so `severity`, `expires_in` and
  `notification_id` are refused.
- `led` needs a station with a message LED.
- Popup, wake and tone only appear on the station's home page or Home
  Assistant page, never during a call or on the Alarm page.
- Without any switch the call works as `display` and also lights the LED.
- A call with a `mode` field is refused; use the switches.
- Classe 100X: only `display`, without `sound_duration`.

## Recording Clips

`bticino_c300x.capture_doorbell_call` records 1-15 seconds.
Audio is on by default. Check [recording permissions](../PRIVACY.md#video-and-audio)
or set `include_audio: false` for video only.

| `capture_mode` | Starts from | Call |
| --- | --- | --- |
| `ring` (default) | A ringing Ring Call. | With `include_audio` (on by default) or `announcement_path` the call is answered first. |
| `on_demand` | No ring; the camera must be free. | Never answers or hangs up. |

A `ring` recording with audio also runs while cards show the ring. It is
refused, and the call keeps ringing, when a card listens or talks, when the
call is answered already and watched, or when three clients show the ring.

`announcement_path` needs a station that runs the PCMU audio codec
([Audio codec](classe-300x/2-use.md#audio-codec)): Home Assistant sends the
announcement in the station's codec and cannot encode Speex. On a station
that runs Speex the announcement is not played and the action ends with an
error.

```yaml
- action: bticino_c300x.capture_doorbell_call
  data:
    capture_mode: on_demand
    duration_seconds: 5
    include_audio: true
  response_variable: capture
```

- MP4 files go to `/media/c300x/`; WAV audio, three JPEG frames and metadata
  to `/media/c300x/captures/<capture_id>/`.
- Output paths must stay below `/media/c300x/`.
- The response holds `capture_id`, `metadata_path`, `output_path` and, with
  audio, `raw_wav_path`. Use these paths in later steps.
- With a speech-to-text entity chosen under **Configure > Speech and AI**, a `ring`
  recording with audio is [transcribed](classe-300x/2-use.md#transcription):
  the action returns after the transcript (at most 60 seconds later), and the
  response and the metadata file also hold `transcript` and
  `transcribed_at`. They are missing when nothing was understood.
- One recording per station at a time. MP4 files are never deleted
  automatically.

## Visitor Image Failures

The station's **Save images** switch shows the cause of the last failed
image as **Last failure** (attribute `last_failure`):

| Code | Shown as |
| --- | --- |
| `snapshot_unavailable` | Display picture could not be read |
| `snapshot_throttled` | Requested too soon after the previous image |
| `invalid_snapshot_size` | Station rejected the image size |
| `invalid_image` | Station delivered an invalid image |
| `agent_unreachable` | Device agent not reachable |
| `agent_error` | Device agent reported an error |
| `save_failed` | Home Assistant could not save the image |

## Speaker Results

The **Speaker** attribute `last_result`:

| Value | Meaning |
| --- | --- |
| `played`, `stopped` | Finished, or stopped with **Stop**. |
| `preempted` | Ended by a door call or a camera view. |
| `device_busy` | Not started: the station was using its speaker. |
| `not_played` | The agent did not take the sound. |
| `sound_path_failed`, `play_failed` | The station could not switch on the speaker or play. |
| `failed` | Broke off for another reason. |
| `unknown` | The agent could not be asked. |

## Assist Satellite

A Classe 300X is an Assist satellite where its agent reports the microphone
and the **Speaker** exists; a Classe 100X is not. It has no wake word: it
listens after a press. How to use it:
[Classe 300X: Use](classe-300x/2-use.md#assist).

- **Talk to Assist** opens the microphone. Speak; when you stop, the
  microphone closes, at the latest after 20 seconds. The answer comes over
  the station's speaker, in turn with other sounds. The first 0.2 seconds
  are not heard: the microphone clicks when the station switches it on.
- **Talk key on the display:** with the display pages on, a tap on the
  house symbol next to the power button of the station's home page does
  the same as **Talk to Assist**. A green dot at the symbol means the
  station listens, a grey dot that the assistant is thinking or answering;
  without a dot the station is ready. A tap while it listens closes the
  microphone and the assistant takes what was said until then; a tap while
  it thinks or answers does nothing. The dot turns green right after the
  tap, while the microphone is still being opened; a further tap until it
  is open does nothing, and after a tap the station cannot follow (the
  reasons of a refused press below) the dot goes out again. While the symbol has its
  yellow mark, the tap opens the **Integration** tab instead, as on a
  station without Assist.
- **Assistant** selects the Assist pipeline, **Finished speaking detection**
  how long a pause ends what was said. Without the selects the preferred
  pipeline and the default are used.
- **Listening tone** (on by default): the station plays a short tone right
  before the microphone opens and right after it closes, so you hear when
  to speak. It applies to every time the station listens. Home Assistant
  keeps the setting; nothing is written to the station.
- When the assistant answers with a question, the microphone opens again
  once the answer has been played to its end, for at most 20 seconds, and
  what you say continues the conversation. A ring, a call or a camera view
  ends the conversation instead.
- `assist_satellite.announce` plays a message. `assist_satellite.start_conversation`
  and `assist_satellite.ask_question` play theirs and then open the
  microphone without a press.
- **A door call always wins.** A ring, a call or a camera view closes the
  microphone at once; what was said until then is still taken.
- A press is refused with a message that says why: the station still
  listens or answers, plays a sound, rang less than a minute ago, shows a
  camera view or runs a call, or uses its microphone or speaker itself.
- After a conversation the answer waits until the station has its sound
  path back, a few seconds after a door call.
- Wake words cannot be configured.

The **Assist satellite** attribute `last_result` says how the last capture
ended:

| Value | Meaning |
| --- | --- |
| `closed`, `stopped` | Home Assistant had heard enough. |
| `completed` | The station listened for the full 20 seconds. |
| `yielded` | The station took its sound path: a door call, a view or its own sound. |
| `device_busy` | Not started: the station was using its sound path. |
| `sound_path_failed`, `capture_failed` | The station could not switch on the microphone or record. |
| `timeout`, `failed` | The capture did not end as expected. |
| `unknown` | A result this version does not know. |

## Events

For a device trigger, choose the monitor for all entrances or an outdoor
unit for that entrance only. **Call answered** can filter by source.
**Missed call** fires once a missed ring is confirmed, not when Home
Assistant loads the visitor history.

For a ring, trigger on the event entities: the outdoor unit's **Doorbell
ring event** to know which unit rang, the **Station ring** for the fastest
reaction. Both carry the same `call_id`.

```yaml
triggers:
  - trigger: state
    entity_id: event.front_gate_doorbell_ring_event
    not_from: unavailable
    not_to: [unavailable, unknown]
actions:
  - action: bticino_c300x.answer_call
    target:
      entity_id: event.front_gate_doorbell_ring_event
    data:
      call_id: "{{ trigger.to_state.attributes.call_id }}"
```

| Event entity | Fires | Attributes |
| --- | --- | --- |
| Station ring | `ring` when any outdoor entrance calls. | `call_id`, `unit`, `unit_name` (when already identified), `press_seq`, `last_ring_at`, `camera_entity_id` |
| Floor bell | `ring` once per press of the wired floor bell, not on release. | No call or outdoor unit |
| Doorbell ring event (outdoor unit) | `ring` when the station names the calling unit. | `call_id`, `unit`, `unit_name`, `attribution`, `press_seq`, `last_ring_at`, `camera_entity_id` |
| Door (outdoor unit) | `opened` when the door opener activates. This is not a door contact. | `source`; `call_id` while the unit has a call |
| Stair light (station) | `activated` with each reported stair light press. With **Stair light on time** enabled, `deactivated` at the end of that address's timer. | `address`; `source` on activation; `stair_light_on` (only with timed tracking) |
| Intercom call (station) | `incoming` or `outgoing` when an intercom call starts, `peer_identified` when the other indoor unit becomes known after the start (the caller of an incoming call, or the unit that answered a general call), `answered`, `ended`. | `direction` (`incoming`, `outgoing`), `kind` (`internal`, `external`, `general`, `pager`; empty when the station did not show it), `requested_kind` (`external` when the station made an external call as an internal call because no apartment interface answered, shown once the call is answered; else empty), `peer` (address of the other indoor unit, `18#2` for an external one; empty while not known), `phase` (`ringing`, `answered`, `ended`), `answered`, `reason` (of the end: `end_frame`, `station_idle`, `timeout`) |

On a shared bus, another apartment's door opener or stair light activity can
appear in your log. Under **Configure > Doors and lights > Event filters**, enable
**Only local door unlock events** or **Only local stair light events** to
report only commands observed at this monitor. Both filters are off by
default. They also affect automations and estimated light timers. If the
monitor misses a command, the filter can hide a local event too.

The `source` attribute describes the command path, not who pressed the button:
`station` (including the HA card), `service` (including the manufacturer's
app), or `agent` (a reported agent activation). The filters hide `bus`
(no matching local command observed) and `unknown` (missing or ambiguous
information). Do not use this attribute to authorize access.

For a notification at the apartment door, select the indoor station's
**Floor bell** event, not an outdoor unit's **Doorbell ring event**.
Use that event in a separate automation. The ring blueprints handle calls
from outdoor units; the floor bell has no call to answer or video to record.

Set **Stair light on time** under **Configure > Doors and lights > Stair
light address** to match your installation's
light timer (1 to 3600 seconds; 0 is the default). Presses from the station,
the manufacturer's app or Home Assistant restart the estimate for that
address only. The corresponding button exposes `stair_light_on` when its
address is known.
The doorbell card highlights the active button, and a station dashboard tile
using the button's state secondary line shows On or Off. This is an estimate,
not light feedback: it does not change the physical timer or send an off
command. Reloading the integration clears active estimates.

`attribution` is `caller_frame` when the station named the unit, or
`default_fallback` when it did not within one second and the default unit
was assumed. `press_seq` counts the visitor's presses within one call,
starting at 1.

Home Assistant fires `bticino_c300x_agent_event_received` for station events
and confirmed missed calls, with `event_type` (a key from the table below), `entry_id`,
`device_id` (the outdoor unit's device, else the station's; `null` until the
agent update Repair has run), `unit`, `call_id`, `event_at` and `data`. The logbook shows each station event on its
device.

| `event_type` | When |
| --- | --- |
| `doorbell_pressed` | Someone rang. |
| `floor_bell_pressed` | The wired floor bell was pressed; no call and no outdoor unit. |
| `star_key_pressed`, `star_key_released` | The monitor's star key was pressed or released; neither event belongs to a call. |
| `call_caller_identified` | The station named the unit that rings. |
| `call_answered`, `call_view_started`, `call_ended` | A call was answered (`data.answered_by`: `ha`, `display`, `app` for a remote answer, `station` when unclear, or `answering_machine`), a view started, a call ended (`data.reason`: `hangup`, `media_closed`, `superseded`, `station_idle` or `timeout`). |
| `call_missed` | The visitor history confirmed an unanswered ring. `data.visit_id` identifies the visit, `data.press_seq` the press and `data.at` the ring time in Unix seconds. `event_at` is the confirmation time. |
| `station_call_state` | The station's own call state changed (`data.state`, `data.code`). |
| `intercom_call` | An intercom call started, was answered or ended, or its other unit became known (`data.phase`, `data.direction`, `data.kind`, `data.requested_kind`, `data.peer`, `data.answered`, and `data.reason` once ended). The **Intercom call** event entity is the trigger for automations. |
| `outdoor_units_changed` | The station's outdoor units changed. |
| `door_opened`, `door_closed` | The door contact of an outdoor unit changed. |
| `doorbell_view_requested`, `doorbell_media_closed` | The camera view started or ended. |
| `home_call_started`, `home_call_answered`, `home_call_ended` | Home Call steps. |
| `door_unlock_started`, `door_unlock_ended` | Door unlock, whatever opened it. |
| `stair_light_activated`, `stair_light_released` | Stair light. |
| `activation_executed` | An activation ran. |
| `ringer_muted`, `ringer_unmuted`, `ringer_volume_changed` | Ringer changed. |
| `smartphone_forwarding_changed` | Forwarding changed (`mode`). |
| `display_touch_tone_changed` | Touch tone changed. |
| `answering_machine_messages_changed`, `memos_changed` | Messages or memos changed. |
| `agent_restarted` | The agent restarted. |

Start values and reconnects only update the entities; they fire no event.

### Call outcome by entrance

Each outdoor unit has a **Call outcome** event entity. Use **Answered** for pickup, **Ended** for the end of a doorbell call and **Missed** for an unanswered call confirmed by visitor history. An ended call alone does not mean a missed call. Camera views and calls without a confirmed entrance do not trigger this entity.

Match `call_id` and `press_seq` to the ring. `duration_ms` measures time from that press to pickup or the end of the call, not talk time. `answered_by` identifies who answered when known; `reason` describes why the call ended.

### Wi-Fi filter for multiple monitors

If monitors keep exchanging LLC-XID responses and Wi-Fi traffic stays high
when idle, open **System and maintenance > Advanced settings**. Select
**Wi-Fi filter for multiple monitors (LLC-XID)** and finish with **Done**.
The filter is optional and off by default. It is offered only on matching
Classe 300X 1.7.19 or 2.0.2 and Classe 100X 1.5.8 kernels, not on 3.0.6.

Home Assistant sends the matching external kernel module to the monitor.
The agent checks it before loading it and again at startup. The filter
drops all Wi-Fi LLC-XID responses to the null service address, including
legitimate ones. It does not filter IP traffic. Leave it off unless you
have identified this problem. Clear the option and choose **Done** to
unload and remove the module. Neither change needs a restart. Linux keeps
its external-module flag until the next reboot.

### Using more than one indoor monitor

If waking one monitor prevents another from starting video, open **Configure >
System and maintenance > Advanced settings** and turn on **Release the video
channel while the screen is on** on the monitor that holds the channel. The
default is off. This setting does not allow simultaneous camera sessions.

Supported: Classe 300X 1.7.19, 2.0.2 and 3.0.6, and Classe 100X 1.5.8.
Tested on a station with 1.7.19: another monitor starts video while its screen
is on. On 2.0.2, 3.0.6 and the Classe 100X it is not yet tested on a device.
Return to the main menu and choose **Done** to save. A change restarts the
station when idle. If it is busy, finish the call or stream and retry.
Let the screen go dark once before testing. To undo, turn the option off
and choose **Done** again.
