# Classe 100X: Use

**Step 2 of 5:** [1. Setup](1-setup.md) | **2. Use** | [3. Station display](3-display.md) |
[4. Troubleshooting](4-troubleshooting.md) | [5. Update and removal](5-update-and-removal.md) | [Reference](../reference.md)

Use the station card for calls and the outdoor unit's button for a
specific door. For ringer controls and notices, first
[activate the display pages](3-display.md#activate-the-display-pages).
The Classe 300X star key option does not apply to the Classe 100X.

For SSH, discovery, firewall access or restoring call routing, an administrator
can open **Configure > System and maintenance**. The display pages use the
separate activation and restore buttons described in [Station display](3-display.md).

## What Works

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
| Visitor description by an AI Task entity | Yes | [Visitor description](../classe-300x/2-use.md#visitor-description) |
| Transcription of ring recordings by a speech-to-text entity | Yes | [Transcription](../classe-300x/2-use.md#transcription). The Classe 100X has no answering machine, so there are no video messages to transcribe. |
| Picture controls | Yes | [below](#picture) |
| Camera quality | Low stream only | [below](#picture) |
| Door level, fine adjustment | Yes, in software | [below](#sound) |
| Hum filter | Off or Learned | [below](#sound) |
| Ringer volume, outdoor and indoor call volume | After display activation, as reported by the monitor | [Sound](#sound) |
| Wi-Fi sensors, Wi-Fi power save | Yes | [Wi-Fi](../classe-300x/2-use.md#wi-fi) |
| Soft busy tone | Yes; not yet confirmed on a station | [Soft busy tone](../classe-300x/2-use.md#soft-busy-tone) |
| Ringer mute, touch tone | After the display activation | [3. Station display](3-display.md) |
| Display pages and display notices | After the display activation | [3. Station display](3-display.md) |
| Blueprints | Yes, except speech; the calendar reminder needs the display activation | [Blueprints](../classe-300x/2-use.md#blueprints) |

For calls, use **Doorbell camera** on the indoor station. It follows the
entrance that rings; starting video without a ring shows the default
entrance. For a fixed view, open **Camera** on the outdoor unit. A station
that supports entrance-specific video offers this entity even for a single
default entrance. Both views can use the same physical camera.

On the indoor station, **Active session** shows an outdoor call, a live
view or idle. **Missed calls** counts missed visits still in the visitor
history, not unread notifications or all calls since installation.

An audio-only entrance can still ring and use two-way talk on a
[pinned entrance card](../classe-300x/2-use.md#pinned-entrances). With a stream-capable
entrance, press **Stream** to watch it on the card and **Stop** to close
the picture. For a confirmed call from that entrance, use **Answer** and
**Hang Up** instead. For other sources, choose a [named TVCC or other station
camera](../classe-300x/2-use.md#separate-cameras-and-tvcc). These views
use the station's low stream; the name alone does not prove a camera is wired.

Once entrances are listed, open **Configure > Doors and lights > Buttons by entrance**.
Choose an entrance and set or hide its **Lock**, **Light** and **Actuator**
shortcuts. A separate lock is available only when idle. During a ring,
the unlock action can open only the ringing entrance's own door.

To highlight a timed stair light on the card, set **Stair light on time** under
**Configure > Doors and lights > Stair light address**. Match the physical
timer. The highlight is an estimate, not feedback from the lamp.

## What Does Not Work

- **Speaker and announcements:** no `tts.speak`, no spoken notices. The
  station has no safe way to play sound that yields to a door call.
- **Quick replies**, **Automatic reply** and an announcement in a ring recording: Home Assistant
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
- **Video resolution** selector and 960x576. Use [Camera quality](#picture)
  to change the size of the single Low stream.
- **Message LED**, **home page buttons**, **Reload device display**.

Home Assistant creates no entities for these.

## Picture

If another monitor loses video only when this screen wakes, check the
[shared video channel](3-display.md#shared-video-channel) before changing
picture quality.

- The picture sliders change brightness, contrast and saturation of the live
  picture. The percentages are the station's day values. In the dark the
  station switches to its night values; the sliders then show the nearest
  10 % step. Home Assistant keeps each change for that outdoor unit and sets
  it again in every new video of it; **Reset** forgets the kept values and
  puts back the station's own.
- **Configure > Video > Picture quality** sets Low, the only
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

After you [activate the display pages](3-display.md#activate-the-display-pages),
use the monitor's device page to adjust these levels from `0` to `10`:

- **Ringer volume** sets the ringtone. Changing it does not turn off
  **Ringer mute** or play a test tone.
- **Outdoor call volume** sets the monitor's level for door conversations.
- **Indoor call volume** sets the monitor's level for intercom conversations,
  not SIP calls. Each call control appears only if the monitor reports its level.

**Door level** (Stock, +3, +6, +9, +12 dB) and **Fine adjustment (dB)**
(-10 to +10) under **Configure > Audio > Levels and talking**
set the door sound in the live view, in calls and in recordings. On the
Classe 100X the agent adds both in software; calls in the manufacturer's app are
not affected.

For a steady hum, wait until the entrance is quiet and no call is active.
Open the monitor's device page and press **Learn hum filter** under
**Configuration**. The station measures about 20 seconds of door audio.
A ring interrupts the measurement. On success, **Hum profile** shows
the measurement time and **Hum filter** changes to **Learned**.

To turn it off, select **Off** under **Configure > Audio > Levels and
talking**. The Classe 100X filters the sound in Home Assistant streams and
recordings, not in the manufacturer's app.

## Notifications

After [activating the display](3-display.md), select the station's
**Monitor** notification entity as the target of `notify.send_message`.
Replace the example entity ID with yours:

```yaml
action: notify.send_message
target:
  entity_id: notify.hall_monitor
data:
  title: Front window
  message: The front window is still open.
```

The title is optional. The notice wakes the screen for 30 seconds without
a tone. To change the wake time or replace an earlier notice, use
`bticino_c300x.send_alert` instead:

```yaml
action: bticino_c300x.send_alert
target:
  entity_id: notify.hall_monitor
data:
  message: The front window is still open.
  display: true
  wake_duration: 10
  notification_id: front_window
```

Only the display channel is available. Set `wake_duration` to 0 to leave
the screen asleep. The station refuses a positive `sound_duration`,
`tts: true` or `led: true`. Both actions require an administrator when
called by a user. In existing automations, replace the station-specific
Notify action and move extended options next to `message` as shown above.

**Next: [3. Station display](3-display.md)**
