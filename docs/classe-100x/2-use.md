# Classe 100X: Use

**Step 2 of 5:** [1. Setup](1-setup.md) | **2. Use** | [3. Station display](3-display.md) |
[4. Troubleshooting](4-troubleshooting.md) | [5. Update and removal](5-update-and-removal.md) | [Reference](../reference.md)

This page lists what works on a Classe 100X and where it differs from the
Classe 300X.

## What Works

Everything here is **in test** in
[issue #51](https://github.com/memphi2/ha-bticino-c300x/issues/51).

| Feature | Classe 100X | How to use it |
| --- | --- | --- |
| Card, live video, Ring Call, Home Call, talking | Yes | As on the Classe 300X: [card and calls](../classe-300x/2-use.md#doorbell-card) |
| Forwarding select | Yes | [Forwarding](../classe-300x/2-use.md#video-ring-calls-and-home-calls). To keep the manufacturer's app and also ring HA on a supported route, use the separate [smartphone option](../classe-300x/2-use.md#ring-both-destinations); it is off by default. |
| Outdoor units as devices (Doorbell ring event, Door event, Call sensor, door button, Camera, door contact); Station ring, Stair light event, Station call state | Yes | [Outdoor units](../classe-300x/2-use.md#station-and-outdoor-units) |
| Intercom calls: Intercom call event, **Call** on an intercom, General call and Pager call buttons, Hang up intercom call button | In test | [Intercom calls](../classe-300x/2-use.md#station-and-outdoor-units) |
| Configured cameras and intercoms as devices | When independently addressable | Find them below the indoor station in the integration's **Devices** list. A listing does not add a stream; an internal or external intercom has a **Call** button. [Devices and functions](../reference.md#which-functions-appear) |
| Wired apartment doorbell | When the agent detects its input | Enable **Floor bell** on the indoor station (disabled by default). This is separate from an outdoor unit's ring. |
| Door unlock, stair light, activations | Yes | [Activations](../classe-300x/2-use.md#door-stair-light-and-activations) |
| Visitor images, ring recordings | Yes | [Visitor images](../classe-300x/2-use.md#visitor-images), [Recording a ring](../classe-300x/2-use.md#recording-a-ring) |
| Visitor description by an AI Task entity | In test | [Visitor description](../classe-300x/2-use.md#visitor-description) |
| Transcription of ring recordings by a speech-to-text entity | In test | [Transcription](../classe-300x/2-use.md#transcription). The Classe 100X has no answering machine, so there are no video messages to transcribe. |
| Picture controls | Yes | [below](#picture) |
| Camera quality | Low stream only | [below](#picture) |
| Door level, fine adjustment | Yes, in software | [below](#sound) |
| Ringer volume | After the display activation | [Sound](#sound) |
| Wi-Fi sensors, Wi-Fi power save | Yes | [Wi-Fi](../classe-300x/2-use.md#wi-fi) |
| Ringer mute, touch tone | After the display activation | [3. Station display](3-display.md) |
| Display pages and display notices | After the display activation | [3. Station display](3-display.md) |
| Blueprints | Yes, except speech; the calendar reminder needs the display activation | [Blueprints](../classe-300x/2-use.md#blueprints) |

For calls, use **Doorbell camera** on the indoor station. It follows the
entrance that rings; starting video without a ring shows the default
entrance. For a fixed view, open **Camera** on the outdoor unit. A station
that supports entrance-specific video offers this entity even for a single
default entrance. Both views can use the same physical camera.

An outdoor unit without a camera (audio only) works as on the Classe 300X:
its call and its ring are sound and your microphone, see [outdoor units
without a camera](../classe-300x/2-use.md#station-and-outdoor-units). The
sound takes the same path as with a unit that has a camera (16 kHz Speex on
the station's side).
An outdoor unit does not need its own camera for a [pinned entrance
card](../classe-300x/2-use.md#pinned-entrances). With a stream-capable
entrance, press **Stream** to watch it on the card and **Stop** to close
the picture. For a confirmed call from that entrance, use **Answer** and
**Hang Up** instead. For other sources, choose a [named TVCC or other station
camera](../classe-300x/2-use.md#separate-cameras-and-tvcc). These views
use the station's low stream; the name alone does not prove a camera is wired.
For a timed stair light, set **Stair light on time** under **Configure >
Devices and functions > Stair light address** to match the installation. The card highlights the light after a press; this estimates
how long it is on, without changing the light's timer.

## What Does Not Work

- **Speaker and announcements:** no `tts.speak`, no spoken notices. The
  station has no safe way to play sound that yields to a door call.
- **Quick replies** and an announcement in a ring recording: Home Assistant
  would have to send the sentence in the station's audio codec, Speex, which
  it cannot encode. The card shows no reply buttons and
  `bticino_c300x.reply_to_call` is refused; the call keeps ringing.
- **Assist:** the station is no Assist satellite; there is no **Talk to
  Assist** button and no talk key on the display.
- **Answering machine, video messages, voice memos:** the firmware switches
  the answering machine off on this station.
- **Text memos:** not offered, neither in Home Assistant nor on the display.
- **Audio codec setting:** the station's audio stays Speex. The agent
  converts it, so the browser still gets PCMU.
- **Video resolution and 960x576.**
- **Message LED**, **home page buttons**, **Reload device display**.

Home Assistant creates no entities for these.

## Picture

- The picture sliders change brightness, contrast and saturation of the live
  picture. The percentages are the station's day values. In the dark the
  station switches to its night values; the sliders then show the nearest
  10 % step.
- **Configure > Video and audio > Camera quality** sets Low, the only
  stream. This is the stream for manual video, ring calls, fixed cameras
  and the manufacturer's app. Start with **640x480 at 800 kbit/s and 12 fps**.
  The form lists the factory values separately from the active settings.
  **Saving changed quality settings restarts the station.**

| Picture size | Bit rate | Frame rate |
| --- | --- | --- |
| 320x240 to 720x576 (factory 640x480) | 100-2000 kbit/s (factory 800) | 5-25 fps (factory 12) |

These are selectable limits, not a guarantee that the maximum resolution,
bit rate and frame rate can all be reached at the same time.

With the **Save images** switch of its device on, an open fixed-entrance or
TVCC WebRTC view can save a still for that camera when a complete frame is
available. It does not start another stream. The camera shows its own last
saved still, also in Home Assistant's dashboard tiles and picture cards.
Off also hides the device's saved stills everywhere, the media browser
included; a TVCC camera without a device of its own follows the station's
switch. As on the Classe 300X, a station image or ring recording stays the
station's when the display showed another outdoor unit or a camera while it
was taken, and such a recording cannot open a door.

## Sound

**Ringer volume** (`0` to `10`) sets the station's ringtone level, not
the volume of a conversation. **Ringer mute** is separate: changing the
level does not unmute the station or play a test tone. Both controls need
the [activated display pages](3-display.md#activate-the-display-pages).

**Door level** (Stock, +3, +6, +9, +12 dB) and **Fine adjustment (dB)**
(-10 to +10) under **Configure > Video and audio > Live video and sound**
set the door sound in the live view, in calls and in recordings. On the
Classe 100X the agent adds both in software; calls in the manufacturer's app are
not affected.

## Notifications

After the [display activation](3-display.md) the Notify action
(`notify.bticino_c300x`) works with `display` only. The notice wakes the
screen without a tone; a positive `sound_duration`, `tts` and `led` are
refused.

**Next: [3. Station display](3-display.md)**
