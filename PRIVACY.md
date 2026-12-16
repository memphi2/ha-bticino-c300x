# Privacy Notice

## Local Data Flow

The integration is designed for local Home Assistant use. Normal operation sends
device events from the native C300X agent to Home Assistant webhooks and sends
Home Assistant service requests back to the local agent.

The project maintainers do not operate a service that collects or receives
device data. Optional speech and image description features can send data to
a service you select: see [Video and Audio](#video-and-audio).

Opening or refreshing **Devices and functions** requests inventory from the
local station. The agent returns function types, display names and addresses,
not the raw configuration archive or camera credentials. Viewing this
overview does not write to the station or start a background inventory scan.

### Smartphone Ring Forwarding

**Smartphone** forwarding uses the station's existing route to the
manufacturer's service. Turning on **Also ring Home Assistant when
forwarding to the smartphone** adds a local HA recipient; it does not
replace that service or make smartphone forwarding local-only. The service
can still receive the station's call identifiers, smartphone recipient
information and session description, including offered media addresses.
The [setting is optional and off by default](docs/classe-300x/2-use.md#ring-both-destinations).

In an offline replay,
the simulated service received the smartphone invitation even with no HA
recipient registered. With a registered HA recipient the proxy sent it a
separate local invitation. No tested HA SIP username, contact, address or
dialog tag appeared in the complete messages received by the simulated
service. This checks station-side SIP signalling for that route, not a
live handset, manufacturer telemetry, media delivery or cloud retention.

## Data Stored by Home Assistant

Home Assistant may store:

- Config entry values such as host, port, feature choices, and tokens.
- Entity state history if the recorder is enabled.
- Diagnostics generated through Home Assistant.
- Optional dashboard action configuration supplied by the user.
- A mapping from config-entry IDs to reserved Notify action names in
  `.storage/bticino_c300x_notify_names`. It contains no notification text or
  credentials. Permanently removing an entry removes its reservation; an empty
  file can remain after removing the final entry.
- Visitor images in the configured HA media directory. The per-device **Save
  images** switch is on by default: a ring or active video session requests one
  image after 3 seconds, and images expire after 14 days. Delay and retention
  are configurable; storage is limited to 1,000 images and 128 MiB per device.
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

When a notice lights the station's message LED (the `led` switch, or a call
without switches), the LED receives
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
- One-time backups of original QML and firewall files when those maintenance
  features are explicitly used.
- On a Classe 300X with a door level above Stock: its own version of
  `/home/root/demo/Audio_State.sh`, after a backup of the original. Stock or
  removing the agent puts the original back.

Message and memo delete actions modify the corresponding local device data by
design.

Visitor-image capture does not create images or temporary files on the C300X.
The agent reads the active video framebuffer into bounded memory and transmits
it to HA. HA performs JPEG conversion and storage. Capture does add bounded
device CPU, RAM and network activity.

## Video and Audio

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
camera snapshots as sensitive local data.

Stored video and voice-message playback uses a RAM-only cache in Home Assistant
for up to 30 seconds. It is not written to the device or disk.

Speech and other sounds for the device's speaker are made in Home Assistant.
The text of a spoken notification goes to the text-to-speech engine selected
in Home Assistant: a cloud engine sends it to its provider, a local engine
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

### Visitor Image Description

If you choose an AI Task entity under **Configure > AI**, Home Assistant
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

If you choose a speech-to-text entity under **Configure > AI**, Home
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
