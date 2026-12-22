# Privacy Notice

## Local Data Flow

The integration is designed for local Home Assistant use. Normal operation sends
device events from the native C300X agent to Home Assistant webhooks and sends
Home Assistant service requests back to the local agent.

The project maintainers do not operate a service that collects or receives
device data. Optional speech and image description features can send data to
a service you select: see [Video and Audio](#video-and-audio). The optional
[online street maps](#online-street-maps) of the Smart Home panel, off by
default, load map tiles from OpenStreetMap.

Opening or refreshing **Doors and lights > Device inventory** requests inventory from the
local station. The agent returns function types, display names and addresses,
not the raw configuration archive or camera credentials. Viewing this
overview does not write to the station or start a background inventory scan.

### Sent to the Station

- **Notifications:** the title and text of a notification for the station's
  display (`notify.send_message`, a display alert from
  `bticino_c300x.send_alert`, or a quiet display notification) go
  to the station and are shown on its display, readable by anyone at the
  station. The agent passes them to the display without writing them to the
  station's storage. See
  [Notifications](docs/classe-300x/2-use.md#notifications-on-the-station).
- **Agenda page:** while the agenda page is on, Home Assistant sends the
  station the next events (up to five within seven days) of the calendars you
  picked: start and end, the event title (at most 100 characters) and the
  calendar's name. The station shows them on its display. See
  [Agenda](docs/classe-300x/3-display.md#agenda-leave-home-and-situations).
- **Display pages:** while **Home Assistant pages on the display** is on, the
  display asks Home Assistant through the agent for its pages: names and states
  of the entities you placed on them, the alarm state, energy values, the
  weather, situations and the Leave home page. The station shows them on its
  display, readable by anyone at the station. See
  [Station display](docs/classe-300x/3-display.md).
- **Visits on the monitor:** the visits page of the display pages (QML) is
  off by default. The Smart Home panel shows its visitor page by default;
  switch it off under **Configure > Display > Smart Home > Visitor history**.
  When shown, anyone at the monitor can see the latest 12 visits, including
  times, known entrances, call outcomes and available photos, and in the
  Smart Home panel also play saved recordings with their sound. The display fetches photos over
  local HTTP. Anyone with a signed image address can read that image while
  it remains on the enabled page. Treat these addresses as private.
- **Smart Home panel:** in the **Smart Home panel (App)** display mode, Home
  Assistant sends the station, over the agent connection in your local
  network, what the panel shows: the names, states and pictures of the
  entities placed on it, camera video and sound, calendar events, to-do
  items, visitor photos and recordings, and the locations of the people and
  devices on its map. This connection is not encrypted: anyone who can read
  your local network traffic can read this data. Codes typed on the monitor,
  for example for a lock or an alarm, travel over the same connection to
  Home Assistant. Anyone at the monitor can see what the panel shows.
  The microphone key in the panel's header, on unless **Assist in Smart
  Home** is off, opens the station's microphone for Assist after a tap; the
  recognized words and the answer travel over the same connection and are
  shown on the monitor. **Talk** in the camera view of a C3X2 entrance sends
  the station's microphone to that entrance.
  Tapping a person or device tracker tile shows its current location to
  anyone at the monitor if coordinates are available; this detail view
  omits trails. Map page cards can also show location trails and charts
  from the Recorder history. With **Online street maps** on, opening a map
  also tells the OpenStreetMap Foundation the area shown; see
  [Online street maps](#online-street-maps).
  The Energy page's **Live power flow** view shows the names and readings
  of the devices in the Home Assistant Energy dashboard, also those not
  placed on the panel; switch the view off under **Configure > Display >
  Smart Home > Energy**.
  A message sent with `bticino_c300x.panel_message` or the **Smart Home
  message** entity travels over the same unencrypted connection, is shown
  for a few seconds to anyone at the monitor and is not stored.
  **Allow editing on the wall display** is on by default: while it is on,
  anyone at the monitor can find Home Assistant entities, add them to the
  panel and operate them. Switch it off under **Configure > Display > Smart
  Home**. Locks and alarms can be operated only if they are on the panel's
  **Permissions** list (**Configure > Display > Permissions**); door release
  buttons, garage doors and anything offered as a button, switch, cover or
  script are not protected that way. Hiding a page
  is no access restriction. The panel's own texts are German when Home
  Assistant's language is German and English otherwise. See
  [Smart Home panel](SECURITY.md#smart-home-panel).
- **Picture tiles:** a camera or image entity on the display pages is shown
  as a scaled still that the display loads from Home Assistant. Its address
  is signed with the entry's secret and needs no login: whoever has it can
  load the picture wherever Home Assistant can be reached, for a camera until
  Home Assistant renews the camera's access token, after a few minutes, and
  for an image entity until its next picture.
  See [Picture tiles](SECURITY.md#home-assistant-service-permissions).
- **Live camera view:** for a camera tile with a **Live stream address**,
  Home Assistant sends the agent the camera's RTSP address, which can contain
  its user name and password. The agent keeps the address in memory only and
  never passes it to the display, the log or the diagnostics. It reads the
  stream itself and shows the picture on the station's display; the display
  gets only the camera's name.
- **Renderer mode:** the monitor shows
  your Home Assistant dashboard as drawn by the separate
  [renderer](docs/classe-300x/3-display.md#home-assistant-dashboard).
  Anyone at the monitor can see the selected dashboard and, if touch is
  enabled, operate its controls with the renderer's permissions. The station
  agent relays touch coordinates and gestures to the paired renderer over
  HTTPS. Check the media addresses separately: `rtsps://` and `https://`
  encrypt video and stills. Plain `rtsp://` and `http://` do not.
- **Integration tab:** the display's **Integration** tab shows the Home
  Assistant address the station uses, the Home Assistant instance name and the
  integration version.
- **Network announcement:** the agent announces itself in the local network
  over mDNS (on by default) with the station id as host name and id, the
  station's name and the agent version. The station id is formed from the
  station's Wi-Fi MAC address. Every device in the same network segment can
  see the announcement. An administrator can turn it off under
  **Configure > System and maintenance > Network > Agent mDNS discovery**.

### Online Street Maps

**Online street maps** (**Configure > Display > Smart Home > Header and
display**) is off by default. Without it, panel maps show a location grid
or the tiles you place in Home Assistant's configuration folder, and no map
request leaves Home Assistant.

When you turn it on, Home Assistant downloads the map tiles a map needs
from OpenStreetMap's tile server `tile.openstreetmap.org` over HTTPS
whenever a map page or the location of a person or device tracker is shown
in the panel, and when you move or zoom that map. Each request names a tile
of the visible area, so the OpenStreetMap Foundation, which runs the tile
server, learns the approximate area shown, which can be your home or the
place where a person is, together with Home Assistant's public IP address,
the time and a user agent naming this integration and its version.
Names, exact marker coordinates and location trails are drawn in Home
Assistant and are not sent. The station itself makes no request.
Home Assistant keeps up to 256 tiles (12 MiB) in memory, shared by all
panels, until newer tiles replace them or Home Assistant restarts, and
stores none on disk. Map pages set to use local tiles never use the online map, even if a
tile file is missing. OpenStreetMap's
[privacy policy](https://osmfoundation.org/wiki/Privacy_Policy) and
[tile usage policy](https://operations.osmfoundation.org/policies/tiles/)
apply; the map shows the required "© OpenStreetMap contributors" credit.

### Smartphone Ring Forwarding

**Smartphone** forwarding uses the station's existing route to the
manufacturer's service. Turning on **Also ring Home Assistant when
forwarding to the smartphone** adds a local HA recipient; it does not
replace that service or make smartphone forwarding local-only. The service
can still receive the station's call identifiers, smartphone recipient
information and session description, including offered media addresses.
The [setting is optional and off by default](docs/classe-300x/2-use.md#ring-both-destinations).

In a test with a simulated cloud service,
the simulated service received the smartphone invitation even with no HA
recipient registered. With a registered HA recipient the proxy sent it a
separate local invitation. No tested HA SIP username, contact, address or
dialog tag appeared in the complete messages received by the simulated
service. This checks station-side SIP signalling for that route, not a
live handset, manufacturer telemetry, media delivery or cloud retention.

## Data Stored by Home Assistant

Home Assistant may store:

- Config entry values such as host, port, feature choices, and tokens.
- Entity state history if Recorder is enabled. **Active session** can
  include the current and previous call or view, entrance, call ID,
  timestamps, answer source, duration and end reason. These data can
  reveal when someone was at home, even with **Save images** off.
- Diagnostics generated through Home Assistant.
- Optional dashboard action configuration supplied by the user.
- The **Monitor** notification entity records the time of its last successful
  `notify.send_message` call, not the title or message. Automation traces may
  still contain the action data. Older installations may retain
  `.storage/bticino_c300x_notify_names` with entry IDs and former action names.
  The integration no longer reads or writes that file.
- Visitor images in the configured HA media directory. The per-device **Save
  images** switch is on by default: a ring or active video session requests one
  image after 3 seconds, and images expire after 14 days. Delay and retention
  are configurable; storage is limited to 1,000 images and 128 MiB per device.
- Per-entry picture values in HA's private `.storage`
  (`bticino_c300x.<entry_id>.picture`): the brightness, contrast and
  saturation you set for each outdoor unit, so they can be set again for its
  next video. Removing the integration entry removes this file.
- Per-entry media-history metadata in HA's private `.storage`: ring times and
  outcomes and links to existing images and clips, kept as long as the image
  retention; an expired entry does not delete its MP4. Removing the integration
  entry removes this metadata, not media or backups. Details:
  [Visitor images](docs/classe-300x/2-use.md#visitor-images).

Turning **Save images** off prevents new captures and hides previews, but does
not delete existing images. Retention cleanup runs while the integration is
loaded, including while the switch is off. Images are served through
authenticated HA endpoints, not a public `www` path; who can open them is set
out in [Stored Media Access](SECURITY.md#stored-media-access). Local filesystem
copies and backups remain subject to your own access and backup policy.

Diagnostics redact secrets and avoid exposing callback URLs or token values.
They do contain the times of the last 40 call and video events since Home
Assistant started (for example a ring, a view start or an end), with their
state and session counts but no names, numbers or images. These times can
show when someone was at the door, so check them before you share
diagnostics.

When a notice lights the station's message LED (`notify.send_message`, or
`bticino_c300x.send_alert` with `led: true` or no channel switches), the LED receives
only the unread state, never the notification text; see
[Notifications](docs/classe-300x/2-use.md#notifications-on-the-station).

The live text-memo sensor can expose the latest memo text to authorized Home
Assistant clients. Its `latest_text` attribute is excluded from Recorder
history. Text already in Recorder history, copied by automations, exported in
logs or retained in backups is not removed.

Deleting a message or memo on the C300X does not delete Home Assistant history,
exports, optional local ring recordings, or backups. Manage those copies through
Home Assistant's Recorder retention settings and your backup policy. No automatic
history purge or backup deletion is performed by this integration.

## Data Stored on the Device

The native agent may store:

- Its local JSON config.
- Event subscription metadata and token fingerprints.
- The changes it lays over the station's files at each start, such as the
  display pages, the firewall rules or, with a door level above Stock, the
  station's audio script. Its storage holds these changes, not copies of the
  station's files; turning a feature off or removing the agent takes these
  changes away.

The **Home Assistant media user** is not laid over: it is written into the
station's own call settings in `/etc/flexisip/users/`: a SIP account for Home
Assistant with a hashed password in `users.db.txt`, its line in
`accounts.txt` and its call route in `route_int.conf`. **Settings > System > Repairs > Restore original call routing** removes only the smartphone forwarding to Home
Assistant, the agent's call routing change and the name the display shows for
the account. **Remove device agent** also takes out the smartphone forwarding.
The SIP account, its `accounts.txt` line and its `route_int.conf` entry stay
on the station until the station is reset; see
[Remove the Device Agent](docs/classe-300x/5-update-and-removal.md#remove-the-device-agent).

Message and memo delete actions modify the corresponding local device data by
design.

The Smart Home panel program is uploaded by Home Assistant into the station's
RAM only and runs from there. It writes nothing to the station's storage; a
restart of the station removes it.

Visitor-image capture does not create images or temporary files on the C300X.
The agent reads the active video framebuffer into bounded memory and transmits
it to HA. HA performs JPEG conversion and storage. Capture does add bounded
device CPU, RAM and network activity.

## Video and Audio

**Learn hum filter** measures the door microphone locally for about 20
seconds. The measurement itself does not save an audio file. Home Assistant
stores the resulting frequency profile and the time of the measurement in
the monitor's Home Assistant config entry options.

**Before recording:** Check that you may record people at your entrance.
Get any required consent before recording conversations or sending audio
to a transcription service. If you are unsure about recording sound, turn
off **Include audio** in the [Ring capture blueprint](docs/classe-300x/2-use.md#recording-a-ring)
or set `include_audio: false` in the capture action.

Stored answering-machine videos, voice memos and local Ring Capture MP4 files
can be played by any authenticated Home Assistant user; see
[Stored Media Access](SECURITY.md#stored-media-access).

Doorbell camera handling is local to the device, the native agent, and Home
Assistant. Users should still treat video/audio streams and Home Assistant
camera snapshots as sensitive local data. Unless you set an RTSP user name and
password in the agent, any device in your local network can play the door
camera's video and sound from the agent's RTSP port; see
[RTSP Access](SECURITY.md#rtsp-access).

Stored video and voice-message playback uses a RAM-only cache in Home Assistant
for up to 30 seconds. It is not written to the device or disk.

Speech and other sounds for the device's speaker are made in Home Assistant.
With `tts: true`, `bticino_c300x.send_alert` sends the message to the
text-to-speech engine selected in the action or in Home Assistant:
a cloud engine sends it to its provider, a local engine
keeps it in your network. The converted sound is sent to the device as a
temporary file that is removed when the sound has ended. See
[Speaker Announcements and TTS](docs/classe-300x/2-use.md#speaker-and-announcements).

A [quick reply](docs/classe-300x/2-use.md#quick-replies) to a visitor is made
the same way: its sentence goes to the text-to-speech engine, and the sound
goes from Home Assistant to the station during the call. Nothing of it is
stored.

Where the station is an Assist satellite, its microphone is open only after
a press of **Talk to Assist** or a tap on the talk key of its display (the
house symbol of the home page), after Home Assistant itself starts a
conversation or asks a question (`assist_satellite.start_conversation`,
`assist_satellite.ask_question`), or after an answer with which the
assistant asked something back, each time for at most 20 seconds and never
for a wake word. The sound goes from the station to Home Assistant and there
to the Assist pipeline you selected: its speech-to-text, conversation and
text-to-speech engines get the sound, the recognized text and the answer, in
your network or at their provider, as you set them up. The integration does
not store the sound or the text; **Download diagnostics** contains only the
microphone's state and how the last capture ended. Home Assistant's own
Assist debug view keeps its recent runs with their text. See
[Assist Satellite](docs/reference.md#assist-satellite).

### Visitor reception

Only when you run [visitor reception](docs/classe-300x/2-use.md#visitor-reception),
the selected Assist pipeline's Wyoming speech synthesizer receives the
greeting and both fixed replies. Its Wyoming speech recognizer receives
up to 15 seconds of the visitor's audio. Use trusted servers on your network
and check their logging and retention settings. Inform visitors before
listening. The integration does not save that audio or transcript or send
the answer to a conversation agent. Automation traces may include the
configured texts, phrase, call identifiers and whether the phrase matched.

### Visitor Image Description

If you choose an AI Task entity under **Configure > Speech and AI**, Home Assistant
sends the saved visitor image of each ring, with the instructions, to that
entity: a cloud entity sends them to its provider, a local one keeps them in
your network. Nothing is sent while no entity is chosen, and nothing but the
image of a ring. The answer, one sentence, is kept with the ring in the
media-history metadata until the image expires, and shown by the **Visitor
description** sensor and the card; with the recorder enabled, the sensor's
history keeps it as long as your Recorder retention.
**Download diagnostics** says only whether an entity is chosen. See
[Visitor Description](docs/classe-300x/2-use.md#visitor-description).

### Transcription

If you choose a speech-to-text entity under **Configure > Speech and AI**, Home
Assistant hands the recorded audio of each ring recording with sound, and
the sound of a new answering-machine video message, to that entity: a cloud
service receives the audio at its provider, a local engine keeps it in your
network. Nothing is sent without a chosen entity, and at most the first two
minutes of a recording or message. The recording stays on disk. The
transcript, at most 500 characters, is kept in the recording's metadata
file, with the ring in the visitor history until its image expires, and for
video messages in Home Assistant's storage until the message is deleted on
the station; the voicemail sensor (**Video messages**) shows the one of the
latest message as an attribute that the Recorder does not keep. A strict
phrase decision also writes the transcript and the expected phrase to a
decision JSON file (normally `analysis/decision.json`). These files and any
backups can reveal what was said at the door. **Download diagnostics** says
only whether an entity is chosen. See
[Transcription](docs/classe-300x/2-use.md#transcription).

## What Is Not Included

The repository intentionally excludes vendor firmware images, extracted
firmware, APKs, generated runtime payloads, third-party controller code, local
device backups, and local secrets.
