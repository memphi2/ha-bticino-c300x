# Classe 300X: Use

**Step 2 of 5:** [1. Setup](1-setup.md) | **2. Use** | [3. Station display](3-display.md) |
[4. Troubleshooting](4-troubleshooting.md) | [5. Update and removal](5-update-and-removal.md) | [Reference](../reference.md)

Use the [station card](#doorbell-card) to answer whoever rings. For a
specific gate or camera, use a [pinned card](#pinned-entrances). To ring
both your phone and Home Assistant, see [forwarding](#ring-both-destinations).

## Doorbell Card

<img src="../images/readme/ha-doorbell-card-en.webp" alt="BTicino Doorbell Call Card with a saved visitor image, the history arrow, play and call buttons on the left and door and light buttons on the right" width="420">

The **BTicino Doorbell Call Card** shows live video, ring calls, Home Calls,
saved images and recordings. Keep its mode on **Doorstation + Home Call**.

- Click the picture for a large view. A running call continues.
- The card follows the current call and shows the calling outdoor unit's
  name.
- By default, **Open door** opens the main entrance when idle. During a
  ring it opens only the confirmed caller's door. If the station never
  identifies the caller, the shortcut stays disabled, even if only one
  entrance is listed. **Stair light** operates the station's light.
- If several locks or lights are available, choose the named button in
  the card editor. This is useful for an idle shortcut such as a garden
  gate. During a ring, a selected lock that is not the caller's door is
  unavailable; the card does not open a different door instead.
- The arrows on the picture page through saved images and recordings.
- The sliders icon opens the [picture controls](#picture).
- In the Sections layout the card needs at least six rows.
- **Show station event history** adds a fold-out list under the card: the
  last 25 events of the station and its entrances from the past seven days
  (rings, doors opened, stair light, intercom calls), newest first. It reads
  Home Assistant's history, so events the recorder does not keep are missing.

Card options (in the card editor):

| Option | Default |
| --- | --- |
| **Show media readiness line** | On |
| **Show Open door button** | On |
| **Show Stair light button** | On |
| **Browse saved images and videos** | On |
| **Show picture controls for supported live video** | On |
| **Show station event history** | Off |
| **Quick replies** | None |
| **Home Call ringback tone and volume** | On, 12 % |

### Pinned Entrances

Use a pinned card when you want the side entrance to stay the side
entrance, even if someone rings at the front. It shows that unit's last
visitor image if one was saved. While the station is idle, press **Stream**
to watch this entrance on its card, then **Stop** to close the view. An
archive image is only a preview: the status still says **Idle**. Play is
available only if the entrance's own camera entity supports streaming.
The card never substitutes the station camera or starts a Home Call.
**Stop** closes this viewer. Home Assistant can keep the camera stream
open briefly for other viewers; the button does not hang up a call.

An entrance without a physical camera can still ring and have its own door
button. If its camera **entity** is missing in Home Assistant, use the
station card; selecting a different camera does not link it to that door.
No picture is required to identify the caller. When the station confirms
that **this** entrance is calling, use **Answer** to talk and **Hang Up**
to end the conversation. When the call ends, the card returns to that
entrance. A ring at another entrance, or one with no confirmed caller,
does not enable call controls here.

## Video, Ring Calls and Home Calls

| What | How | Needs |
| --- | --- | --- |
| Live video | Press **Stream** in the card. It shows the unit of the current call, else the default outdoor unit. | **Door station video and audio** on. |
| Ring Call | Someone rings. Press **Answer**, later **Hang Up**. | Video on, and forwarding to HA, either directly or with the [smartphone option](#ring-both-destinations). |
| Home Call | Press **Call Home** in the card. The station display rings; audio only. | Video on. |

The **Forwarding** select on the device page decides where a ring goes:

| Choice | Result |
| --- | --- |
| **Smartphone** | Calls go to the manufacturer's app. By default HA cannot answer; the optional setting below adds HA. |
| **Home Assistant** | The card shows the ring with **Answer** and **Hang Up**. |
| **Blocked** | Nobody can answer. Home Assistant still gets the ring event. |

### Ring Both Destinations

Leave **Forwarding** on **Smartphone**. In the integration, open **Configure >
Calls and forwarding**. Enable **Door station video and audio** and **Also ring Home
Assistant when forwarding to the smartphone**. Home Assistant sets up
the required account automatically.

The extra recipient is **off by default**. It applies only when the agent
recognizes the station's smartphone routing: the manufacturer's app keeps
its route and the station also offers the ring call to the local HA media
user. Saving the option does not change the **Forwarding** select. It has
no effect in **Home Assistant** or **Blocked** mode. To return to app-only
answering, turn the extra option off; leave media access on for live video.

To undo call routing, turn off **Door station video and audio** and
finish configuration. If the route is still active, open **Settings >
System > Repairs > Restore original call routing**. The
[SIP account stays on the station](5-update-and-removal.md#remove-the-device-agent).
A **Station ring** event by itself does not mean HA can answer. Check for
**Answer** on a fresh ring. [What leaves the station](../../PRIVACY.md#smartphone-ring-forwarding).

A call answered from Home Assistant lasts up to three minutes; then the
station ends it. Press **Hang Up** when you are done.

Several browsers can show a ring. After one answers, only that one keeps the
call controls. Automations answer with `bticino_c300x.answer_call` and end
the call with `bticino_c300x.hangup_call`
([Reference](../reference.md#actions)).

### Quick Replies

When you cannot talk, Home Assistant can say one sentence to the visitor,
for example "Please leave the parcel at the door." It answers the ringing
call, says the sentence at the outdoor unit with text-to-speech and hangs
up. This takes about ten seconds and needs no microphone.

- **Card:** enter your sentences under **Quick replies** in the card
  editor of the station card. While a call rings, each sentence is a button
  under the picture: up to five, each up to 200 characters.
- **Phone:** enter up to three sentences in the
  [Android or iOS phone alert](#blueprints). On an iPhone each sentence is
  one more button of the alert. Android shows three buttons, so **Reply**
  takes the place of **Open** and shows the sentences; a tap on the
  notification itself still opens the dashboard. If the sentence could not
  be said and the visitor still rings, the alert comes back with the
  **Reply failed message**, so you can still answer.
- **Automations:** `bticino_c300x.reply_to_call` with `message`
  ([Reference](../reference.md#actions)).

The voice and language are the ones under **Configure > Speech and AI**, else
Home Assistant's default text-to-speech engine. The sentence goes to that
engine ([Privacy](../../PRIVACY.md)). A reply needs an answerable ring call,
like **Answer**. If the visitor has left or someone answered at the
station, nothing is said. A ring recording and a reply do not run at the
same time: the second one is refused.

Quick replies and visitor reception need a Home Assistant PyAV encoder
for the station's audio codec. **PCMU** is the recommended choice.
Firmware `3.0.6` always runs PCMU. On `1.7.19` and `2.0.2`, choose **PCMU**
under **Configure > Audio > Audio codec**
([Audio codec](#audio-codec)). Speex requires a PyAV build with a working
Speex encoder. Without the matching encoder the card hides quick replies
and both actions are refused before answering.

### Visitor reception

**Greet and listen to a visitor** asks one question, listens once and
speaks one of two fixed replies. It needs the same encoder as quick
replies, FFmpeg and an Assist pipeline with available Wyoming speech
recognition and synthesis. Use engines on your own network. An administrator
can add this action to an automation triggered by a state change of the
entrance's ring event entity:

```yaml
action: bticino_c300x.receive_visitor
target:
  entity_id: camera.front_door
data:
  call_id: "{{ trigger.to_state.attributes.call_id }}"
  press_seq: "{{ trigger.to_state.attributes.press_seq }}"
  pipeline_id: "YOUR_PIPELINE_ID"
  greeting: "Hello. Are you making a delivery?"
  phrase: "parcel delivery"
  reply: "Please leave it by the door. Thank you."
  fallback: "Please call again later."
  listen_seconds: 8
response_variable: reception
```

Choose the camera and pipeline in the action editor. The action prepares
all three sentences before answering. It looks for consecutive whole words,
ignoring case and punctuation. Silence selects the fallback. A new press
invalidates the exchange. If someone takes over, the automation stops
without hanging up their call. Otherwise it ends its own answer.

The response contains `call_id`, `press_seq`, `matched` and `played` (the
final reply), not the transcript. A phrase is not proof of identity.
The action never executes spoken commands or opens a door.
See [Privacy](../../PRIVACY.md#visitor-reception).

### Talking to the Door

The card uses the browser's microphone when you answer, start a stream,
start an outdoor unit's live view or start a Home Call. The microphone
button mutes it. When a second card or browser shows the same entrance,
only the view that started first talks; the others listen.

- The browser must allow the microphone. That needs Home Assistant over
  HTTPS or Home Assistant Cloud. Over plain HTTP the card only listens.
- A phone notification cannot open the microphone. Open the card and answer
  there.

Talking in Home Assistant's own camera view, of the station or of an
outdoor unit, is optional. It needs Home
Assistant 2026.11 or newer, **Two-way audio** under **Settings > System >
Labs**, HTTPS and the option **Talk through the Home Assistant camera view**.
It never answers a call: answer in the card first.

## Call History and Diagnostics

In the card editor, set **Card type** to **Session diagnostics** and select
the station. **Active session** shows the current outdoor call or camera
view and the previous session. Times start when Home Assistant first sees
the session.

For an automation, use **Call answered** and filter by source. **Display**
means someone answered on the monitor. **App (remote answer)** identifies
a remote answer in Smartphone mode, not a particular phone. **Indoor station**
means the exact source is unclear.

**Missed calls** counts confirmed unanswered rings still in the visitor
history. A missing update or an expired timer does not count as a missed
call. In an automation, choose the station for all entrances or the
outdoor unit for just that entrance. The **Missed call** trigger fires
for a newly confirmed miss, not when history is loaded.

## Station and Outdoor Units

The station is one device. Every outdoor unit (entrance panel) is its own
device below it, also when there is only one. The station names its units
from its own configuration; a unit that is not configured appears with its
first ring. The device of a unit the station no longer reports can be
deleted on its device page.

In the integration's **Devices** list, a standalone camera or intercom
configured with its own bus address also has a device page below the
indoor station. Use the configured name, type and bus address to tell
similar devices apart. Groups and scenes appear only in the
[functions overview](../reference.md#which-functions-appear). An entrance's
lock stays on that entrance; you do not need to set up a second door.

Each outdoor unit has:

- a **Doorbell ring event** and a **Call** sensor (`idle`, `ringing`,
  `answered`, `viewing`) with the `call_id` of its call;
- a **Door unlock** button and a **Door** event, which fires whatever opened
  the door: the button, the station or the manufacturer's app;
- a **Door contact** sensor, only when the unit is wired with one; it appears
  with the first door message.

An outdoor unit without a camera (audio only) works like on the station.
For its card, choose the card type **Outdoor entrance without camera (audio
only)** and the unit under **Device**. The card shows **Audio only: this
outdoor unit has no camera** in place of a picture; the call button shows
a phone and starts a call with sound and your microphone (**Connected,
audio only**). Its ring is answered from the card with sound and your
microphone, and **Open door** works as on the **Outdoor entrance** card.
The station does not store which units have a camera; the integration
learns it from the unit's first ring or call, and its **Camera** shows it
in the `video` attribute (`true`, `false`, or empty while unknown). An
**Outdoor entrance** card goes by that attribute: once it is `false`, it
looks and calls like the audio-only card, and the first call of a unit not
learned yet also works there, because the station answers it without video
and the call goes on with sound. A unit without a camera saves no
pictures. Start its call from the
unit's own card or **Camera**: a view of such a unit from the station's
**Doorbell camera**, for example of the default unit, is not supported.

The indoor station is the wall monitor inside your home, not another
outdoor camera. In Home Assistant, the device you open determines which
picture you request:

| Device in Home Assistant | Camera to open | Picture |
|---|---|---|
| **BTicino C300X** (the monitor) | **Doorbell camera** | The entrance that rings, or the default entrance when you start video without a call. |
| **Front door** (your outdoor unit's name) | **Camera** | Requests the front door, in the quality **Live view** sets on `1.7.19` and `2.0.2`, else in Low. |

If the front door is the only physical entrance and supports entrance-specific
video, both entities can show the same front-door picture. They do not
represent two physical cameras. The station shows one entrance at a time:
both can be open together while they show the same entrance, and starting
another entrance ends the running view; its card then says so.

A fixed camera requests video from its own address, on demand over
WebRTC, both in Home Assistant's camera view and on its BTicino card.
It also plays that entrance's sound and, like the station camera, sends
your microphone to the door ([Talking to the Door](#talking-to-the-door)).
A view that joins one already running for the same entrance only listens.
Stopping the view closes its WebRTC session; it does not start a replacement
stream.
It does not answer a call or open a lock. Without an open view, the camera
shows its own last saved picture wherever Home Assistant shows a camera
picture: area and dashboard tiles, picture cards and the entity dialog. A
camera without a saved picture of its own stays blank. Opening an outdoor
camera does not change the indoor station's camera selection.

Use **Station ring** on the indoor station to react immediately when a
visitor rings at any outdoor entrance. Use **Floor bell** for the
separately wired push button at the apartment door. It appears only when
the agent can read that input and is disabled by default: enable it in the
entity settings when a floor bell is wired. Pressing it does not start a
camera or a call. HomeKit links a camera to one doorbell event of the same
device; with the floor bell enabled, expose an outdoor unit's camera to
HomeKit for door rings. Both events are separate from **Stair light** and
the **Station call state** sensor ([all entities](../reference.md#entities)).

Through Home Assistant's own HomeKit Bridge, an outdoor unit's camera
works as a HomeKit doorbell: HomeKit announces the ring, shows the visitor
while the unit rings and opens the live view. If the ringing unit is known
to have no camera, HomeKit gets no preview stream. With the camera listed under
**Cameras that support audio** in the HomeKit Bridge options, the live view
has the door's sound; while the unit rings the sound is silent, as the
station sends none before a call is answered, and answering the call ends
the HomeKit view. HomeKit cannot answer a call or talk to the door, as
the HomeKit Bridge does not pass the phone's microphone on: answer and talk
in the doorbell card or on the station. A ring ends a live view that is
open in HomeKit at that moment; open the camera again to see the visitor.

**Intercom call** on the indoor station follows the station's intercom
calls with other indoor units, for automations: it fires `incoming` or
`outgoing` when a call starts, `answered` and `ended`, with the attributes
`direction`, `kind` (`internal`, `external`, `general`, `pager`) and `peer`,
the address of the other indoor unit (`18`, or `18#2` for an external unit). The caller of an incoming call can
become known a few seconds after the call started; `peer_identified` fires
then. An `ended` event with `answered: false` is a call nobody took. The
call itself stays on the station: Home Assistant shows it and cannot
answer it or talk ([event attributes](../reference.md#events)).

An intercom unit that the station lists with its own bus address has a
**Call** button on its device: an internal one (another indoor unit of
your apartment, for example `18`) and an external one (an indoor unit of
another apartment, for example `18#2`). Pressing it makes the station call
that unit: it rings there as for a call from the station's display, and
you talk at the station. The **Intercom call** event follows the call with
`peer` set to the unit's address. Two stations with the same address, which
both ring for the door, list each other at that address and can call each
other this way; the event then shows the shared address as `peer`. While
the station is in a call, rings or shows a camera, the button is refused
with a message saying why; so is a second press within 5 seconds. If the
station lists the same address both as an internal and as an external
unit, the call is refused rather than guessed; correct the station's
configuration.

An external call needs an apartment interface in the installation. Without
one, the station makes the call as an internal call: the unit at the same
number on your own riser rings, as when you call it from the station's
display. The **Intercom call** event then shows `kind: internal` with
`requested_kind: external` once the call is answered. If such a
call is hung up before it is answered, the other unit can keep ringing for
up to 30 seconds, the same as when you hang up at the station's display.

**General call** and **Pager call** on the indoor station make the
station call every indoor unit at once, as its display's general call and
pager do; the first unit that answers talks with the station. Each is
refused with a message when the station has no general call or no pager
set up. The **Intercom call** event follows them with `kind` `general` or
`pager`.

**Hang up intercom call** on the indoor station ends the station's
intercom call, whichever unit it is with: a call it places that still
rings, an incoming one or a conversation. The station ends the call as if
you hung up at the station. Without an intercom call a press is refused
with a message; it does not end door calls or camera views.

The card type **Intercom** for such a unit shows whether it is an
**Internal intercom** or an **External intercom**, and its calls in the
status line: **Idle**, **Calling** (the station calls the unit), **Incoming
call** (the unit calls the station), **In conversation**, or the last call
with its direction, whether it was answered and its time. When the station
made a call to an external unit as an internal call, the line adds **rang
as an internal call: no apartment interface answered**. While the station is
in an intercom call with another unit, or before an incoming caller is
known, it shows **Station in an intercom call**. Its call button presses
the unit's **Call** button and waits while the station is in any call: an
intercom call, a door ring or call, a camera view, the answering
machine or a playback (a stored message or a stream to an app). Outside an intercom call the status line then shows **Station
busy**. If the station refuses a press, the status line shows why for a
moment. While the card shows a call with this unit, the button becomes
**Hang Up** and presses the station's **Hang up intercom call** button; if
the call is already over, the station's refusal shows for a moment.
The information button opens the device page.

### Separate Cameras and TVCC

A camera wired to an audio entrance can supply its normal ring picture.
That is different from a camera listed separately on the station, such as
a driveway CCTV camera (often called **TVCC**). The picture does not
identify which door to unlock.

For a configured standalone camera that supports a stream, open its
named camera entity. It streams on demand with any sound the station sends
for it, listen only: unlike an entrance, a camera has no speaker. A CCTV camera usually
has no sound. It does not add a door button. No card configuration is required.

Find the configured cameras on the integration’s device page. The station card still follows the active call; it
does not cycle through surveillance cameras during a ring.

If another integration already provides the driveway camera as a
**separate camera entity in Home Assistant**, you can select it as the
card's camera instead. Its button opens that camera's own Home Assistant
viewer, without the station's answer, lock or light controls.

## Door, Stair Light and Activations

To change the card shortcuts for one entrance, open **Configure >
Doors and lights > Buttons by entrance**. Choose the entrance, then its lock, light and
actuator. **Automatic** keeps the usual controls; **None** hides the
shortcut without deleting the device. A separate lock works only when
idle. During a ring the card can open only the confirmed caller's door.
If a target disappears or changes address, select it again. Home Assistant
does not choose a replacement.

- **Door unlock** opens that outdoor unit's door. The button uses your
  configured lock name or the name on the station display (for example
  **Hoftor**). Without a distinct lock name it shows **Door unlock**.
- **Stair light** is a momentary button. To show how long the light is
  likely to stay on, set **Stair light on time** under **Configure >
  Doors and lights > Stair light address** to match the installed timer
  (1 to 3600 seconds; the default, 0, disables tracking). Each observed
  press restarts the highlight for that light. The timer estimates when the
  light goes off; it does not read or switch the lamp.

The actuators that the station itself is set up with become buttons of the
station too, named as on its display; one without a name there is named by
its type and address, for example **Actuator 25**. Its stair light is
**Stair light**. A lock at the address of an
outdoor unit's lock, from the station or added by you, is that unit's
**Door unlock**. Locks that belong to no outdoor unit and actuators of your
door system (for example a gate opener) can be added as buttons of their
own:

1. Open **Configure > Doors and lights > Device inventory** to review names,
   functions and addresses reported by the station. Looking at the list
   does not start a camera, call an intercom or operate a lock.
2. Go back to **Doors and lights > Edit manual functions**, then choose **Add a function**. Enter an **ID**, a **Name**, the **Type**
   (**Door lock**, **Actuator** or **Stair light**) and the **Address**
   (OpenWebNet `where` value). An actuator is what the station's display
   calls "Generic"; it is pressed and released like a door lock.
3. Choose **Done** to save and return to **Doors and lights**.

A manual activation of the same type at the same address replaces the
station's activation. It does not replace a different function at that
address. An entry in the overview describes the station configuration;
it does not guarantee a playable stream or a callable intercom in HA.
Use **Read inventory again** after changing the station configuration.

**Stair light address:** **Automatic** switches the stair light at the
station's own address, as its display does. **Manual** sets only
the stair light's address, from its P and N numbers (0-99 each); the
station's own activations are listed in both modes. At most 16 activations
are possible.

## Star Key

On the indoor Classe 300X, **Star key** is an event entity. Press and
release the key once and check its history. One tap produces two events.

To toggle a light once per tap, trigger on a change of the entity's state
(the event timestamp). Add a condition that its `event_type` attribute
equals `pressed`, then choose the light action. Use `released` instead to
act when you let go. Filtering on an attribute *change* alone can miss
repeated events of the same type.

The station still performs its usual action. To use the key only for your
automation, open **Configure > System and maintenance > Star key**, select
**Disable the default star key action**, then choose **Back > Done**.
The display interface restarts. The default action stays disabled even
when Home Assistant is offline. Clear the option and finish with **Done**
to restore it. Both settings send press and release events.

## Ringer, Messages and Memos

- **Ringer volume**: `0` to `10`; `0` is silent. This changes the
  station's ringtone setting, not the door conversation volume. The
  [core media hook](1-setup.md#apply-the-core-media-hook) must confirm the
  change. Setting a level does not play a test tone or change mute.
- **Ringer mute**: mutes the ringtone, in step with the station's own
  setting.
- **Answering machine**: switches the station's answering machine on or off.
- **Video messages**, **Text memos**, **Voice memos**: count the station's
  messages and memos.
- **Delete latest video message**, **Delete latest text memo**, **Delete
  latest voice memo**: need the [Display patch](3-display.md).

Actions for automations: `play_message` (choose video message or voice memo)
and `write_text_memo`
([Reference](../reference.md#actions)). The station saves no text memo during
a call.

## Picture

**Display brightness** adjusts the monitor while its screen is lit. It
does not wake the screen, save a new default or change the camera picture.

### Picture Controls

The sliders icon in the card changes **brightness**, **contrast** and
**colour saturation** of the live picture in 10 % steps. They change the
station's camera, not the saved images.

- During a Ring Call they always work. Opening them does not answer.
- With **Stream** the icon appears about two seconds after the picture.
- Home Assistant keeps each change the station confirmed for that outdoor
  unit and sets it again in every new video of it. **Reset** in the sliders
  forgets the kept values and puts back the station's own.
- On boards with a TVP5150 video chip (every `3.0.6` station) they may only
  work during a Ring Call until the station has set the contrast once after a
  start.

They are tested on `1.7.19`; on `2.0.2` and `3.0.6` they are not yet tested
on a device.

### Camera Quality

Open **Configure > Video > Picture quality**. On firmware **1.7.19 and 2.0.2**,
there are separate **Camera quality (High)** and **Camera quality (Low)**
settings. On **3.0.6** there is only **Camera quality**, which sets Low.
Each resolution shows the ratio of the encoded pixels. For High, choose the
recommended 5:3 size when offered. The factory ratio is not the LCD's ratio.

On 1.7.19 and 2.0.2, **Video resolution** lets you set **Live view** and
**Doorbell calls** separately. Both default to High. Changes apply to the
next stream without a restart. On 3.0.6 every view uses Low.

| What you open | Which quality it uses |
| --- | --- |
| **Doorbell camera** started manually | **Live view** |
| An outdoor unit's **Camera** | **Live view** on 1.7.19 and 2.0.2; Low on other versions |
| The live picture of a ring call and its visitor image | **Doorbell calls**; Low where **Doorbell calls** is not offered |

An outdoor unit's **Camera** and a ring call on High receive the station's
High picture of the entrance they show. When it does not arrive within about
2 seconds, they stay on Low. The manufacturer's app always uses Low.

Recommended starting values:

| Setting | Picture size | Bit rate | Frame rate |
| --- | --- | --- | --- |
| **Camera quality (High)** | 960x576 (5:3) when offered, else 800x480 (5:3), else 688x480 | 800 kbit/s | 25 fps |
| **Camera quality (Low)** | 640x384 (5:3) | 180 kbit/s | 10 fps |
| **Camera quality** (3.0.6) | 400x288 | 180 kbit/s | 10 fps |

**Active** shows the stream settings in effect; the fields show the saved
values. Each profile lists the factory settings and the recommendation.
During setup, the recommendation is preselected only for streams that still
have their factory settings. Clear the checkbox to keep those settings.

The Low form (on 3.0.6: **Camera quality**) allows up to 2,000 kbit/s and
25 fps. Its largest offered size is 640x384 on 1.7.19 and 2.0.2, and 720x576
on 3.0.6. These are selectable limits, not a guarantee that every
combination runs at the requested resolution, bit rate and frame rate.

**Done** applies camera changes and restarts the station once if needed (about a minute).
Choose a time without a call, then open a new stream.

- Blurry or blocky: raise the bit rate. Grey blocks or stalls: lower it.
- Jerky: raise the frame rate.
- High **960x576** and **800x480** both produce 5:3 video. The former keeps
  the full picture height; the latter keeps the factory crop. These modes are
  offered only for the exact media program of firmware `1.7.19` or `2.0.2`.
  The change is laid over the station's media program; choosing 688x480 or
  704x576 takes it off again.
- Low **480x288** and **640x384** are both 5:3 when offered.
- On `3.0.6` only the factory size is tested on a station.
- When offered, tick **Use recommended snapshot size (800×480)** to keep
  station snapshots in the display's shape.

## Sound

**Outdoor call volume** and **Indoor call volume** adjust the monitor's
speaker separately for door and intercom calls (0–10). They appear when
the monitor reports these settings and do not change Home Assistant audio.

### Audio Codec

On firmware `1.7.19` and `2.0.2`, open **Configure > Audio >
Audio codec** and choose **PCMU** for clearer sound. **Active** names the
codec the station runs. Saving a changed codec restarts the station once
(about a minute). A new installation sets PCMU itself, and firmware `3.0.6`
uses PCMU from the factory, so it has no such setting.

### Door Level and Fine Adjustment

Under **Configure > Audio > Levels and talking**:

| Setting | Choices | Default |
| --- | --- | --- |
| **Door level** | Stock, +3, +6, +9, +12 dB | Stock |
| **Fine adjustment (dB)** | -10 to +10 dB | 0 |
| **Hum filter** | Off, Mild, Strong, Learned | Off |

Door level and fine adjustment set how loud the door station sounds in the live view, in answered
calls and in ring recordings. Recordings have the same level as the live
sound. Too quiet: raise **Door level** first. Too loud or harsh: lower it or
use a negative fine adjustment.

- **Door level** is set in the station's audio chip, so calls answered in the
  manufacturer's app get louder too. Set it to Stock, or remove the agent, to undo
  that. If the chip cannot be used, the agent adds the level in software.
- **Fine adjustment** is always added in software.
- The card plays the sound as it comes; it has no volume boost of its own.
- Home Call is not changed by these settings.

For a steady hum, try **Mild** first. It reduces sound below 150 Hz.
**Strong** also reduces low frequencies up to about 500 Hz. Both settings
affect calls in the manufacturer's app as well as Home Assistant.

To target the remaining hum, wait until the entrance is quiet and no call
is active. On the monitor's device page in Home Assistant, press **Learn
hum filter** under **Configuration**. The station measures about 20 seconds
of door audio. A ring interrupts the measurement.

On success, **Hum profile** shows the measurement time and **Hum filter**
changes to **Learned**. This adds the measured filter to **Strong** for
live audio, calls and ring recordings in Home Assistant. The additional
filter does not change audio in the manufacturer's app. Select **Off** to
disable filtering.

### Soft Busy Tone

**Soft busy tone** under Configuration (off by default) replaces the station's
busy beeps with a short, soft two-note tone, for example the three beeps when
a view finds the line busy because another station is watching the same
outdoor unit. The station's own files stay as delivered; the agent lays the
tone over them in the station's memory at every start, and it takes no space
on the flash. Off gives the station's beeps back. The change counts from the
next tone. Tested on `1.7.19`.

## Wi-Fi

Enable **Wi-Fi signal** under Diagnostic to see the signal in dBm. Its
attributes show the frequency, band and latest transmit and receive rates
in Mbps. The sensor is disabled by default. The agent reads these values
at the system metrics sample interval (30 seconds by default). Turning off
system metrics stops updates to the sensor and its attributes.

**Wi-Fi power save** under Configuration is on by default: the station behaves
as delivered and its Wi-Fi chip sleeps between packets. Turn it off for faster
answers on the network, for example quicker live video and call setup; the
chip then stays awake and uses a little more power. The agent applies the
setting at once, again at every start, and checks at the same interval
whether the driver came back with power save on; this check also runs with
system metrics turned off. It does not change the station's own network
settings; turning the switch on again restores the delivered behaviour.

## Visitor Images

Home Assistant stores snapshots as JPEGs without opening a separate
stream. **Save images** is on by default for each device.

- For the station's images of an entrance, leave **Save images** on for
  both the station and the outdoor unit. A TVCC camera without its own
  device uses the station's switch.
- A picture stays with the station if the caller is unknown, the station
  had not confirmed the view before capture, or the display switched to
  another entrance or camera before the image was saved.
- Turning the switch off stops new snapshots for that device and hides
  existing ones from previews, camera stills, the card's history and
  visitor list, and **Media > BTicino C300X/C100X Media**. The files stay
  until they expire.

| Where you look | When a snapshot is saved |
| --- | --- |
| **Doorbell camera** on the indoor station | A ring or live view can save a preview even without a dashboard open. With **Doorbell calls** on High, the preview uses the High stream if a complete frame is available; otherwise it can use the station display. |
| **Camera** on an outdoor unit, or a TVCC camera | Opening the camera can save a preview from the same feed as its live view. A ring alone does not open this feed; the station's image of a ring or view is also listed for the outdoor unit the station named for that call. |

The configured delay starts when the first decodable frame is ready. A door
unlock during the delay takes the station's image at once instead of after
the delay; it is still the one image of that ring or view. A short call or an
audio-only entrance may leave no image. An outdoor unit's **Camera**
takes its stills from its own live picture, High or Low as it is shown, so
they keep that stream's aspect ratio and stay tied to that entrance.

The card's photo and clip history is limited to the camera it can identify.
A ring recording is also listed for the outdoor unit the station named for
that ring. If the display showed another outdoor unit or a camera between
the ring and the end of the recording, the recording stays the station's,
and a ring analysis cannot open a door with it.
Use **Media > BTicino C300X/C100X Media** to browse the station's archive.

**Configure > Video > Visitor images**:

| Setting | Default |
| --- | --- |
| **Image width (pixels)**, **Image height (pixels)** | 800 x 480 (the display's shape; 400 x 240 is a smaller image of the same shape) |
| **Image delay (seconds)** | 3 |
| **Keep images (days)** | 14 |
| **Write date and time into the image** | On |

At most 1,000 images or 128 MiB per station are kept; the oldest go first.
When an image fails, the station's **Save images** shows the cause as **Last failure**
([codes](../reference.md#visitor-image-failures)).

The station card and the card for the identified entrance can both show
the incoming call, even in separate browsers. The entrance preview is
video-only until you answer. It stops if the call ends or the station
reports a different caller. Other entrance cards do not start playback.

### Visitor Description

Home Assistant can say in one sentence who or what the visitor image of a
ring shows. Choose an **AI Task entity** that accepts images under
**Configure > Speech and AI**. Without an entity nothing is described and no image is
sent. With one, the saved image of each ring is sent to that entity once;
depending on the entity this is a local model or a cloud service
([Privacy](../../PRIVACY.md#visitor-image-description)). A ring without a saved image,
for example with **Save images** off, is not described.

| Where | What you get |
| --- | --- |
| **Visitor description** sensor on the indoor station | The sentence of the latest described ring; unknown until the first one. Attributes: `visit_id`, `call_id`, `unit` (the outdoor unit, when the station named it), `described_at` and `media_content_id` of the image, for notifications. The sensor exists while an entity is chosen. |
| Card | The sentence is written on the visitor image: on the last image the card shows and on the image and recording of that ring in the history. |

The built-in instructions ask for one short sentence in the language of
Home Assistant that describes only what can be seen and names nobody.
**Instructions** replaces them with your own text. The answer is cut to one
line of 255 characters and kept with the ring for as long as its image
(**Keep images (days)**). The entity has 30 seconds to answer; when it
fails, nothing is stored and the Home Assistant log names the cause once.

### Transcription

Home Assistant can write down what a visitor said. Choose a
**Speech-to-text entity** under **Configure > Speech and AI**, for example Whisper or
Home Assistant Cloud. Without an entity nothing is transcribed and no sound
is sent; with one, the sound goes to that entity, which is a local engine or
a cloud service ([Privacy](../../PRIVACY.md#transcription)). The language is
the one of Home Assistant, or the closest one the entity supports.

| What is transcribed | Where you find the text |
| --- | --- |
| A [ring recording](#recording-a-ring) with sound | On the recording in the card's history, in quotation marks; in the response of `capture_doorbell_call` as `transcript` for your own notification. |
| A new answering-machine video message | Attributes `latest_message_transcript` and `latest_message_transcribed_at` of the **Video messages** sensor. |

Each recording and each message is transcribed once, also across restarts
of Home Assistant; messages that were already on the station when you
choose the entity are not transcribed, except the latest one. The text is
cut to 500 characters and at most the first two minutes are used. The entity
has 60 seconds. When nothing was said, no text is stored; when the entity
fails, the Home Assistant log names the cause once.

If the text of a ring recording stays empty although somebody spoke, the
voice may be too quiet: raise the [Door level](#door-level-and-fine-adjustment).

In **BTicino Ring capture**, expand **Phrase check** and enter an
**Expected phrase** to check the transcript of that recording only.
Leave it empty to skip the check. The whole text must match; case,
punctuation and extra spaces do not count. Without a transcript there is
no check. A later recording never replaces the one being checked.

**Unlock on match** is off by default. It can physically open the door of
the outdoor unit that rang. The recording must be fresh, unused and tied
to that entrance. A phrase is not proof of identity: someone could repeat
or replay it. To replace a separate **BTicino strict phrase decision**
automation, remove it and set up the check in the recording automation.
The check runs after transcription, without a separate button.

## Recording a Ring

The card does not record. Use the **BTicino Ring capture** blueprint:

1. Set **Forwarding** to **Home Assistant**.
2. Open **Settings > Automations & scenes > Blueprints** and create an
   automation from **BTicino Ring capture**.
3. Select the **Monitor**. Leave **Entrance** empty to record calls from
   every entrance on that monitor, or select one outdoor unit. Choose the
   recording length (5 seconds by default, 1-15).
4. **Include audio** is on by default and **answers the call** to record
   sound. Turn it off for video only. Check [recording permissions](../../PRIVACY.md#video-and-audio)
   before enabling the automation. A card that shows the ring does not
   prevent the recording.

MP4 files go to `/media/c300x/` and show up in the card's history, with
what was said when a [speech-to-text entity](#transcription) is chosen. For a
clip, the image retention setting does not delete the file; manage recordings
in Home Assistant. For recording without a ring and all action fields, see
[Recording](../reference.md#recording-clips).

## Speaker and Announcements

The **Speaker** media player is the station's loudspeaker. Use it with
`tts.speak` like any other speaker:

```yaml
action: tts.speak
target:
  entity_id: tts.piper
data:
  media_player_entity_id: media_player.bticino_c300x_speaker
  message: The washing machine is done.
```

- The player's volume applies to the next sound.
- One sound plays at a time, up to about 110 seconds.
- **A door call always wins.** A ring, a call or a camera request ends the
  sound at once. During and shortly after a ring no sound starts.
- A touch on the display can cut a sound short.

The attribute `last_result` says how the last sound ended
([values](../reference.md#speaker-results)). Tested on firmware `1.7.19`. On
`2.0.2` and `3.0.6` the agent uses each station's own sound files; playing is
not yet tested there.

## Assist

A Classe 300X can be an Assist satellite: you speak at the station and Home
Assistant's assistant answers over the station's speaker. Home Assistant
offers it where the station's agent reports the microphone and the
**Speaker** exists; a Classe 100X has none. It needs an assistant under
**Settings > Voice assistants** in Home Assistant. Assist is tested on
firmware `1.7.19`, not on `2.0.2`; on `3.0.6` its microphone path is built
from the station's own route for recording a voice memo and not yet confirmed
on a station.

The station has no wake word. It listens only:

- after a press of **Talk to Assist**, on the device page or with
  `button.press` in an automation;
- after a tap on the house symbol next to the power button of the station's
  home page, with the [display pages](3-display.md) on. A green dot at the
  symbol means "speak now", a grey one that the assistant is thinking or
  answering. The symbol is the talk key only when the selected assistant
  has speech-to-text and text-to-speech; otherwise it opens the
  **Integration** tab;
- when Home Assistant starts a conversation or asks a question
  (`assist_satellite.start_conversation`, `assist_satellite.ask_question`),
  or when the assistant answered with a question of its own.

With **Listening tone** on, speak after the tone. A pause ends what you
said, at the latest after 20 seconds. **A door call always wins:** a ring, a
call or a camera view closes the microphone at once.

| Entity | Sets |
| --- | --- |
| **Assistant** | The Assist pipeline the station talks to. |
| **Finished speaking detection** | How long a pause ends what was said. |
| **Listening tone** | On (default): a short tone right before the microphone opens and right after it closes. |

`assist_satellite.announce` plays a message on the station without
listening. When a press is refused and how a capture ended:
[Assist Satellite](../reference.md#assist-satellite). Where the sound of the
microphone goes: [Privacy](../../PRIVACY.md#video-and-audio).

## Notifications on the Station

With **Home Assistant pages on the display** on, each station has a
**Monitor** notification entity. Select it as the target of
`notify.send_message`. Replace the example entity ID with yours:

```yaml
action: notify.send_message
target:
  entity_id: notify.front_door_monitor
data:
  title: Front window
  message: The front window is still open.
```

The title is optional. By default the notice wakes the screen and plays a
tone for 30 seconds. It also lights the message LED where supported.

For speech, individual channels or custom durations, use
`bticino_c300x.send_alert`. For example, show and speak the message:

```yaml
action: bticino_c300x.send_alert
target:
  entity_id: notify.front_door_monitor
data:
  message: The front window is still open.
  display: true
  tts: true
```

When updating an automation, replace the old station-specific Notify action
with one of the actions above. Put extended options directly beside
`message`, not in a second `data` block. Both actions require an administrator
when called by a user.

With no channel switches, `send_alert` uses the same defaults as
`notify.send_message`. If you set any switch, turn on each channel you want.

| Switch in `send_alert` | Effect |
| --- | --- |
| `display` | Notice on the display with popup, screen wake and a tone. |
| `tts` | The speaker says the message. With `display` there is no tone. |
| `led` | The station's message LED, where the station has one. |

Use `wake_duration` and `sound_duration` with `display` (0 to 300 seconds;
0 disables that effect). With `tts`, you can override the speech settings
with `tts_engine` and `language`. With `display` or `led`, use `severity`
(`info`, `warning` or `error`), `expires_in` (1 to 604800 seconds, default
3600) or reuse a `notification_id` to replace a notice.

Notices are
supplementary information, **not a fire alarm or other life-safety alerting
system**. Quiet notices that only sit on the Home Assistant page:
[Display notifications](3-display.md#display-notifications).

## Blueprints

Home Assistant copies these blueprints to **Settings > Automations & scenes >
Blueprints** at its start. If one is missing, restart Home Assistant once.

| Blueprint | Does |
| --- | --- |
| **BTicino Doorbell notification** | Runs your own action on a ring. Does not answer. |
| **BTicino Ring Call Android phone alert** | Rings an Android phone with **Answer**, **Hang Up** and **Open**; optional [quick replies](#quick-replies). |
| **BTicino Ring Call iOS phone alert** | Rings an iPhone (critical sound) with **Answer**, **Hang Up** and **Open**; optional [quick replies](#quick-replies). |
| **BTicino Ring capture** | Records a clip on a ring, with an optional [phrase check](#transcription). |
| **BTicino Automatic reply** | After the delay, answers only if the same call is still ringing, speaks your message and hangs up. Requires PCMU. |
| **BTicino Calendar display reminder** | Shows a notice before a calendar event and can wake a supported display silently. |
| **BTicino Visitor description announcement** | Says the [visitor description](#visitor-description) of a ring on speakers in the house, with a text-to-speech entity you choose; optionally only while your own conditions hold, for example someone is home. |

In each ring blueprint, select the indoor **Monitor**. Leave **Entrance**
empty to react immediately to every Ring Call at that monitor. To react
only at the front door, select its outdoor unit: the automation then waits
until the monitor identifies that entrance. Call actions use the triggering
call; the phone remains a separate notification destination.
The wired floor bell starts no call; use its
**Floor bell** event in a separate automation.

For **Automatic reply**, enter the sentence and choose **Wait before
answering** (10 seconds by default). A new press restarts the wait. Use
**Only when** to restrict replies, for example to times when nobody is
home. Set up text-to-speech under **Speech and AI** and use the same
forwarding settings as the phone alerts. Do not run Ring capture with
audio on the same ring: both would try to answer.

For **Visitor description announcement**, select **Monitor** instead
of a sensor, also in existing automations. Choose the speech engine and
speakers. Only a new description triggers speech, not a restored one.
For **Calendar display reminder**, select **Monitor** and leave
**Wake display** at zero for a quiet notice. Set 1–300 seconds to request
a silent popup. The wake time ends by the time the notice expires.
Without display alert support only the notice is stored.
Turn on **Also show in Smart Home** to show the start time and title for
12 seconds in an open [Smart Home panel](panel-entities.md#messages-from-home-assistant)
as well. A closed panel stays closed and the notice is still stored.

The Android and iOS phone alerts need the Home Assistant Companion app and
an answerable ring call. Use **Forwarding** on **Home Assistant**, or
**Smartphone** with the [extra HA recipient](#ring-both-destinations)
confirmed by Media readiness. **Answer** opens the dashboard with the
call; talk there. The alert stops ringing when a **Door** event of one of
the station's outdoor units fires, whatever opened the door.
Expand **Notification text**, **Quick replies** or **Sound and timeouts**
to change the optional settings.

For your own automations, use the outdoor unit's **Doorbell ring event**,
the **Station ring**, the **Door** and **Stair light** events, or the events
in the [Reference](../reference.md#events).

**Next: [3. Station display](3-display.md)**
