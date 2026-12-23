# Changelog

## v4.0.1 - 2026-12-23

- Update the integration, restart Home Assistant and run the **agent update**
  Repair for each monitor.
- Switching from the display pages (QML) to the Smart Home panel, by the
  update or under **Display mode**, now brings the pages along. Entities of
  the first display page become the favourites and every other display page
  becomes a panel page. Before, the panel started with one empty page. A
  panel that 4.0.0 left with only that empty page gets the QML pages once
  after this update.
- In the editor on the monitor, **Done** on the card suggestions now adds the
  chosen entities to the page, as **Add to page** does. Before, the field
  stayed empty.
- The agent removes saved overlays and sets folder permissions more safely,
  and the call volume response can no longer be cut off.

## v4.0.0 - 2026-12-22

### Upgrade from 3.7.0

- Update the integration, restart Home Assistant and run the **agent update**
  Repair for each monitor. Keep the station powered. It restarts once while
  moving existing changes to the new storage layout. The Repair waits for it.
- Supported firmware: Classe 300X **1.7.19**, **2.0.2**, **3.0.6** and
  Classe 100X **1.5.8**. Check the exact version before updating.
- On a Classe 300X with firmware 1.7.19, 2.0.2 or 3.0.6 that shows the display
  pages (QML), the update switches the **Display mode** once to the new
  **Smart Home panel (app, recommended)** when the agent and the package support it. Your
  QML layout stays saved. To keep the previous pages, select **Configure >
  Display > Display mode > Display pages (QML, Legacy)**. The renderer and
  disabled displays are not switched. After the switch the panel shows its
  visitor page, unless you had switched **Show visits** off.
- Automations: replace the **Native MQTT bridge** and **Legacy MQTT bridge**
  switches with the **MQTT bridge** select: **Off**, **Agent's own** or **Legacy**.
  Replace **Device load** with the load average attributes of **Device CPU**.
  These attributes are not recorded.
- **Device agent status** now reports `agent_started_at` instead of
  `agent_uptime_seconds`. Get the agent report from the integration's
  diagnostics download and the Wi-Fi link rate from the signal sensor.
- Door station video and audio access is under **Calls and forwarding**, the
  monitor interface under **Display**. SSH, authentication, discovery,
  firewall settings, restoring call routing and removing the agent are
  confirmed under **System and maintenance**.
- Send simple messages with `notify.send_message` to the monitor's notify
  entity. For display, speech or LED options use `bticino_c300x.send_alert`.
- Replace the stop video button with `bticino_c300x.stop_doorbell_video`.
  Choose a camera for picture controls. Use the camera entities instead of
  `list_video_sources`. For `unlock_call`, select the door button and pass
  the incoming call ID.
- On the Classe 300X, replace both latest-message playback actions with
  `bticino_c300x.play_message`. Select `video_message` or `voice_memo`
  and the destination media player.
- Use Home Assistant script and alarm panel actions instead of
  `run_action` and `alarm_command`. For entrance actions outside the card,
  call the assigned button or script directly.
- Before updating, note your settings for **Visitor description announcement**.
  After updating, select **Monitor** instead of the description sensor.
  Recreate the automation if Home Assistant cannot load it.
- Remove the separate **Strict phrase decision** automation. Configure
  **Phrase check** in **BTicino Ring capture** instead. **Unlock on match**
  is off by default. **BTicino Automatic reply** answers a still-ringing
  call on a Classe 300X with PCMU and speaks your message. Do not have both
  automations answer the same call.

### Using the monitor

- **Smart Home panel:** on a Classe 300X with firmware 1.7.19, 2.0.2 or 3.0.6, the
  Home Assistant button on the monitor's main page opens a new touch panel
  with your rooms, favorites, cameras, energy, weather, calendar, to-do
  lists, visitors and alarm. Set it up under **Configure > Display >
  Smart Home**. Home Assistant uploads the panel program into the
  station's memory when needed; nothing is written to the station. The
  panel's own texts are German or English, following Home Assistant's
  language; entity names and states come in Home Assistant's language.
  It is the recommended display mode and comes first under **Display mode**.
- **Allow editing on the wall display** is on by default: anyone at the
  monitor can add Home Assistant entities to the panel and operate them.
  Switch it off under **Configure > Display > Smart Home**. Locks and alarms
  still need the **Locks and alarms with controls** list.
- **Configure > Display > Smart Home** holds all panel settings in one form.
  Expand a page and select the pencil next to a tile to edit its settings in
  the page row, shared with the wall editor. The form also grants lock and
  alarm controls, binds **Tile scripts** and has **Import dashboard tiles**,
  which copies tiles and simple cards, timer lists included, from a Home
  Assistant dashboard. Script gestures need their **Tile scripts** grant.
  In 3.7.0 the **Display** menu offered **Display and Display patch** and
  **Alarm (Alarmo)**, and **Display pages** and **Display tiles** once the
  Display patch was on. In App mode, to which the update switches, it lists
  **Display mode**, **Smart Home**, **Alarm (Alarmo)** and **Home buttons
  and actions**. **Display and Display patch**, **Display pages** and
  **Display tiles** appear only with **Display pages (QML, Legacy)**. The
  panel's tiles, permissions and dashboard import are in the **Smart Home**
  form.
- The panel's **Energy** page has overview, power profile, live power flow
  and balance views. Person and tracker tiles show the current location on a
  map. **Online street maps** (off by default) show OpenStreetMap streets
  behind maps; OpenStreetMap then learns the area shown and Home Assistant's
  public IP address. Without it, no map tiles are downloaded. Lists and
  pages scroll and turn by swipe, and light controls follow the finger.
- The wall editor's **+** offers **By entity**, with search, areas and a
  selection of several entities that can become tiles or a suggested page
  card, and **By card**, with the controls and page cards. Removing the last
  entity of a page card offers to remove the page. While you swipe, the next
  cards, menu choices or the name of the next view follow your finger; a
  short swipe slides back.
- The panel's **Clock** page card can follow another time zone, show
  12 hours, seconds or no date, and draw numbers, Roman numerals or other
  ticks on the analog dial.
- The panel's **Date** page card changes the month with its arrows or a
  swipe; a tap on the month returns to today.
- A panel map follows the finger while it is dragged and is redrawn by
  Home Assistant during the drag; the zoom buttons scale the current
  picture until the new one arrives.
- Online street maps on the panel fill from the centre, show the tiles that
  have arrived while the rest load, and request missing tiles again at most
  twice, never during a pause the tile server asked for.
- A tap on an entity in a panel page card runs the tap action set for its
  tile.
- The panel wall editor adds a **Shortcut** (an entity with its actions)
  and a **Heading** page, and a page card offers only entities it can
  draw.
- Panel Clock and Date pages hold no tiles or area; the wall editor asks
  to remove them first and opens the card's settings from the empty page.
- A new **Picture glance** panel page card shows an image with up to four
  live values along its lower edge.
- Conditional panel pages combine several conditions, compare numbers
  with a value or another entity, show their entities as a list, glance,
  gauges, grid or stack, and leave and rejoin the tab bar while the
  session runs. A new **Entity filter** page card shows only the entities
  that pass these tests.
- The panel's **Grid** and stack page cards show each entity as a value,
  button, heading, gauge or history graph, optionally after a clock. The
  wall editor previews page cards in their own arrangement.
- The panel's **Markdown** page card also inserts an entity's raw state
  with `{{ states('sensor.x') }}`. Nothing else is evaluated.
- New **Statistic** page card for the panel: the mean, minimum, maximum or
  change over the last 1 to 24 completed hours. **Statistics graph** can
  show minimum, maximum, mean, sum or hourly change, as lines or bars.
- A plant's detail view in the panel lists its reported moisture,
  temperature, conductivity, brightness, peak brightness and battery
  readings.
- Panel tiles can hide their name or icon and show another unit label. A
  new **Gauge** feature draws a semicircle with an optional needle, and
  **Color thresholds** colour a value bar or gauge by the reading, with an
  optional label that replaces it. The **Gauge** page card takes a unit,
  base colour and colour bands; gauges in a grid or stack use their tile's
  scale. The dashboard import takes Gauge cards and the name, icon and
  state switches of button and picture cards.
- A panel sensor tile's **Trend graph** shows 1 to 24 hours of hourly or
  ten-minute points, with optional lower and upper limits. The dashboard
  import takes the hours, detail level, limits and unit of a Sensor card
  with a line or no graph.
- A panel tile's mode or command row can list up to 16 chosen entries in
  your order, for example only Heat and Cool on a thermostat, and can show
  them as a dropdown. An alarm tile chooses its **Alarm modes**, Disarm
  included, also in its details, and the dashboard import takes them from
  Alarm panel cards and the Alarm modes feature.
- A panel weather tile chooses its **Forecast interval** (daily, hourly or
  day and night), can round temperatures and shows the forecast high and
  low, the precipitation amount or another provider reading such as dew
  point, gusts, cloud cover or UV index as its state content. The
  dashboard import takes these from Weather forecast cards, including those
  without the current weather.
- A panel tile's visibility can compare a reported attribute instead of
  the state with **Compare using**, for example a light's brightness. The
  rules of conditional pages and the Entity filter can also compare an
  attribute and offer **At least** and **At most**, which include their
  limit; a page can use rules alone. The dashboard import combines several
  visibility conditions on the tile's own entity into one range or state
  list.
- The panel's **Glance** page card can hide the name, icon or state of
  its entities (one stays visible), draws battery, light, switch and
  temperature symbols and fills the width when it has fewer than four
  entities.
- `bticino_c300x.panel_message` and the **Smart Home message** notify entity
  show a short line in the panel, optionally opening it first.
- An open Smart Home panel becomes read-only during a connection loss and
  reconnects without replaying taps. Door calls still take priority. You can
  disable Assist on the panel and keep a separate video volume per monitor.
- [Visitor reception](docs/classe-300x/2-use.md#visitor-reception) can greet
  a caller and choose between two spoken replies using local speech engines.
  It does not open the door.
- The panel's visitor page shows visits, photos and recordings with sound.
  New panels show it; turn it off under **Display > Smart Home >
  Visitor history**.

- An optional **Wi-Fi filter for multiple monitors (LLC-XID)** stops repeated
  responses on matching Classe 300X 1.7.19 and 2.0.2 and Classe 100X 1.5.8
  kernels. It is off by default and uses a separate GPL-2.0-only module.

- **Session diagnostics** shows the current call or view and the previous
  session. The answer source can distinguish the monitor, a remote answer
  and Home Assistant. If unclear, it stays **Indoor station**.
- **Outdoor call volume** and **Indoor call volume** are separate when
  reported by the monitor. **Display brightness** changes a lit Classe 300X
  screen without waking it or changing its default.
- On both models, **Show visitors on the monitor** displays up to
  12 recent visits on the display pages. It is off by default.
  Anyone at the screen can see the visits and available photos.
- **Learn hum filter** measures about 20 seconds of quiet door audio. A
  successful measurement selects **Learned** and updates **Hum profile**.
  The filter is off by default. Both models support learned filtering of
  the agent's audio. The Classe 300X also offers **Mild** and **Strong**,
  which affect calls in the manufacturer's app as well.
- **Soft busy tone** replaces the busy beeps with a short two-note sound.
  Turn the switch off to restore the usual beeps.
- On a **Classe 300X**, the **Star key** event reports presses and releases.
  Under **System and maintenance > Star key**, you can disable the key's
  original action. It stays enabled by default.
- If one lit monitor blocks video on another, enable **Release the video
  channel while the screen is on** under **System and maintenance >
  Advanced settings**. The default is off. Choose **Done** to restart
  the station, then let its screen go dark once.
- The station card can show the latest 25 events from the past seven days.
  Turn on **Show station event history** in the card editor. Picture settings
  are saved per entrance; **Reset** restores the station's values.
- **Reconfigure** changes connection details and keys. **Configure** holds
  the other settings. Video and audio access moved to **Calls and forwarding**. Picture
  settings are under **Video**, sound settings under **Audio**, and speech
  services and AI under **Speech and AI**.
- **Camera quality (High)** accepts up to 30 pictures a second and
  recommends 25. The old limit of 24 made the live view pause briefly about
  once a second. Choose 25 for most cameras or 30 for NTSC cameras.

### Maintenance and reliability

- Stopping the doorbell video also ends Home Assistant's stream of the
  station camera, so it no longer logs failed reconnects.
- The agent applies display, routing and media changes in memory at startup.
  Updates write fewer files to flash. Removing the agent restarts the monitor
  without these changes. The station's media account can remain until a
  factory reset. The legacy MQTT bridge has its own startup settings.
- If the display repeatedly fails to start, the monitor starts with its
  original files. Use the Repair **The station runs without the integration's
  changes** to reapply your settings. Automatic restarts wait for calls and
  playback to finish.
- **Station started** and **Flash writes since start** provide diagnostics.
  **Wi-Fi signal** is disabled by default on new installations.
- **Device agent status** and the diagnostics download show the Smart Home
  panel of the agent build: `panel_version` (the agent's version; the panel
  has none of its own), the first 12 digits of its SHA-256 (`panel_sha256`)
  and whether the agent holds it in memory (`panel_loaded`). The panel is
  updated with the agent only.
- The card subscribes only to the cameras it shows. The agenda stops polling
  calendars while the monitor is not displaying Home Assistant data.
- The card explains missing call forwarding. Saving **Calls and forwarding** no longer
  silently enables media access on installations that never configured it.
- On Classe 100X the display pages now use the configured UI port. After
  changing that port, restore and reactivate the pages. Memo controls are
  no longer offered on this model.

### Fixed

- Live video in a phone notification (Home Assistant iOS app) opens over
  WebRTC even when the app asked for HLS first. During an unanswered ring
  it shares the preview with the other viewers, without sound. Before, it
  failed with "RTSP busy".

## v3.7.0 - 2026-12-16

- Classe 100X firmware `1.5.8` is now supported. This stable release includes
  the changes listed under 3.7.0b1 below and uses the same station agent.
- When upgrading from 3.6.0, select the monitor in each existing ring automation
  and install agent 3.7.0 through the agent update Repair.

## v3.7.0b1 - 2026-12-16

- **Ring blueprints: select the monitor again.** The phone alerts for
  Android and iOS, the doorbell notification and the ring capture now ask
  for a **Monitor** and, if you want only one entrance, an **Entrance**.
  Open each automation made from them and select the monitor; until then it
  does not run.

- On a Classe 100X, the live view now calls the entrance by the station's
  own ID for it. Before, the station refused the call. An
  entrance missing from the station's list has no live view; it still shows
  its picture when someone rings.

- When the station refuses a camera call, the same camera now waits five
  seconds before accepting another stream request. This prevents rapid
  retries while the card stays open. Other entrances remain available.

- **Remove device agent** now checks whether you need to restore call
  routing or reboot the station before removal starts.

- Home Assistant now tells you when changing call routing requires a
  station reboot. Restarting the device agent alone is not enough.

- Turning off **Home Assistant media user** now keeps it off when Home
  Assistant reloads the station or restarts. To restore access, turn the
  switch back on.

- On a Classe 100X, **Configure** opens again. Before, it stopped with an
  error, so no setting could be changed after the setup.

- The ring-capture blueprint and privacy guide now explain when to turn
  off audio recording.

- After upgrading, run the agent update Repair to install agent 3.7.0.

## v3.6.0 - 2026-12-15

- On a shared bus, you can now filter door unlock and stair light events
  independently under **Configure > Devices and functions**. Both filters
  are off by default. When enabled, automations receive only events with
  a matching local command; other bus activity does not start the stair
  light timer. The event's `source` describes the command path, not a person.
- **Stair light address** is now the next step from **Devices and functions**.
  Keep the automatic address or enter P and N manually.
- After upgrading, run the agent update Repair to install agent 3.6.0.

## v3.5.0 - 2026-12-13

New:

- **Who is at the door?** After a ring, Home Assistant can describe the
  visitor image in one sentence, for example "A courier with a parcel".
  Choose an AI Task entity under **Configure > AI**; the sentence appears in
  the new **Visitor description** sensor for notifications and automations,
  and on the card's image and in its history. The image is sent
  only to the entity you choose; without one, nothing is sent.
- **What did the visitor say?** Choose a speech-to-text entity under
  **Configure > AI**, for example Whisper or Home Assistant Cloud, and Home
  Assistant writes down what was said in a ring recording with sound and in
  a new answering-machine video message. The text appears on the recording
  in the card's history, in the response of `capture_doorbell_call` for
  your own notifications, and for the latest video message as an attribute
  of the **Video messages** sensor. The sound is sent only to the entity
  you choose; without one, nothing is sent.
- **Quick replies:** when you cannot talk, Home Assistant says one sentence
  to the visitor, for example "Please leave the parcel at the door": it
  answers the ringing call, speaks at the outdoor unit with text-to-speech
  and hangs up. Set your sentences in the card editor (buttons under the
  picture while a call rings, up to five) and in the Android and iOS phone alert
  blueprints (up to three; on Android the **Reply** button shows them). For
  automations there is the action `reply_to_call`. Quick replies need the
  PCMU audio codec: firmware `3.0.6` always runs it; on `1.7.x` and `2.0.2`
  choose **PCMU** under **Configure > Video and audio > Audio codec**. They
  are not available on the Classe 100X, whose codec is Speex.
- **Longer calls:** a call that you answer from Home Assistant now lasts up
  to three minutes instead of one. Run the agent update Repair after the
  update.
- **Blueprint "BTicino Visitor description announcement":** says the
  visitor description of a ring on speakers in the house, optionally only
  when someone is home.

Breaking changes:

- **Wyoming transcription replaced:** the blueprint **BTicino Ring capture
  and Wyoming transcription** and the action `run_ring_wyoming_analysis`
  are gone. Choose your speech-to-text entity under **Configure > AI**
  instead (a Wyoming Whisper service appears there as an entity of Home
  Assistant's Wyoming integration) and build the automation from the
  **BTicino Ring capture** blueprint. An automation made from the removed
  blueprint no longer runs; delete it.
- **Strict phrase decision:** `evaluate_ring_analysis` and its blueprint
  compare the phrase with the built-in transcript of the ring recording.
  The `result_path` field and input are gone, and `expected_phrase` is now
  required. Upper and lower case, punctuation and extra blanks do not count;
  the whole text must be the phrase. Open an automation made from the
  blueprint and save it again.
- **One folder for recordings:** ring recordings, their work files (sound,
  pictures, details) and the files of the strict phrase decision now live
  only in `/media/c300x/`. Paths in `capture_doorbell_call`,
  `evaluate_ring_analysis` and the blueprints must be below `/media/c300x/`;
  `/config/c300x/` and `/config/www/c300x/` are no longer accepted. The
  sound, pictures and details of a recording are therefore listed in Home
  Assistant's media browser like the clips.
  Files that earlier versions left in `/config/c300x/` stay there, are no
  longer used, and can be deleted. If you set paths in an automation, change
  them to `/media/c300x/`.

Fixed:

- **Ring recording with sound while a card shows the ring:**
  `capture_doorbell_call` and the **BTicino Ring capture** blueprint were
  refused as busy whenever a card or another client showed the ringing
  call. The recording now answers the call, records beside them and hangs
  up; a card that only shows the ring gets no sound from it. When a
  recording is refused, the message now names the reason: someone is in the
  call, all places for viewers are taken, or the call is answered already.
  Run the agent update Repair after the update.

## v3.4.4 - 2026-12-12

Fixed:

- **Distorted live view sound with PCMU:** with the audio codec PCMU, the
  sound of a live view started from Home Assistant was robotic, because every
  piece of it was sent twice. It is clear now. Run the agent update Repair
  after the update.

## v3.4.3 - 2026-12-12

Fixed:

- **"Also ring Home Assistant" with Smartphone forwarding (#149):** the option
  could not be switched on. The Repair "Media user setup required" failed
  with "Device user setup failed" and the ring reached only the phone. The
  option now takes effect at once. Run the agent update Repair after the
  update.
- **Failed station changes name their reason:** when the station refuses a
  change, the Home Assistant log now also shows the reason the agent gives.

## v3.4.2 - 2026-12-11

Fixed:

- **Station stopped loading after the update (#147):** after the update to
  3.3.0 or later, a station that was set up with an early version could stop
  loading with "Cannot verify ownership of the station's changed identity"
  and lose all its entities, for example when its agent runs without key
  checking (Agent noAuth). Such stations load again. Update the integration
  and restart Home Assistant; no agent update is needed.

## v3.4.1 - 2026-12-10

Changes:

- **Back button on the dashboard page:** a short press on the round back
  button over the Home Assistant dashboard goes back one page in the
  dashboard, for example from the Energy panel to the view you came from.
  On the first page it leaves the dashboard page as before; holding the
  button leaves it at once. Going back needs the C300X Dashboard Renderer
  0.1.5 or later. The button is now a clean circle over the dashboard.
- **Moving the renderer to another monitor:** turn off Page 0 and save to
  release the renderer. This is required when the still picture uses HTTPS.
  To keep Page 0 active in view-only mode with an HTTP still picture,
  clear the touch address and save instead.
  If the app is still paired with a different monitor, the Page 0 form now
  names it instead of showing empty addresses. Removing the integration
  releases the renderer too. Releasing also removes the
  encryption of the renderer's picture: until you pair the app with a
  monitor again or stop it, it serves its stream and still picture
  unencrypted on your network, as before the first pairing.

Fixed:

- **Ring alert on the phone:** the Android and iOS call blueprints also
  clear the ring alert when the door was opened while the alert was still
  being delivered.
- **Camera tiles on the station display:** cameras whose RTSP session runs
  out after 20 seconds or less keep the view instead of dropping it, a slow
  connection to the camera no longer restarts the view, cameras that offer
  several H.264 formats show the selected format's picture, and cameras that
  name their video track with a path from the root (for example
  `/tracks/video`) start the view.

## v3.4.0 - 2026-12-09

New:

- **Home Assistant dashboard on Classe 300X:** Enable Page 0 to show a live
  Home Assistant dashboard on the monitor with the C300X Dashboard Renderer.
  Turning it off restores your saved tile pages. With https addresses, saving
  the page also pairs the renderer's video and still picture with the monitor,
  encrypted; update the station agent first when Home Assistant asks.
- **Encrypted camera streams on the display:** camera tiles on the station
  display accept `rtsps://` streams. The monitor connects only when the
  camera's certificate is trusted by the station and matches the camera's IP
  address; it never falls back to an unencrypted stream.
- **Smartphone forwarding:** Optionally ring Home Assistant alongside the
  smartphone without changing the station's forwarding mode.

Changes:

- **Media readiness:** The IPv4 firewall check evaluates the rules for the
  ports used by video and talkback.

## v3.3.0 - 2026-12-06

New:

- **Intercom calls:** the indoor station has a new event **Intercom call**
  for calls between the station and other indoor units. It fires `incoming`
  or `outgoing` when a call starts, `answered` and `ended`, with the
  direction, the kind of call (internal, external, general, pager) and the
  address of the other indoor unit, for use in automations;
  `peer_identified` fires when the other unit becomes known after the start.
  An internal or external intercom unit the station lists with its own bus
  address has a **Call** button on its device: the station calls that unit
  and you talk at the station; a refused call names the reason, for example
  that the station is busy. Two stations with the same address, which both
  ring for the door, can call each other this way. External units (indoor
  units of other apartments) need an apartment interface in the
  installation: without one, the station makes the call as an internal call
  to the same number, the event shows it with `requested_kind: external`
  once it is answered, and a call hung up before it is answered can keep the
  other unit ringing for up to 30 seconds, as when hanging up at the
  station's display. The indoor station's buttons **General call** and
  **Pager call** call every indoor unit at once, as the display's general
  call and pager do, and **Hang up intercom call** ends its intercom call,
  ringing or in conversation, as if you hung up at the station. The
  **Intercom** card of such a unit shows whether it is an internal or an
  external intercom and its calls (calling, incoming, in conversation, or
  the last call with direction, answer and time, and when an answered
  external call rang as an internal call), calls it with its call button,
  which waits while the station is in a call, and hangs up a call with this
  unit. If another call replaces the one shown, **Hang up** does not end
  the new call. Run the agent update Repair after the update.

Changes:

- **Outdoor units without a camera:** you can start a call from the audio-only
  card before the station knows whether the entrance has a camera. Answering
  an audio-only ring switches from the preview to sound without ending the
  call. If the entrance is still unidentified, the station card shows
  **Connected, audio only** when the answered call has sound but no video.
  The default entrance's media type does not override the actual caller's.
  While a known audio-only entrance rings, HomeKit gets no preview stream
  from that entrance.
- **Outdoor unit discovery:** the agent ignores caller messages on the shared
  bus outside a doorbell ring, so those messages do not add entrances to
  Home Assistant.
- **Station call state:** while the station places a call itself, for
  example an intercom call, the sensor shows the new state **Calling**
  instead of "Unknown"; while it plays a stored message or a stream to the
  app, it shows **Playback**. Run the agent update Repair after the update.
- **Live camera tiles on the station display** (Classe 300X with firmware
  1.7.19 or 2.0.2): a camera tile with a **Live stream address** no longer
  falls seconds behind the camera. Run the agent update Repair after the
  update.
- **Two stations in one Home Assistant:** a new station gets an ID based on
  its own Wi-Fi hardware address. Adding a known station at a new address
  with its saved keys keeps the existing entry and does not reinstall the
  agent. After reinstalling the agent, if it is still starting, retry
  verification without reinstalling again or entering the SSH login again.
  If adding a second station is refused, delete the first station,
  add it again, then add the second one.
- **Repairs** now say which station they belong to: each title starts with
  the station's name, so with two stations the two agent update Repairs, for
  example, can be told apart. A second station set up with the default name
  gets a number: **BTicino C300X 2**.
- **Card editor with two stations:** the device list of the outdoor unit,
  audio unit, camera, intercom and actuator cards shows the devices of every
  station, named with their station. Before, a card showed only the devices
  of the station it was set up with, so a device of the other station could
  not be chosen.

## v3.2.3 - 2026-12-05

Changes:

- **Outdoor unit cameras** in apps that open the stream directly, such as
  HomeKit, now show the visitor while the unit rings, also with sound turned
  on for the camera in HomeKit; until now their stream did not start during
  a ring. The sound is silent during the ring, as the station sends none
  before a call is answered. Run the agent update Repair after the update.
- **After a ring or a call from the card to the station**, the live view of
  an outdoor unit (in the card or in an app such as HomeKit), the **Camera
  quality** option and Assist on the station were refused as busy until the
  station's **Doorbell camera** had been opened once. They work again right
  after the call. Run the agent update Repair after the update.

## v3.2.2 - 2026-12-04

Changes:

- **Classe 300X with firmware 3.0.6:** Assist and spoken announcements
  (`tts.speak` to the station's **Speaker**, spoken notifications) no longer
  always fail as "busy": the agent could not tell on this firmware whether
  the station was using its sound. Run the agent update Repair after the
  update.
- **Classe 100X:** support is now marked as in testing instead of
  experimental: setup and the doorbell card run on Classe 100X stations.
- **Notifications:** a display alert, memo LED or spoken message the
  station cannot give is refused with a message that says the station does
  not offer it, or that its agent was not reachable when the integration
  started (then reload the integration), instead of a request to update
  the agent; on a Classe 100X the message no longer names the Classe 300X.
- **Doorbell card:** a notification link from a doorbell blueprint copy
  older than 1.9.0 (`c300x_ring_answer=1`) no longer answers the call. The
  integration's own blueprints are current; a copy you edited yourself
  needs the camera entity as the link's value.
- **Outdoor units without a camera (audio only):** the card has a new card
  type **Outdoor entrance without camera (audio only)**: its call button starts
  a call with sound and your microphone, as on the station, it shows that
  the unit has no camera instead of a picture, and the ring of the unit is
  answered from it with sound. An **Outdoor entrance** card of such a unit
  no longer stays at "Connecting" either: it switches to sound once the
  integration has learned that the unit has no camera, which the unit's
  **Camera** shows in its `video` attribute. Run the agent update Repair
  after the update.
- **Home Call:** when you call the station from the card in Chrome, Edge or
  the Home Assistant Android app, you now hear the person who answers at the
  station; before, only your microphone reached the station.

## v3.2.1 - 2026-12-03

Changes:

- **Floor bell** is disabled by default on new installations. With it
  enabled, HomeKit could link the station's doorbell camera to the floor bell
  instead of **Station ring**, so a ring at the door no longer rang in
  HomeKit. On an existing installation without a floor bell, disable the
  **Floor bell** entity and reload the HomeKit Bridge. Enable it in the
  entity settings when a floor bell is wired.
- **Door unlock** opens the lock of the outdoor unit at that unit's own
  address. On a station whose default outdoor unit is not at address 20
  (for example a single unit at 21), the door did not open from Home
  Assistant: only the key light on the station came on, and the unit's
  **Door** event did not fire when the door was opened. On such a station a
  separate lock button on the station device for that address goes away;
  use the unit's **Door unlock** in automations and dashboards. Run the
  agent update Repair after the update.
- **Outdoor unit cameras** also show their picture in apps that open the
  stream directly, such as HomeKit; until now only the card showed it. Run
  the agent update Repair after the update.
- **Talking to the door:** speech from Home Assistant reaches the door
  without a growing delay and without dropped words, in a live view, an
  answered ring and a call with the home. Until now the agent sent it too
  slowly (about 40 instead of 50 packets a second), so the speech fell
  further behind and about a fifth of it was lost. Run the agent update
  Repair after the update.

## v3.2.0 - 2026-12-03

New:

- **Live camera on the station display** (Classe 300X with firmware 1.7.19
  or 2.0.2): a camera tile with a **Live stream address** (options,
  **Display tiles**) shows that camera's live picture on the whole display
  when you tap it. The screen stays on during the view for up to 3 minutes.

Changes:

- **Agent status** no longer stores a new set of attributes in the Home
  Assistant database every five minutes: the agent's uptime stays visible on
  the sensor and is no longer recorded.
- **Actions** show their names, descriptions and fields in German, Spanish,
  French and Italian. Until now only four of the eighteen actions were
  translated; the others were shown in English.
- **Station display:** the pages do less in the background. Each page
  reads only the events it shows, and the home page reads its counts only
  while the screen is on.
- **CPU usage:** the station sends its CPU value to Home Assistant only when
  it changes by the configured threshold (5 points by default), not at every
  30-second sample.
- **Card:** the card keeps the last picture on screen while a view starts and
  switches to the live picture when it arrives, instead of going black during
  the wait.
- A view or a ring no longer starts with a burst of picture noise, on Low
  and on High. In some starts the station sends noise until the outdoor
  unit's camera signal is there; the stream now begins at the next keyframe
  instead of with the noise and the broken frames that followed it. Seen and
  measured on a Classe 300X with firmware 1.7.19; the same check runs on
  every station.

## v3.1.0 - 2026-12-02

3.1.0 shows every outdoor unit of a station as its own device (issue #53)
with its own camera, door button and events, reads the station's own devices,
activations, call state and door contacts, and makes a Classe 300X an Assist
satellite. Everything below is new against 3.0.0. The release changes
devices, entities, actions, events and blueprint inputs; after the update the
Repair **Ring event and door button on the default outdoor unit** and the
[3.1 migration guide](docs/migrate-to-3.1.md) list what to redo.

The betas of 3.1.0 ran on a Classe 300X with firmware 1.7.19 and one outdoor
unit: the agent update from 3.0.0, the outdoor unit devices and their
entities, unanswered rings and rings answered on the station display, the
unit's live view with its sound and its saved pictures were fine. Several
outdoor units were checked with the recorded messages of a station with
three units, not yet on such a station.
Firmware 2.0.2 and 3.0.6 and the Classe 100X on 1.5.8 are not yet tested on
a device. Assist is tested on 1.7.19 (microphone, tones,
talk key and spoken answer), not on 2.0.2; on firmware 3.0.6 its microphone
path has not run at all.

Breaking changes:

- **Make a Home Assistant backup before the update.** 3.0.x cannot load the
  updated entry; going back needs this backup.
- **Run the agent update Repair.** The native agent changed. Until the
  Repair has run, the integration's entities are unavailable and the
  `device_id` of `bticino_c300x_agent_event_received` is `null`; rings and
  other station events still reach automations.
- **Blueprints:** automations made from the ring blueprints (**Doorbell
  notification**, **Ring Call Android phone alert**, **Ring Call iOS phone
  alert**, **Ring capture**, **Ring capture and Wyoming transcription**) do
  not run until their **Doorbell** input is selected again: the outdoor
  unit's **Doorbell ring event**, or the **Station ring** for every ring.
  The **Calendar display reminder** takes the **Door station** device, the
  **strict phrase decision** the **Door** device (station or outdoor unit)
  instead of an entry ID; `lock_id` is gone. Copies of the blueprints that
  you edited are not replaced; import them again.
- **Outdoor units are devices.** The **Doorbell ring event** and the door
  button move to the device of the default outdoor unit. Their entity IDs
  and history stay; their displayed names now start with the unit's name.
  The **Doorbell camera** stays on the indoor station.
- **Door unlock button:** the attribute `lock_id` (`default`) is replaced by
  `lock_address`, the bus address of the unit's lock (for example `20`);
  `lock_name` is that lock's name, else the unit's name.
- **Doorbell ring event:** it now fires when the station has named the
  calling unit, about 0.3 s after the ring and at most 1 s. For the fastest
  reaction use the new **Station ring** event. The attributes `event_key`,
  `event` and `video_available` are gone, and so are all other fields of
  the station event that the ring carried along (for example `entry_id`,
  `event_at` and `event_label_<language>`). It carries `call_id`, `unit`,
  `unit_name`, `attribution` and `press_seq`; `last_ring_at` and
  `camera_entity_id` stay.
- **Removed entities:** the **Doorbell state** sensor (use the outdoor unit's
  **Call** sensor), the diagnostic **Device event** entity (use the event
  entities or `bticino_c300x_agent_event_received`), and the **Camera
  resolution** and **Audio codec** selects (now options, see Video, sound
  and pictures). Automations that set the selects with
  `select.select_option` need a change.
- **Actions take a target** (one station or one outdoor unit, as a device or
  entity) instead of `entry_id`. `answer_doorbell_call` and
  `hangup_doorbell_call` are now `answer_call` and `hangup_call`.
  `evaluate_ring_analysis` no longer takes `lock_id`: it opens the door of
  the unit that rang.
- **Removed actions;** press the buttons with `button.press` instead:
  `unlock_door` (the unit's **Door unlock**), `stair_light` (**Stair
  light**), `run_device_activation` (the activation's button),
  `stop_doorbell_video` (**Stop doorbell video**), `reboot` (**Reboot**),
  `reload_gui` (**Reload device display**), `delete_latest_video_message`,
  `delete_latest_text_memo` and `delete_latest_voice_memo` (the **Delete
  latest ...** buttons). For a stair light at an address of its own, add a
  manual function of type **Stair light** and press its button.
- **Notifications:** the `mode` field is gone; a call that still sends it is
  refused. Use the switches: `display` -> `display: true`, `speech` ->
  `tts: true`, `both` -> `display: true` and `tts: true`, `led` ->
  `led: true`.
- **`bticino_c300x_action_received` is removed.** React to the entity that
  was switched, or to the new **Door** and **Stair light** events.
- **`bticino_c300x_agent_event_received`** carries `event_type` (a fixed key
  such as `door_unlock_started`, no longer a translated text), `entry_id`,
  `device_id`, `unit`, `call_id`, `event_at` and `data`. The fields `event`,
  `event_key`, `event_type_key`, `event_name`, `event_value`, `event_label`,
  `event_label_<language>` and the top-level `address` (now in `data`) are
  gone. **Automations that filter on `event_key` (for example `event_key:
  doorbell_pressed`) no longer fire: replace `event_key` with `event_type`
  (`event_type: doorbell_pressed`).**
- **Activations: the type Light is gone.** The update removes your Light
  activations. The station's actuators and stair light now come from the
  station itself.
- **Stair light address:** **Automatic** now switches the stair light at the
  station's own address, as its display does (before: the fixed address
  `10`). The **Manual** address (P and N) is used as before; the **Stair
  light** activation it builds has no button of its own any more, the
  **Stair light** button does the same.
- **Locks of the outdoor units:** a lock activation at the lock address of an
  outdoor unit, read from the station or added by you, is now that unit's
  **Door unlock** button, which takes the activation's name. Its old
  activation button is listed as no longer provided and can be deleted.
- **Doorbell calls on High:** on a Classe 300X with firmware 1.7.19 or
  2.0.2 the live picture of a ring now starts on High, where 3.0.x used
  Low. Set **Doorbell calls** to Low to keep the old picture.

Outdoor units and calls:

- **Every outdoor unit is its own device** below the station, also when there
  is only one: a **Doorbell ring event**, a **Door** event, a **Door
  unlock** button, a **Call** sensor (`idle`, `ringing`, `answered`,
  `viewing`, with `call_id`), a **Camera** and a **Save images** switch; a
  **Door contact** sensor where the unit is wired with one. The station
  names its units from its own configuration; a unit that is not configured
  appears with its first ring. The device of a unit the station no longer
  reports can be deleted.
- **A camera per entrance.** Where the station can show an entrance on its
  own, the outdoor unit's **Camera** shows it on request, with the door
  sound, in Home Assistant's camera views and on its card. Without an open
  view it shows its own last saved picture, also in tiles, picture cards and
  the station display's picture tiles. The **Doorbell camera** on the indoor
  station follows the entrance that rings.
- **Talk to an outdoor unit** through its **Camera**: in its card's live
  view, and in Home Assistant's camera view with **Talk through the Home
  Assistant camera view** on.
- **Station ring:** a new event on the station that fires at once with every
  ring, with the same `call_id` as the unit's ring event. **Floor bell**
  fires for the separately wired button at the apartment door, where the
  agent can read that input; it starts no call.
- **Door** event on every outdoor unit (`opened`) and **Stair light** event
  on the station (`activated`), whatever opened the door or switched on the
  light: the button, the station or the manufacturer's app. A door opened
  during a call carries its `call_id`.
- **Station call state:** a new sensor shows what the station itself does
  with a call: `idle`, `setup`, `ringing`, `viewing`, `waiting`,
  `conversation`, `answering_machine`, `greeting` or `recording`.
- **Calls have an ID.** `answer_call` and `hangup_call` take an optional
  `call_id`: a call that is over, no longer current or of another unit than
  the target is refused and nothing is sent to the station. The new action
  `unlock_call` opens only the confirmed caller's door during that call.
- `activate_doorbell_video` with an outdoor unit as target shows that unit;
  without one it shows the unit of the current call, else the default unit.
- **New station events** on `bticino_c300x_agent_event_received`:
  `call_caller_identified`, `call_answered`, `call_view_started`,
  `call_ended`, `station_call_state`, `outdoor_units_changed`,
  `floor_bell_pressed`, `door_opened` and `door_closed`. Every station event
  reaches Home Assistant whatever entities are enabled, and the logbook
  shows it on its device in your language.
- The ring events keep `last_ring_at` across a restart.

Cards:

- **The station card follows the call:** it shows the calling unit's name.
  During a ring its door button opens only the confirmed caller's door.
- **Cards for each entrance, camera and device:** the card setup Repair adds
  the station card and, if you want, a card for each further entrance,
  configured camera and device. It is offered again when the station reports
  new equipment and writes nothing before you confirm. In the card editor,
  **Card type** and **Device** pick a card for one device.
- **Entrance card:** **Stream** shows that entrance with its sound, **Stop**
  closes the view. When that entrance rings, its card shows the call next to
  the station card; **Answer** and **Hang Up** appear only when the station
  has confirmed this entrance as the caller.
- **Two cards at once (#120):** cards or browsers on the same entrance share
  its view; the one that started first talks, the others listen. Starting
  another entrance or camera ends the running view, and its card says so.

Assist (Classe 300X; not on the Classe 100X):

- **The station is an Assist satellite** where its agent offers the
  microphone and the **Speaker**: press **Talk to Assist** and speak; the
  answer comes over the station's speaker. The station has no wake word: its
  microphone opens only for a press or when Home Assistant asks, each time
  for at most 20 seconds, and a ring, a call or a camera view always wins.
- **Talk key on the display:** with the display pages on, a tap on the
  house symbol of the station's home page does the same as **Talk to
  Assist**, and a tap while the station listens ends the listening. A green
  dot at the symbol means "speak now", a grey one that the assistant is
  thinking or answering.
- **Assistant** selects the Assist pipeline, **Finished speaking
  detection** how long a pause ends what was said. **Listening tone**
  (switch, on by default) plays a short tone right before the microphone
  opens and right after it closes.
- When the assistant answers with a question, the station listens again
  after the answer, without another press.
- `assist_satellite.announce`, `assist_satellite.start_conversation` and
  `assist_satellite.ask_question` work with the station.

Devices and functions of the station:

- **Devices and functions** (before: **Activations: locks, lights, stair
  light**) lists what the station is configured with, the outdoor units seen
  on the bus and your manual functions, during setup and under
  **Configure**. **Read inventory again** reads them anew.
- Configured hardware with its own bus address, such as a separate camera
  (TVCC) or an intercom, is a device below the indoor station with a **Bus
  address** diagnostic. A configured camera with an addressed video stream
  gets a camera entity of its own, listen only. The new action
  `list_video_sources` lists the configured cameras.
- **Activations from the station.** The actuators the station is set up with
  get buttons, named as on its display. The door button of an outdoor unit
  has its lock's name (for example **Hoftor**). A manual function of the
  same type and address replaces the station's. The activation buttons'
  attribute `source` is `config` or `station`.
- **Stair light on time** optionally shows the stair light as on for a set
  time after each press, whoever pressed. It is an estimate, not feedback
  from the lamp; the **Stair light** event then also fires `deactivated`.
- The stair light is released 100 ms after it is switched on, as the
  station's display does.

Video, sound and pictures:

- **Configure > Video and audio** holds the live video and sound settings,
  the audio codec, the video resolution, the camera quality and **Visitor
  Snapshot**.
- **Video resolution** (Classe 300X firmware 1.7.x and 2.0.x) sets High or
  Low for **Live view**, the station camera and, on 1.7.19 and 2.0.2, an
  outdoor unit's **Camera**, and on 1.7.19 and 2.0.2 for **Doorbell
  calls**, the live picture of a ring and its visitor image. It replaces the
  **Camera resolution** select; Live view keeps the value you had. A change
  applies to the next stream without a restart.
- **Audio codec** (Classe 300X firmware 1.7.x and 2.0.2) is an option
  instead of a select. It shows the codec the station runs and says why a
  change was refused.
- **Camera quality (High)** and **(Low)** are set separately on firmware
  1.7.19 and 2.0.2. The forms show factory, recommended and active values
  and each size's aspect ratio, and offer 5:3 sizes where the station allows
  them. Setup saves recommended values only when you select them.
- **Save images** is a switch on the station, on every outdoor unit and on
  every camera device. Off stops saving for that device and hides its saved
  images everywhere, the media browser included.
- **Visitor images:** an outdoor unit's or configured camera's open view
  saves a still from its own picture. With **Doorbell calls** on High, a
  ring's visitor image is taken from the High picture. The delay starts with
  the first complete picture; a door unlock during the delay takes the image
  at once. A station image or ring recording is listed under an outdoor unit
  only when the station proved that unit for the call.
- **Ring recordings:** a ring can be recorded before its entrance is known.
  A ring analysis opens a door only with a recording of the confirmed press
  and entrance, and says why when it cannot.
- **Live video starts sooner,** and live audio and video reach Home
  Assistant more evenly.
- **PCMU after a new installation:** on a Classe 300X with firmware 1.7.x
  or 2.0.2, a new installation switches the sound to PCMU and restarts the
  station once at its end, as soon as no call or stream is running.
  Existing installations, reinstalls and agent updates keep their codec.

Network and setup:

- **Wi-Fi signal** and **Wi-Fi link rate** sensors, and a **Wi-Fi power
  save** switch: off keeps the station's Wi-Fi awake for quicker answers on
  the network.
- **Home Assistant over HTTPS:** with the Home Assistant address left empty,
  the station uses Home Assistant's internal URL, over HTTPS when that URL
  is `https://` with a host name. Repairs explain when the station has no
  usable `https://` address, cannot reach it or does not trust its
  certificate.
- Media readiness reads the media ports as open on a station whose firewall
  is off. A firewall rule of your own before the integration's rules makes
  Repairs show **firewall rule blocks the media ports**, which says what to
  change.
- When another tool replaced the station's call routing, Repairs say so and
  what helps. After a reflash, add the integration again with **Install
  native agent**: the agent is installed into the existing entry once the
  station is proven to be the same. If the display pages were on, a Repair
  brings them back on the Classe 300X; on the Classe 100X press **Activate
  display pages**.
- Setup recognises a Classe 300X2, which is not supported, and installs
  nothing on it.
- SSH error messages say that setup needs SSH root access.

Blueprints:

- The phone alerts stop ringing when a **Door** event of one of the
  station's outdoor units fires, whatever opened the door.
- In the phone alerts and ring captures the **Doorbell** input says not to
  pick the **Floor bell**, which starts no call.

Fixed:

- **Ringer volume** set in Home Assistant now changes the station's own
  ringtone setting, which the next ring uses.
- **Device CPU** no longer shows too high values.
- The **Device agent diagnostics** sensor no longer shows "RTSP busy" when
  Home Assistant opens a live view, and shows the end of a call within
  seconds instead of minutes. **Download diagnostics** names the step at
  which a station video start failed, and when.
- The dashboard's card picker lists custom cards again (#133).
- A station whose agent was removed with an earlier version and installed
  again can set up the Home Assistant media user again (#134).
- The station keeps its identity when the order of its network interfaces
  changes; its model and firmware are read from the station itself.
- The station's camera shows a picture when the outdoor unit is not at the
  default address: it calls the station's default outdoor unit and, when
  none is there, another outdoor unit the station knows. When no outdoor
  unit answers the station, a Repair names the address.
- The Alarm page on the station display no longer stays on an old state
  after it missed an update.
- English and French texts use the same words for the station and the stair
  light.

Documentation:

- The setup pages say that SSH root access is needed and that this project
  provides no firmware images, tools or rooting instructions.
- The [3.1 migration guide](docs/migrate-to-3.1.md) lists the replacements
  for removed entities, actions, events and blueprint inputs.

Going back to 3.0.x needs the Home Assistant backup from before the update:
3.0.x cannot load the updated entry.

## v3.0.0 - 2026-11-28

3.0.0 puts the Classe 300X and, as an experiment, the Classe 100X into one
package. Everything below is new against 2.10.0. The betas of 3.0.0 ran on a
Classe 300X with firmware 1.7.19: the agent update from 2.10.0, the entities,
the Display patch, the live view, an answered call, the door level in the
station's audio chip and a function test (picture controls, display notice,
ringer mute, text memo, display reload, agent restart, diagnostics) were fine.
Firmware 2.0.2 and 3.0.6 and the Classe 100X on 1.5.8 are not yet tested on
a device.

Breaking changes:

- **Door station sound: two settings instead of two gains.** "Live audio
  level" and "Volume of ring recordings" are replaced by **Door level** and
  **Fine adjustment** under **Configure > Video and audio** (details below).
  The old values are not taken over; the new defaults (Stock, 0 dB) apply.
  Ring recordings now have the live level, so with the old default of +6 dB
  they are about 6 dB quieter than in 2.10.0. For about the old recording
  level, set **Door level** to +6 dB; this also raises the live sound.
- The camera attribute `doorstation_audio_gain_db` is removed; templates that
  read it need a change.
- The native agent is rebuilt as **3.0.0**; an agent update is required.

Sound and picture:

- **Clean picture from the first frame.** Live video starts with a complete
  picture in the live view, the ring preview and an answered call, instead of
  a grey or broken image until the next full frame.
- **Door level** (Stock, +3, +6, +9, +12 dB; default Stock) raises the voice at
  the source: on a Classe 300X in the station's audio chip, before the sound
  is compressed; on the Classe 100X in the agent. **Fine adjustment** (-10 to
  +10 dB) adds to it. Both work the same with Speex and PCMU, in the live
  view, during a call and in ring recordings, which now have the same level
  as the live sound. On a Classe 300X a door level above Stock also makes
  calls answered in the BTicino app louder; set it to Stock (or remove the
  agent) before going back to 2.10.0 or older. The card plays the sound as it
  comes and no longer adds its own gain.

Setup and installation over SSH:

- A new Classe 300X setup offers **Home Assistant pages on the display**
  switched on where its display can take them, so the station gets the
  display pages right away. Existing
  entries keep their setting; on a Classe 100X it stays off, because its
  pages are activated separately.
- **Reinstall when the keys are lost.** When Home Assistant no longer has the
  agent's keys, for example after Home Assistant or the integration was
  installed again without a backup, the key dialog in setup and in the
  re-authentication offers **Reinstall the agent**. Home Assistant installs
  the agent again over SSH with new keys and keeps them; the display pages
  stay. An existing entry of the station gets the new keys, no second entry is
  created. Once the keys are on the station, Home Assistant keeps them even
  when a later step fails, and a retry finishes cleanly. A reinstall from
  the re-authentication or the agent update Repair stops before changing
  anything when the address leads to a different station.
- Adding a station again with its keys while an entry from an older release
  still points at it updates that entry instead of creating a second one.
- Setup can log in with an SSH key (OpenSSH or PEM, optional passphrase)
  instead of or next to a password; it is used for the installation only and
  not stored. RSA and ECDSA keys work on every firmware, Ed25519 keys only on
  3.0.6.
- A login without root rights (for example `bticino2`) gets a clear message.
- Own messages when SSH on the station cannot be reached, when the station
  accepts key logins only, and when Home Assistant cannot load its SSH
  package. When Home Assistant cannot install its SSH package but a usable
  one is already there, the installation goes on with it.
- Setup installs nothing on a device that is not a BTicino station.
- Stations whose SSH offers an ECDSA, Ed25519 or SHA-2 RSA host key are
  accepted.
- After the station was flashed again, an outdated firewall backup no longer
  stops the installation.
- A station without the firewall file `/etc/network/if-pre-up.d/iptables` is
  installed with firewall management switched off instead of failing. Where
  that file or a directory above it is a link, the installation stops before
  it changes anything. On the Classe 300X firmwares 1.7.19, 2.0.2 and 3.0.6
  the file is a regular file, so nothing changes there.
- Manual setup says **C300X/C100X** in its texts until the station has
  answered and its model is known. While the model is still unknown, setup
  tries the C100X factory password after the station refused the C300X one,
  before it asks for a login.

Names and languages:

- **New name: BTicino C300X/C100X.** HACS and Home Assistant show the
  integration under this name; entries, entities and services keep theirs.
- **Names without the model.** The card picker lists the card as **BTicino
  Doorbell Call Card** (before: C300X Doorbell Call Card). The blueprints are
  called **BTicino ...** instead of **C300X ...**, their device input is called
  **Door station**, and the services are listed without "C300X" in their names
  (for example **Run action** instead of Run C300X action). Only the displayed
  names changed: the card type `custom:c300x-doorbell-call-card`, the service
  IDs, the blueprint files and every entity stay as they are, so existing
  dashboards and automations keep working without a change.
- The device page shows the station's board as hardware version and its
  article number as model ID.
- **Spanish.** Home Assistant texts, the card, event labels, memo and video
  message names and the station display pages are available in Spanish. The
  station pages follow the station's language on the Classe 300X; the Classe
  100X shows English, because its firmware reports no language. The
  forwarding text on the station is renewed by the agent update Repair.

Switches:

- **SSH:** where another tool runs its own SSH service, the switch shows SSH
  as on, names that tool and cannot be switched.
- **Legacy MQTT bridge:** when switched off, the old bridge stays off even when
  a watchdog of the rooting tool tries to start it again; switching it on, or
  removing the agent, gives it back.

Classe 100X (experimental):

- Setup recognises a Classe 100X on firmware 1.5.8 and asks for an explicit
  confirmation before it installs anything. A Classe 300X is never asked.
  It is not yet confirmed on a device ([issue #51](https://github.com/memphi2/ha-bticino-c300x/issues/51)).
- With active display pages, the agent update Repair renews the pages when the
  update brings newer ones: the station reboots once, after it has been idle
  for about two minutes, never during a call and only while the maintenance
  reboot is allowed. A station with the original display is not rebooted.

Fixed:

- After the camera's entity ID was changed, the camera refused every stream
  with "Camera is unloading" until the integration was reloaded.
- After the audio codec select's entity ID was changed, a codec change did not
  finish after the station's restart and the select stopped updating until
  the integration was reloaded.
- A Display patch write that failed and could not be rolled back, or that had
  to be stopped, left a copy of the display files in the station's memory
  until the next restart.
- The SSH password in the agent update Repair is now hidden while you type.

Documentation:

- The documentation is rewritten per model. The README is a short overview
  with five steps for each model (setup, use, station display,
  troubleshooting, update and removal); every page ends with a link to the
  next step. One reference page lists the features per model, the options,
  entities, actions, Notify fields and events.
- The setup page names the third-party projects for SSH access per firmware,
  also davemajor's USB root for 3.0.6, which sets up SSH key login, and
  assumes a clean firmware with only SSH enabled.

## v2.10.0 - 2026-11-25

2.10.0 adds firmware 3.0.6 (Classe 300X hardware revision 4) to 1.7.x and
2.0.2. Everything below is new against 2.9.2. On a 3.0.6 station a tester
checked that the display pages load at start and that the Alarm and Home
Assistant buttons sit in the right place; the rest of the 3.0.6 support is
not yet tested on a device.

Firmware 3.0.6:

- The **Display patch** works on 3.0.6, whose display program carries its
  pages inside itself. The station gets the same pages as on 1.7.x and 2.0.2:
  the **Alarm** and **Home Assistant** buttons with the house symbol on the
  home page, the Alarm, Home Assistant and Energy pages and the
  **Integration** tab in the station's **Settings**. **Home page buttons**
  offers **Stock view** and **Fixed side by side** here too. The fix for lost taps
  is not part of it on 3.0.6.
- The display restarts after a change one restart at a time and only after
  the old display has ended, with a pause of 5 s in between; several changes
  close together end in one restart. A restart that takes longer than a
  request is reported as running (`gui_restart: pending`), and Home
  Assistant and the installers wait for its outcome instead of reporting a
  failure. An agent update restarts the display once.
- A display that fails with the pages is restarted once more and then starts
  as shipped until the station restarts; the patch status reads **applied,
  but the display started as shipped**. Turning the **Display patch** switch
  on, the core hook Repair or an agent update tries the pages again; saving
  the display settings does not.
- A display step that fails during an install from Home Assistant or an agent
  update no longer fails the install or update: the step stays owed, and the
  core hook Repair stays until it has run again. A step that could not run at
  all (no connection, agent busy, rejected key) still fails.
- The agent knows the display program of firmware 3.0.6. On another build
  it applies the pages only when it finds exactly one matching set of pages
  in the program and the start script is the original one of 3.0.6;
  otherwise the display stays as shipped, the agent runs without the display
  pages and Repairs says why.
- The camera's stream on 3.0.6 offers the sizes 320x240, 352x288, 400x288
  (factory), 480x288, 640x384, 640x480, 704x576, 720x432 and 720x576. Sizes
  other than the factory one are not yet tested on a station.
- **Quick Start** also links Dave's guide for rooting a station on 2.0.2 or
  3.0.6 ([davemajor/c300x-root](https://github.com/davemajor/c300x-root)), a
  third-party project used at your own risk.

Station (all firmwares):

- The **Integration** tab is laid out as one aligned column. A long address
  takes at most two lines and always keeps its start and its port in view;
  the row is called **Address**. A message of the tab (a setting
  not saved, SSH, restart, removal) shows at the foot of the tab, where it
  stays in view, instead of at the end of the page.
- The home page layout **Stock** is now called **Stock view** (de
  **Werksansicht**, fr **Vue d'usine**, it **Vista di fabbrica**) in the
  Display options.
- **Energy**: the hour labels of the **Today** view sit below the bars, and
  the flow arrows stay on their lines in every direction.
- The consumers view of the Energy page is kept while the notification list
  or the **More** list covers it: the bars are not built again and the
  scales do not jump when the list closes.
- A display notification no longer shows a black band above its button, and
  its message area ends on a whole line.
- Opening a dashboard page no longer writes two warnings into the station's
  log.

Home Assistant and agent:

- **Save images** shows the cause of its last failure in words; the
  attribute `last_failure` keeps its codes for automations and is absent
  while images succeed.
- A visitor image that is stored after the capture's time limit counts as
  saved: it becomes the preview and is linked to the visit.
- A display restart or a display repair that runs past its time limit
  finishes instead of leaving the display off, and Home Assistant waits for
  its answer. A write of the media-user label that hangs ends after its time
  limit and is rolled back, and the agent stays responsive meanwhile. A
  display step of the SSH install that runs past its time limit is rolled
  back on the station.
- A repair that was confirmed finishes even when the browser tab closes or
  the connection drops meanwhile, the agent update with its reload included.
  When Home Assistant stops while the station applies an agent update, the
  next start still offers the repair that brings the display pages back.
- The native agent is rebuilt as 2.10.0; an agent update is required.

## v2.9.2 - 2026-11-25

Station:

- The tab the Display patch adds to the station's **Settings** is called
  **Integration** (it **Integrazione**) instead of **Home Assistant**. The
  **Home Assistant** button on the home page keeps its name.
- The switch **HA feedback** on that tab is called **Status messages** (de
  **Statusmeldungen**) and now also covers the Alarm page: switched off, the
  routine lines there ("Connected", "Checking", "Sending", "Ready to arm",
  "Action sent") are hidden like on the Home Assistant page, and so is the
  routine line under the notification list. Errors, a required PIN, sensors
  that block arming, connection warnings and the alarm state stay visible.
- A house symbol beside the power button of the home page shows the
  connection to Home Assistant. It gets a yellow exclamation mark when the
  station cannot reach Home Assistant; a tap opens **Settings > Integration**,
  which names the reason. The page then keeps asking every five minutes, so
  the **Alarm** and **Home Assistant** buttons come back by themselves.
- The **Integration** tab starts with a status block: whether Home Assistant
  is reachable (with the reason if not), the address the station calls it at,
  the last contact, and the versions of integration, agent and firmware. Most
  of it also shows while Home Assistant cannot be reached. The tab is laid out
  like the station's own settings tabs, in a centred column.
- Two Display options can now also be switched at the station, on the
  **Integration** tab: **Keep page open in standby** and the page change
  (favourites bar or arrows). The value is stored in Home Assistant and shows
  the same in the integration's options; changing it on either side does not
  reload the integration.
- The status line of the **Alarm** page ("PIN required: Away") is readable on
  every station background: it sits on a dark panel with white text and
  shows the status colour as a small marker.
- **Agenda**, **Leave home** and **Situations** no longer end on a row cut in
  half: the lists show whole rows, stop on a row and have a thin scroll bar
  while there is more. On **Leave home** the alarm row and the actions such
  as "All off" stay fixed under the checks and are fully visible.
- A display notification now looks like the station's own popups: a grey
  panel on black with the station font and a grey button. The severity shows
  as a small coloured marker instead of colouring the whole box.
- The **Alarm** and **Home Assistant** buttons on the home page draw their
  icons at the size of the station's own button icons, and the label
  "Home Assistant" is shown in full instead of "Home Assist…".
- An error, warning or PIN prompt on the **Alarm** page and in the header of
  the **Home Assistant** page is no longer replaced at once by the routine
  line of the next status read ("Connected", "loaded"). It stays until
  the first status read after at least 30 seconds, unless a new command, a
  newer message or a failed read replaces it earlier.
- The texts of the station pages are spelled properly in German, Italian and
  French, with umlauts and accents ("PIN benötigt", "Umidità", "Arrêt")
  instead of stand-ins such as "benoetigt".
- **Reboot station** and **Remove agent** on the **Integration** tab now ask
  in the station's own confirmation window with **Yes** and **No**, and say
  what happens, instead of showing a second button further down the tab.

Notifications and card:

- A display notification whose message is longer than 500 characters is now
  shown, cut to 500 characters and ending with "…", instead of being refused
  with an error. Spoken notifications keep the full text.
- With a camera picture that is not 5:3 (for example 688x480 or 704x576),
  the doorbell card no longer changes its height at every stream start and
  stop while it shows a visitor snapshot. The card keeps the shape of the
  camera picture; a snapshot of another shape is shown inside it.

Fixed:

- **Restore Home Assistant media-user setup** no longer removes the user and
  the call routing when the label could not be taken off the display (for
  example after a failed display restart); it reports the failure and leaves
  the setup complete.
- Setting up or restoring the media user is no longer reported as failed
  while the station is still writing the label.
- Writing a text memo while a call or stream is running fails with a clear
  message ("The station is busy with a call. Try again after it ends.")
  instead of the general agent error.
- A visitor image that could not be taken now logs a warning with the cause,
  and the **Save images** switch shows it as the attribute `last_failure`
  until an image succeeds again.

Documentation:

- **Quick Start** links the community project that describes rooting a
  station (third party, at your own risk).

## v2.9.1 - 2026-11-24

Station:

- The Display option **Home page buttons** calls the station's own layout
  **Stock** (de **Werkseinstellung**) instead of **Like the original**. Only the
  name changes; the stored setting stays as it is.
- Text memos written from Home Assistant are saved by the station itself, the
  way its own display saves them. The new memo shows on the display at once,
  without a GUI restart, the memo badge counts it correctly, and it can be
  deleted on the station and from HA.
- Memos deleted from Home Assistant disappear from the station display without
  a GUI restart. A delete the station refuses fails at once with
  `memo_delete_refused` (`video_message_delete_refused` for video messages)
  instead of a timeout after 3 s.

Notifications:

- Notify takes three switches, `display`, `tts` and `led`, in any combination
  with at least one on. With `display` and `tts` the message is spoken instead
  of the tone; popup and wake still run. With the switches, only notices with
  `led` light the message LED. `mode` keeps working as before; `mode: both` now accepts
  `sound_duration` and drops the tone instead of refusing the call.
- Refused display notifications show a translated message instead of a raw
  key.

Camera and card:

- While the picture sliders panel is open, the card hides the play, mute and
  volume controls under it; they return when the panel closes.
- A stream the browser refuses to play with sound starts muted, and the card
  says to tap it for sound.

Fixed:

- Display patch writes that run past their deadline get a SIGTERM and 15 s to
  put the display files back, restart the display and remount `/` read-only,
  instead of being killed at once. A write cut off by a power loss or crash is
  finished at the next agent start; one the agent cannot finish is reported
  in Repairs.
- Opening the station's Memo page could delete station memos when the agent's
  memo list was incomplete, for example with memos switched off in the agent
  or more memos than the list holds.
- After the Home Assistant media user patched the call-routing program, its
  setup could stop halfway with `/` left writable, and agent updates were
  refused with `update_root_already_writable` until a reboot. The setup now
  finishes, and the agent makes `/` read-only again with its next write.
- When the station's display answers a ring, Home Assistant keeps the camera
  on external media for the whole display call (up to 65 s, or until the call
  ends), and the card no longer offers a stream the station would refuse.
  After the station answers an on-demand start with busy, the agent does not
  call it again for up to 65 s, or until the call it is busy with ends.
- When Home Assistant answers a ring, the card no longer turns busy without a
  picture, and the camera no longer stays streaming after the hang-up. A
  failed stream start no longer leaves the card busy, and a ring call this
  browser answered keeps its hang-up button after a reload or lost connection.
- The doorbell card no longer grows for a moment when a stream starts over
  plain HTTP or shows a long message; notices and errors fit the footer.
- All display pages follow a changed `listen.uiPort`. Under 2.9.0 the HA and
  Alarm pages, the home buttons, alerts, memo sync and the touch tone still
  needed port 8090. After a port change, restart the agent and reapply the
  Display patch.
- The agent restart after an update waits for the old agent to exit, so the
  new one no longer fails to start and leaves the station without an agent.
- A removal that fails after stopping the agent starts it again, so Home
  Assistant can reach the station and retry. Removal takes only the agent's
  rules out of the firewall scripts and no longer copies back a backup that
  may be incomplete.
- An agent update cut off by a power loss no longer blocks every later update;
  the next update clears what it left.
- A new RTSP connection replaces the oldest one that never authenticated, so
  idle connections no longer lock Home Assistant out of the live stream. The
  RTSP listener stays up after a failed accept.
- The native MQTT bridge reconnects when the broker stays silent, skips a
  message too large for it instead of reconnecting forever, and no longer
  holds up the agent while it resolves or connects to the broker.
- A clock step, such as the NTP sync after boot, no longer trips the CPU
  watchdog, which ended calls and streams, or fires the agent's timers early.
- With **Keep the page open on screen standby** on, the Alarm and Home
  Assistant pages no longer stay frozen when the screen wakes.
- On a Home Assistant host without IPv6, event registration and diagnostics
  no longer fail when the station's address also resolves to IPv6.
- The single-area Alarmo fallback applies only to Alarmo panels, so another
  alarm panel no longer gets Alarmo's readiness and code rules.
- Cross-site browser requests to the agent API are refused, and SIP dialog ids
  are random.
- The card editor keeps the focus while typing, and the media readiness opens
  Repairs from the keyboard.
- Service calls without `entry_id` ignore ignored and disabled entries. Agent
  failures are reported as errors of the device, not of the call's input.

Upgrade:

- The agent-update Repair installs the 2.9.1 agent together with its display
  files.

## v2.9.0 - 2026-11-24

Discovery:

- Home Assistant follows the station to a new IPv4 address, for example after
  a DHCP change. The agent announces itself again over mDNS once no authenticated
  HA request has arrived for 15 minutes, and reopens the announcement when its
  address changes, retrying if that fails. HA moves the entry only after the
  station at the new address proves, through the new identity proof endpoint,
  that it knows the saved token. HA sends it only a fresh random value; no token
  is ever sent to an unproven address. When the station did not answer, HA checks
  again up to two more times, 10 minutes apart. Entries with a host name or IPv6
  address, or a token shorter than 32 characters, still need **Reconfigure**.
  Needs the agent update.
- The mDNS record carries a per-start instance, so Home Assistant recognizes an
  agent restart while the service is still cached.

Station:

- Notifications can use `mode: led` to light only the station's envelope LED.
  No popup, screen wake, tone or speech is requested. Clearing a Home Assistant
  notice does not clear the indicator for an unread station memo. Once Home
  Assistant releases the LED, it stays on only while a station memo is unread.
- The station's **Settings > Home Assistant** groups HA feedback, SSH, reboot
  and agent removal. These controls use the local agent, even if HA is offline,
  and accept requests only from the station's own GUI. The original touch-tone
  switch stays under **General**.
- The Alarm and Home Assistant buttons on the station home page no longer stay
  hidden when their first reads after a start fail. The page retries for about
  a minute and reads again when it is shown or the display bridge registers.
  Needs the Display patch from the agent update.
- New Display option **Home page buttons**. **Like the original** shows the
  Alarm and Home Assistant buttons only when they have something to open, as
  buttons among the station's own, which wrap like them. After the agent update
  most stations use this layout; entries that still store the old setting as
  off keep the fixed pair. The Display form shows which one an entry uses;
  choose **Fixed side by side** to keep the pair used since 2.3.0. Based on a
  fix by Dave in PR #126. Needs the agent update.

Camera and card:

- The doorbell card and `bticino_c300x.camera_picture` can adjust live brightness,
  contrast and colour saturation. Ring Calls use the stock GUI controls. On-demand
  sliders appear shortly after live video starts, once the station reads its
  values back: on firmware 1.7.19 (tested on a station), on 2.0.2 with either
  video decoder and on 3.0.6, which runs only on TVP5150 boards (both not yet
  tested on a device). A setting the station does not confirm is put back, and the
  card says whether it was not applied, the station is busy or the controls are
  unavailable. Changes last until the video ends. The sliders sit on a
  see-through panel, so the picture stays visible while adjusting. Requires
  the updated agent; archived media is unchanged.
- The doorbell card is as tall as its picture instead of stretching to the height
  of its dashboard place. A visitor snapshot keeps its own proportions, and the
  enlarged preview fits it so the buttons below stay on screen. Playback controls
  over saved media no longer sit on a dark bar.
- Camera quality offers a matching visitor snapshot size when changing stream
  size, including when returning to the factory setting.
- Direct RTSP viewers on slow WiFi can recover when a short write accepts only
  part of a video or audio packet. The agent finishes that packet before sending
  anything else on the connection, without lengthening the wait for other viewers.

Entities:

- CPU usage, device temperature and the audio codec selector are enabled by
  default when the station supports them. Enabling the codec selector does not
  change the station's codec. Load, memory and detailed agent diagnostics stay
  disabled by default. Entities already in Home Assistant keep their current
  enabled state.

Fixed:

- Removing the agent restores the station's original call-routing program before
  deleting its backup. Since 1.2.1, removal with the HA media user enabled left
  the patched program in place and deleted its only original copy. If the restore
  fails, removal stops and keeps the agent files, startup and backups. Needs the
  agent update.
- Deleting a memo or video message could be answered with `invalid_memo_entry`
  or `invalid_message_entry` although the delete succeeded. Needs the agent update.
- From this agent on, an agent update refuses to start while `/` is already
  writable (409 `update_root_already_writable`); the Repair says to restart the
  station normally first. A failed return to read-only is reported separately
  as `update_root_readonly_failed`.
- Capabilities and self-test agree on the detected firmware family. When the
  device firmware field is empty, the agent falls back to the station's web
  server version. Needs the agent update.
- When the agent has lost Home Assistant's display registration, for example
  after an agent restart, HA registers again right away instead of treating the
  display bridge as unsupported, so unread snapshot notices and dashboard
  refreshes reach the station again.
- The SSH switch shows SSH as off once its listener has stopped, even while an
  earlier SSH session is still open. Needs the agent update.
- `bticino_c300x.write_text_memo` shows a readable message instead of a bare
  key when the installed agent cannot write text memos.
- The station Settings tab, the ringer, the picture controls, the display
  preferences and the media-closed hook follow a changed `listen.uiPort`. Other
  display pages still call port 8090, so keep the installer's default. After a
  port change, restart the agent and reapply the Display patch; until then the
  patch is reported as partially patched.
- With the fixed side-by-side Alarm and Home Assistant buttons, the station's
  own buttons no longer slide off screen next to the Quick actions panel (#119)
  or on stations that show only Memo and Settings, and a hidden Alarm button
  keeps its place empty instead of letting Home Assistant move into it. Needs
  the agent update.

Settings:

- The Display option **Stay on the page after an action** is now **Keep the page
  open on screen standby**, which is what it always did: when on, the Home
  Assistant and Alarm pages stay open when the screen goes to standby. The
  Display menu entry describes it the same way. For entries that never saved
  this option, the settings form now shows it on, as the display applies it;
  before, it showed off, and saving the form unchanged turned it off.

Documentation:

- The documentation is reorganised into fewer, task-based pages, including a
  quick start, a user guide and a page for the station display.

## v2.8.3 - 2026-11-23

Fixed:

- Saving **960x576** accepts existing backup directories owned by the
  manufacturer user. The original file and directory ownership are preserved;
  verified backups remain available for restoration and agent removal.
  Needs the agent update.
- Camera controls stay inactive when their camera is unavailable. Pending
  microphone and answer requests are cancelled when the camera disappears or
  the Ring Call ends, without interrupting a newer session.
- UDP talkback accepts media only from a live, playing RTSP peer. Unsolicited
  packets and packets from closed or parked sessions are discarded. Ring-capture
  announcements wait for that media connection before starting playback.
  Needs the agent update.
- Applying the routing patch verifies the complete supported firmware image
  before changing it or its recovery copy. Needs the agent update.
- Media-user setup preserves unrecognized active routing files and reports
  unsupported routing instead of claiming readiness. Supported internal and
  smartphone forwarding modes remain distinct. Needs the agent update.

Settings:

- Camera quality has shorter descriptions, retaining the device-restart warning
  and explaining that available sizes depend on the installed device agent.

## v2.8.2 - 2026-11-22

Camera:

- Optional **960x576** High video on the verified C300X 1.7.19 and 2.0.2 media builds.
  The existing hardware scales the full-height picture before encoding, matching
  the display's 5:3 proportions without an extra encoding pass. Selecting it in
  **Camera quality** backs up and patches the device program, adjusts the crop
  and requires a device restart. Legacy sizes remain available; other firmware
  builds and the low stream are unchanged. Needs the agent update.
  Live-tested on 1.7.19; 2.0.2 is not yet tested on a device.
- Visitor snapshots default to the display's native **800x480** pixels.
  Existing explicit sizes are kept. Set 800x480 to match the new High video's
  proportions; snapshots do not acquire extra detail from its larger raster.
- The card uses the matching 5:3 picture frame before live metadata arrives,
  while preserving measured dimensions for legacy streams and archived media.

Fixed:

- Agent shutdown wakes the idle network loop reliably, including signals
  received by a worker thread. This avoids delayed restarts during updates.
  Needs the agent update.

- Short pauses in receiving on-demand video, for example over WiFi, no longer
  immediately close the connection when the next packet has not started.
  The agent skips that packet and lets the viewer recover. Media writes stay
  bounded for other viewers. An unfinished partial packet or five seconds
  without sending a complete media packet still closes the connection.
  Needs the agent update.
- Turning the firewall patch off gives back the device's firewall script
  exactly as it was. Before, it lost its trailing blank line. Needs the agent
  update.
- Restoring call routing verifies the complete original backup and its match
  to the installed firmware, including interrupted patches. Invalid or foreign
  backups are rejected; the restored file is staged and verified before use.
  Needs the agent update.

Settings:

- **Camera quality** appears before **Visitor snapshot** in the options menu.

## v2.8.1 - 2026-11-22

Fixed:

- The Display restore no longer reports `display_library_restore_failed`
  after it has put the display library back. Agent commands on the C300X lost
  their output when it went to a pipe, so the Display patch script read
  nothing from the agent. Needs the agent update.

Settings:

- The activations step says that further door locks and lights, for example
  for a second door, are added there, one activation each.
- The visitor snapshot size explains its limit: the picture is read from the
  800×480 display, so it is at most 480 high; for a 704×576 camera picture
  about 587×480 keeps its shape. The error for an invalid size says the same.

Speaker:

- The speaker shows **Ready** or **Playing** with a matching icon, and its
  last result in words, for example **Interrupted by a call or camera view**.

## v2.8.0 - 2026-11-22

Camera:

- New **Camera resolution** setting (configuration entity): high or low
  resolution for the camera stream, applied from the next stream. High stays
  the default. Firmware 3.0.6 sends only the low resolution, so with the
  agent update the setting is not offered there.
- **Better camera picture:** new **Camera quality** area in the settings. The
  stream can be sharper, smoother and show more: picture size (the whole
  camera picture at 704x576 instead of the factory 688x480 cut-out, still
  filling the device display), bit rate up
  to 3000 kbit/s and up to 24 frames per second instead of the factory
  800 kbit/s and 15 for the high-resolution camera stream. On firmware 3.0.6
  size, bit rate and frame rate of the low-resolution stream, the only one it
  sends, which the app gets as well.
  Like the audio codec, saving a change restarts the device once, which then
  uses the new values.
  Needs the agent update.

Speaker:

- **The C300X speaks.** New media player **Speaker** for the device's own
  loudspeaker. Use it with `tts.speak` and any text-to-speech engine, for
  example Piper for speech that stays local, or play sounds from the media
  browser. It has a volume and a stop. A door call ends a sound at once, and
  no sound starts while a call is under way or for a minute after a ring.
  Tested on firmware 1.7.19. Needs the agent update.
- **Spoken notifications.** The Notify action has a new `mode`: `display`
  (as before), `speech` (the message is only spoken) or `both` (shown on the
  display and spoken instead of the tone). The engine and language are
  chosen under **Configure > Speech**, for example the local Piper; a
  notification can also name its own `tts_engine` and `language`. Like the
  Notify action itself, this needs **Home Assistant pages on the display**.

Audio:

- The **Audio codec** select can switch to Speex also on firmware 3.0.6, which
  comes with PCMU; it failed there before. Not yet tested on a 3.0.6 device.
  Removing the agent puts back the codec the device came with. The option is now called **Speex**, without
  "stock". Needs the agent update.

Display:

- The favourites bar is the default page navigation for new setups. Entries
  saved with 2.7.0 keep the arrows they stored; older entries that were not
  saved since switch to the bar. Change it under **Page navigation** in the
  display settings.
- Taps on the display pages are reliable. The display library counted a
  finger that moved four pixels as a swipe, so buttons inside a page often
  needed several taps. The Display patch now raises that threshold to 16
  pixels on firmware 1.7.x and 2.0.2 (with a backup; the Display restore
  brings the original back), and a page that fits on the screen no longer
  scrolls. Needs the agent update; its Repair applies it to a display that
  is already patched.
- The energy tabs, the Leave home buttons, tiles that open details, the
  detail tabs and the on/off switch show that they are pressed.

Doorstation card:

- Saved images and videos look alike while browsing. The time of a video
  is written where an image carries its own, in the lower right corner and
  in the same form; the label in the corner and the time have no plate
  any more. The video controls are one row in a bar above the time, and the
  arrows stay at one height.
- The picture takes the shape of the camera stream, so the 704x576 size
  of **Camera quality** is shown whole and without bars. The browser
  remembers the shape per camera, so the card does not jump when the next
  stream starts.

Settings:

- The settings menu has one **Display** entry. It opens a menu with the
  Display patch, the pages, the tiles and Alarmo.
- **Display pages** is a list of the pages. A page opens a short form with
  its own fields instead of one form with all pages. A new position moves
  the pages in between by one, and an entity that another page shows moves
  to the opened page with its tile settings.
- The setup texts say access key and maintenance key throughout, as the
  fields do.
- **No SSH login to type in.** Installing the agent, at setup and in the
  agent Repair, logs in with the C300X factory root login. User and password
  are asked for only when the device refuses it.

Fixed:

- Submitting the Display settings with **Home Assistant pages on the
  display** turned on installs the pages on the C300X once the integration
  has reloaded, and with it turned off restores the original display; the
  reconfigure and a new setup do the same. Other settings saved leave the
  display alone. Before, the option only unlocked the settings, and the
  pages came only from the **Display patch** switch, which was disabled by
  default. When the C300X cannot be reached then, the next start tries
  again. The switch now saves
  the option too, so a later save keeps what it did. If the pages are
  missing after the update, open **Configure > Display > Display and
  Display patch** and submit it once.
- The **Display patch** switch is enabled by default in new setups. Where it
  was set up disabled before, enable it once on the device page. A device
  without the Display patch (firmware 3.0.6) gets no switch.
- The card no longer shows the last image twice. Its saved copy came again
  as the first step into the saved pictures and videos; browsing now starts
  behind the image the card already shows.
- The camera card no longer stays on a call the device has lost. After an
  agent restart during a live view or a call, the card kept offering
  **Hang up** without effect until Home Assistant was restarted.

## v2.7.0 - 2026-11-20

2.6.0 was withdrawn; this section lists everything since 2.5.1.

Display:

- Optional favourites bar. **Page navigation** in the display settings chooses
  between the previous/next arrows (default) and a bar along the bottom edge
  with one button per page, the current page marked. Up to four pages each get
  a button; with more pages the fourth is **More** and lists the rest. The
  tiles keep their height.
- Optional **Situations** page: lists, from the contacts, garage doors, lights
  and task lists you select, those that are open, on or have pending items.
  Read-only; unknown and unavailable entities stay visible. Off by default,
  with its own position among the pages (1 to 12).
- Camera and image entities can be placed on the display pages as picture
  tiles, full or half width, with the entity's name on the picture. The tile
  takes the height of its picture, or cuts the picture to a set height. Home
  Assistant brings the picture to the tile's size before the display loads it. A
  still, not a stream: reloaded when the image entity changes, for a camera
  about every five minutes. Needs a plain `http://` address of Home Assistant
  for the device.
- Energy's Today chart shows grid export below zero, with separate positive
  stacks, a signed axis and negative values in the hourly readout.
- Consumers values are rounded to whole watts; ranking and bar lengths keep
  the measurement precision.
- Control feedback expires reliably. After the first expiry a later "sending"
  or "not confirmed" text could stay on a tile until the next dashboard
  change.

Configuration:

- The display-pages form reads like the display: the shown pages come first,
  in display order and numbered from 1. A page the display does not show
  (switched off, or without entities) has no number and follows them, and free
  sections come last as **Page +**. A page added without a position goes to
  the end. Saved settings and the display order are unchanged.
- The **Name** of a tile is a plain text field: type a name of your own, or
  leave it empty for the name from Home Assistant.
- Agent and supplied maintenance credentials are validated before normal
  setup, reconfiguration or connection options are saved. Rejected keys are
  told apart from an unreachable agent, with translated form errors and
  entry-bound reauthentication. A rejected maintenance key locks only
  maintenance actions; the entry stays online. Existing entries can still
  start offline; one-time SSH installation remains available. Event
  registration logs each outage and recovery once.

Doorstation card:

- Unified media window for live video, saved HA snapshots and saved HA capture
  videos. Media history is on by default (`show_media_history: true`) and can
  be hidden independently. Arrows on the picture browse media chronologically;
  saved videos offer play/pause, timeline and volume/mute, with a lower-right
  recording timestamp. A click on the picture opens the card as a large window
  with the same controls, including two-way audio, door and light; full screen
  is available there. Live video and incoming rings take priority; browsing
  never starts, answers or stops a device call. Existing Home Call, door/light,
  name and status options remain available.
- Media history uses existing HA storage and device-specific indexing for new
  completed default-path ring and on-demand captures, without importing
  arbitrary historic MP4s or device answering-machine recordings. Automatic
  images still require **Save images**; clips require a separate capture
  automation. Hiding history or expiring its links does not delete MP4 files.
  See [Visitor Images](docs/classe-300x/2-use.md#visitor-images) and
  [Recording a Ring](docs/classe-300x/2-use.md#recording-a-ring).
- A running stream or call stays in the card when a dashboard with columns
  rebuilds its layout, for example after the browser window is resized or
  enters full screen.

Agent:

- Experimental support for C300X firmware `3.0.6`: Ring Call, camera, door and
  activations, with the same agent as on `1.7.x` and `2.0.2`. Not on `3.0.6`:
  the Home Assistant pages on the display, which there is a Qt 5 program
  without files to patch, and the high-resolution camera stream, which
  `3.0.6` does not send on. Thanks to Dave
  ([@davemajor](https://github.com/davemajor)), who contributed the routing
  table and the first support in
  [#118](https://github.com/memphi2/ha-bticino-c300x/pull/118) and tested it
  on a `3.0.6` unit.
- The media-user Repair says when the C300X was never added in the BTicino
  app. Flexisip on the device gets its SIP user, domain and
  certificates only from that registration, on every firmware; before, the
  Repair only asked to check the maintenance access. Dave found this on a
  freshly recovered `3.0.6` unit.
- Initial state and availability updates are separated from confirmed setting
  and collection changes. HA entities stay synchronized without false
  touch-tone, forwarding, ringer, memo or message change events on startup or
  unchanged recovery. Startup does not set these device settings; real changes
  and repeated physical actions remain observable.
- Setting up or removing the Home Assistant media user no longer stops the
  display label script after ten seconds. A slow write used to be killed
  without its cleanup, which could leave the device's root filesystem writable.
- Requires the 2.7.0 agent bundle; run the agent-update Repair once. It
  installs the agent and the three new display files.

## v2.5.1 - 2026-11-19

- A second test device is wanted: contribute
  hardware, see the README.
  Every contribution is voluntary and very welcome; support and new features
  stay open to everyone either way.
- Support C300X firmware `2.0.2` in addition to `1.7.x`. The routing patch
  knows the `2.0.2` build of its target; agent binary and display files are
  the same for both versions. Ring Call on `2.0.2` is not yet confirmed on a
  device.
- Install on a rooted stock device without extra Python modules. The installer
  no longer runs Python on the C300X, whose stock Python lacks `json` and
  `hashlib`; before, the installation stopped with `device_install_failed`.
- Thanks to Dave ([@davemajor](https://github.com/davemajor)), who
  rooted a C300X on firmware `2.0.2`, contributed the routing table for it in
  [#113](https://github.com/memphi2/ha-bticino-c300x/pull/113) and found the
  installer problem.

## v2.5.0 - 2026-11-16

- Direct page buttons below the weather on the status page, including when no
  weather entity is selected. Navigation reuses the loaded dashboard.
- Independently enabled Agenda and Leave home pages. Agenda shows five events
  in seven days from explicitly selected calendars, with bounded background HA
  caching. Leave home checks selected contacts and lights; selected allowlisted
  actions require a second Confirm tap and never run when opening the page.
- Configure all page positions from 1 to 11, including regular pages and Energy,
  Agenda and Leave home (defaults 2, 10 and 11). Disabled pages keep their
  selections and position; equal positions use that optional-page order before
  regular pages. The configuration sections show each page's position and
  follow the display order, including Energy, Agenda and Leave home.
- Capability-based native controls with clearer state and offline feedback;
  exact Energy chart interval/value selection and compact HA history.
- Replace the removed Distribution view with explicitly enabled **Consumers**:
  ten configured electrical devices by current W, descending in two columns of
  five, with independently scaled bars and stable colors. Measured zero remains
  visible; unavailable readings are omitted. No recorder reads for this view.
  The retired selection is removed without enabling Consumers or any other
  view; other selected views remain unchanged.
- Standard per-entry Notify service with severity and bounded wake/stock-beep
  durations (maximum 300 seconds). Defaults: 30 seconds wake and sound for
  all three severities. Effects only on safe Home/HA screens, never
  queued for a later wake, and never a fire-alarm substitute. One POST, with
  transport acceptance distinct from physical-effect confirmation. Protected
  screens and calls explicitly suppress effects without an action error;
  unavailable GUI connections still report delivery failures. Actions have
  readable names rather than config-entry IDs.
- Preserve the previous display files when a GUI restart fails, and report
  update cleanup or read-only remount failures instead of claiming success.
- Keep display requests and cleanup compatible with the device's Qt 4 runtime;
  failed notification acknowledgements remain visible and can be retried.
- Restrict Notify calls to administrators and trusted automations. Ignore stale
  webhook and card completions after their runtime or call has been replaced.
- Reject agent HTTP redirects instead of forwarding credentials, bind connection
  changes to the confirmed device identity, and verify the saved device before
  adopting a discovered identity.
- Preserve newer connection settings when saving an older options dialog,
  and reload recovered entries once after an atomic configuration update.
  Native-camera microphone support stays disabled when video is disabled or
  the Home Assistant version does not support it, including concurrent edits.
- Discard late display commands and diagnostic responses after unload, and retry
  failed display-bridge registration on renewal without polling healthy bridges.
  Late discovery responses cannot restart a closed event subscription.
- Preserve dashboard configuration when a Lovelace repair cannot read it.
  Bound calendar work and display payloads, and stop calendar resources when
  their page is disabled or reconfigured.
- Document the HA quality scale as a per-rule self-assessment, not an awarded
  tier, with explicit remaining gaps and removal and connection guidance.
- Requires the matching 2.5.0 agent and display bundle. Update the packaged
  agent and apply the Display patch when prompted after restarting HA.

## v2.4.1 - 2026-11-15

### Added

- Optional Distribution energy subpage with a Sankey diagram of current W/kW
  readings, separate from daily energy totals and power history. It shares
  existing live updates and does not query recorder history.

### Fixed

- Keep power visible when some energy sources have no configured power sensor:
  these sources contribute 0 W while configured sensors are summed normally.
  Unavailable configured sensors and missing recorded samples remain unknown.

### Changed

- Use consistent source colors across energy views and distinct grid-meter
  segments in Today, with matching colors in the totals table.
- Show current power beneath the flow arrows on the Now energy view.

## v2.4.0 - 2026-11-15

### Added

- Add an optional **Energy** page to the display's Home Assistant pages. It
  uses the sources of HA's Energy dashboard and needs no extra entities. Up to
  four views can be switched independently: **Now** (flow between solar, grid, battery and
  home with current power), **Today** (hourly bars and totals per meter with
  costs), **Power** (today's power curves as 15-minute averages) and **Balance** (solar used at home, self-sufficiency, net grid use
  and cost). Enable it and set its position under **Display pages**. The page
  is in German, English, French and Italian.
- Give Energy charts labelled axes, higher-contrast colours and separate
  bounded value/cost columns. All subpages can be switched off without losing
  settings. Power history uses cached HA statistics, not extra device polling
  or storage.
- Make the visitor image size configurable up to the display's 800x480
  (default 688x480, the video size) and optionally write the capture date and
  time into the image (default on). The settings have their own **Visitor
  Snapshot** step in setup, reconfiguration and options.

### Changed

- Place the Energy section second in **Display pages**, immediately after the
  status page. Give the status page its own visibility switch, independent of
  weather and entities; switching it off preserves its settings.
- **Breaking:** the **Forwarding** select now uses the states `enabled`,
  `homeassistant` and `blocked` with translated labels, like other select
  entities. Automations and scripts of your own that compare the old English
  texts, or set them with `select.select_option`, must use these three values.
  The bundled ring blueprints are updated; a copy of them that you changed or
  imported yourself must be imported again.
- Return to the settings menu after an area is saved, so several areas can be
  changed without opening **Configure** again; **Done** closes the menu.
- Deliver the visitor image from the device in the requested size and encode
  it once in HA. The default capture delay is **3 seconds** instead of 5; an
  entry with a saved delay keeps it. Change it under **Visitor Snapshot**.
- Show select options on display tiles in HA's language, and write decimal
  numbers on every display page with the decimal sign of that language.
- Keep the card footer's text beside the buttons at every width instead of
  moving it below them. Text that does not fit is cut with an ellipsis and
  stays readable in the tooltip; an error or notice uses at most two lines.
- Keep the card's image area the same size for snapshots and live video, and
  remove its duplicate timestamp overlay. The optional timestamp in the saved
  image remains unchanged.
- Align the **Tone buttons** and **HA feedback** rows in the device's
  **Settings → General** with the buttons above them.
- Record the audio track of a Ring Capture's MP4 with the device's own sample
  rate and channel count, and leave its level untouched at 0 dB gain;
  `latest.raw.wav` stays 16 kHz mono. The unused
  `latest.processed.wav` and its `processed_wav_path` entry are gone; use
  `raw_wav_path` in automations of your own.
- Pass PCMU talkback to a PCMU device unchanged instead of decoding and
  encoding every sample on the device.

### Fixed

- Refresh ringer mute and volume after reconnecting, register stored-message
  deletion services after loading display-patch status, and clear stale
  missing-Alarmo Repairs when the selection is removed.
- Release the microphone when answering a preview fails, and close ringback
  audio resources when a card is removed or reconfigured.
- Replace and restore firewall files atomically, rejecting backups that cannot
  be verified. Failed restores preserve the agent and backups instead of
  continuing removal; failed read-only remounts are reported.
- Check the firmware ABI before developer uploads and install the complete
  startup bundle before advertising its new manifest.
- Stage SSH-installed init scripts on the destination filesystem and publish
  the bundle manifest only after activation succeeds. Interrupted repairs no
  longer damage an existing init script or falsely report an up-to-date bundle.
- Release partially initialized browser audio resources when audio gain setup
  fails, keeping direct audio playback available.
- Share concurrent Energy statistics reads and pause retries after database
  errors. Keep the same day's last available figures during a failed refresh.
- Fill recent statistics gaps separately for each energy meter. Omit grid and
  home power when a grid connection or battery lacks power coverage instead of presenting
  a partial sum as the whole home's consumption.
- Validate the QML patcher's result after SSH installation; a failed GUI reload
  no longer counts as a successful installation.
- Keep RTSP media on its original connection when socket numbers are reused,
  and serialize complete media frames and responses to prevent interleaving.
- Avoid closing replacement connections during ring receiver shutdown or
  stale display-event poll handling. Return bounded, valid JSON errors for
  oversized malformed ringer replies without increasing response buffers.
- Bound display callback socket operations with one deadline so a trickling
  HTTP response cannot keep subsequent display commands blocked indefinitely.
- Scope Android and iOS notification actions to each call's automation run, so
  stale Answer and Hang up actions cannot operate a later call.
- Stop hidden-only status-page entities and weather from triggering display
  requests. Shared visible sources and Alarmo updates remain active.
- Receive the device's video and audio packets for on-demand video on the
  loopback interface only; hosts on the local network could send packets into
  a running stream.
- Accept UDP event frames in the agent only from the device itself; any host
  on the network could inject device events before. See `SECURITY.md`.
- Begin a ring's talkback and preview without waiting for a video session
  that is still starting, which could take up to about 40 seconds.
- Wait in every agent update step while the agent runs another maintenance
  job, and give script-backed requests 15 seconds. The repair no longer shows
  "check maintenance access" for an update that only needed a second try.
- Reject activation items over the API that the agent would refuse at its
  next start, so a saved list can no longer keep the agent from coming up.
- Keep the device user repair open while any of its checks still fails or the
  status cannot be read.
- Run every follow-up step when an SSH installation is retried after the
  installer itself failed.
- Stop the Android ring alert promptly when the door opens or the call is
  answered, also on a dozing phone; both ring blueprints also end on HA's own
  unlock event.
- Read the smartphone forwarding mode again after the agent restarts, and
  report a mode the agent first learns from the device. A change made on the
  display while the agent was down no longer stays unnoticed in HA, and media
  readiness follows every reading.
- Show the forwarding select as unknown instead of unavailable when the
  device's answer names no mode.
- Keep **Hang up** on the card for an answered call whose stream did not start.
- Send the microphone when a ring is answered on a card that showed the ring
  preview. The card could end up with a picture-only stream and a disabled
  **Busy** button; an answer from a phone notification could open the
  microphone twice.
- Play the Home Call ringback only on the card that started the call.
- Keep the restarted display GUI running when a Display patch job passes its
  time limit, and keep it from holding the agent's video port open, which
  could leave video dead after the next agent restart.
- Close the stream on the card at once when Home Assistant ends a session
  itself, instead of showing a frozen picture until the connection times out.
- Ignore the device GUI's transient media-close notification during on-demand
  startup, so it cannot end the card's stream before the first video frame.
- Refuse MQTT settings without any topic; saved, they stopped the agent at its
  next start.
- Keep a memo delete button usable after a failed read.

### Upgrade Notes

- Update the integration and run the agent update Repair; the packaged agent
  is **2.4.0**. The update installs the new display file for the Energy page
  and reapplies an active Display patch, which restarts the GUI once.

## v2.3.0 - 2026-11-15

The direct stable update from 2.1.3 includes the changes listed under the
withdrawn 2.2.0 below. No intermediate upgrade is required.

### Added

- Add a **Touch tone** configuration switch on the HA device page, synchronized
  with the original C300X setting while the Display patch is active. Wait for
  GUI confirmation and use push updates without periodic device reads. Expose
  touch-tone status changes through the Device event entity too.
- Add **HA feedback** directly below the original touch-tone switch in
  the C300X's **Settings → General**. Save the choice locally without polling;
  retain error messages and actual alarm states, and fit both controls on the
  original screen. Back up and restore the original settings page through the
  existing transactional Display patch; leave core-only installations unchanged.
  Turning it off also hides routine messages such as "Page loaded" in the HA
  page's upper-right header, without hiding errors or pending actions.
- Automatic visitor images on doorbell rings and video sessions without an open
  dashboard. A device-wide **Save images** switch controls capture and preview;
  the default delay is 5 seconds and retention is 14 days. Images appear in HA
  Media and as the last-image preview in the card and camera entity. The agent
  reads the existing video framebuffer without extra device filesystem writes;
  JPEG conversion and storage take place in HA.
  The card preview shows its capture date and time in the upper-right corner.

### Changed

- Show the Alarm and Home Assistant display buttons automatically when their
  configured content is available, in reserved positions that do not move other
  buttons. Keep their last confirmed visibility during connection failures.
  Refresh availability after configuration changes without restarting the GUI.
- Offer optional native-camera two-way audio only on Home Assistant 2026.11 or
  newer, disabled by default. Talkback in the bundled card is unchanged.

### Fixed

- Allow a bounded wait for H.264 parameter sets when recording a ring already
  in progress, preventing MP4 startup failures with missing video dimensions.
- Keep visitor images when the device display performs a normal framebuffer
  page flip during capture, instead of discarding the completed snapshot.
- Convert extracted capture frames explicitly to full color range before JPEG
  encoding instead of relying on automatic ffmpeg format negotiation.
- Preserve technical event types such as `ring` on the event entities so
  type-filtered automations match; use HA's event-attribute translations for
  readable labels in the interface, including English.
- Wait briefly when a startup status check temporarily occupies maintenance
  access before an agent update. Preserve patch-state checks before preparing
  the update; upload and apply operations are not blindly retried.
- Prevent a display startup crash and repeated device restarts introduced in
  2.2.0. The memo notification retry timer is now owned by the QML page instead
  of being dynamically created from a shared JavaScript library, which crashes
  the device's Qt 4 runtime.
- Drain pending image work before unloading or replacing the entry, and serve
  simultaneous latest-image requests without unnecessary disk contention.
- Keep camera and device selection aligned in the card editor when multiple
  C300X devices are configured.
- Preserve legacy device-button registrations when the device is offline and
  its display-patch status cannot be determined.
- Abort SSH reinstallation if existing device settings cannot be read reliably
  instead of replacing them with defaults.
- Check for newly connected viewers before answering an automatic ring capture
  and before hanging up during capture cleanup.
- Cancel obsolete codec refreshes when an entity unloads, and prevent failed
  preview transitions from retrying indefinitely or clearing a newer stream.
- Reject delayed media start, answer and stop commands after their integration
  instance has unloaded or been replaced; guard audio-gain preparation too.
- Match notification events to the selected device even when it has no camera
  entity, including HA's single-entry and composite device representations.
- Reserve RTSP worker capacity before allocating resources; use private codec
  temporary files and bounded local media command deadlines.
- Restore invalid agent boot links transactionally and report init failures.
- Roll back failed GUI file updates and preserve recovery backups when removal
  cannot verify restoration, including user-label-only patches.
- Use private temporary workspaces for agent removal, and stop before changing
  device files if preparing that workspace fails.

### Release Validation

- Bind the packaged native executable to a reviewed local-build hash and source
  digest. Validate transferred agent bytes before rebuilding release assets.
- Include the snapshot image dependency in the runtime SBOM.
- Check recording startup, JPEG color ranges and event types using the official
  HA containers for the minimum and latest stable versions, not only host tools.

## v2.2.0 - 2026-11-14 (withdrawn)

Withdrawn because the display update can crash the device GUI and cause
repeated device restarts. Skip this version and update directly to 2.3.0.

### Added

- The display shows a page's name as its heading in place of Home Assistant;
  the status page keeps Home Assistant. The separate title line above the
  tiles is gone and leaves its room to the tiles.

### Changed

- **Configure** opens a menu of settings areas in the order of the setup:
  connection, video and audio, activations, Alarm (Alarmo), display and
  Display patch, display pages, display tiles. Each area saves on its own; the others keep
  their settings. Pages and tiles are offered while the Display patch is on.
- Settings fields use plain names in place of technical ones: access key and
  maintenance key, address of Home Assistant for the C300X, video and audio
  access.
- The display tiles form has one collapsible section per tile, in display
  order and titled "Page › Entity" with the entity's Home Assistant name. Each
  has width, height, name and secondary line; the name is one field that takes
  the Home Assistant name, the entity id or a typed text, in place of a name
  choice plus a separate custom-name field.
- Every settings field has a plain label and a help text; the choices of the
  tiles, the activations and the ICE filter are translated. German texts use
  real umlauts, French and Italian texts their accents.
- The weather is set with the display pages, as the first field of the first
  section, above its entities. Alarmo and the quick action of the Alarm page
  have a step of their own, **Alarm (Alarmo)**, right after the activations in
  the setup, the reconfigure and the settings menu. Alarmo is kept with the
  Display patch off, since the alarm commands do not need it. The display and
  Display patch form keeps the patch, the home page buttons, the behaviour
  after an action and the allowed actions. Saved values carry over.
- The status page, the first page, is left out when it has no weather and no
  tile, and its HA, alarm and time badges with it. Its section explains this.
- Humidifiers and water heaters can be picked as tiles with a detail page for
  the target humidity or temperature and the mode.
- Valves can be picked as tiles with a detail page: open, stop and close in one
  row and a position slider where the valve has one.
- Vacuums can be picked as tiles with a detail page: start, pause, stop, return
  to base and locate in one row, and the suction choice.
- Locks can be picked as tiles. Their detail page has lock, unlock and, where
  the lock supports it, open in one row; unlocking and opening ask for a
  second tap.
- Automations and sirens can be picked as switch tiles, persons and device
  trackers as read-only tiles that read home, away or the zone.
- Tiles carry a small symbol for their type or device class, drawn from the
  fonts on the device only. Sensors with the device class timestamp or date
  show a short local time, a text that had to be cut ends in three dots, a
  media player's line names the artist, and players and lights offer shuffle,
  repeat and effects where they report them.
- A media player's submenu shows previous, play/pause and next side by side
  in one row of equal buttons with centred symbols, in place of three
  full-width bars with a small glyph at the top left. A mute switch has its
  label level with its box.
- The display status text sits in the header bar, right of the title, in
  place of a row below the tiles. The tile area gains that row, so four half
  rows fit below the page switcher.
- The pages dialog explains itself: each section is titled with its page's
  name and says what it holds, every field has a short help text, and the
  step lists what name, position and entities do.
- A page's position runs from 1 to 8, the first page being 1, in place of 0
  to 10000 in steps of 10.
- New pages with entities need a name. Existing untitled pages can be saved
  unchanged; adding another entity requires a name. Page names are unique
  regardless of capitalization.
- Besides the used pages, the first free section is open, so adding a page is
  visible; the other free sections stay collapsed.

### Fixed

- Keep Alarmo controls usable after successfully requesting an already active
  mode; an unchanged confirmed state no longer leaves commands pending.

- Recover unavailable entities and memo/message caches after agent reconnects
  without idle polling. Coalesce reconnect reads and cancel them on entity
  removal; ignore registry changes belonging to other integrations.
- Preserve early ICE candidates, restart a detached ring preview when the card
  returns, and retain cards configured by entry ID without assigning another
  device's camera. Handle audio-context cancellation without unhandled errors.
- Serialize call talkback startup with media teardown, use the advertised RTSP
  timeout for playing Ring and Home Call clients, and enforce authentication
  deadlines even when requests arrive slowly. Validate interleaved channels.
- Keep previous capture files when a new recording fails before writing, clean
  up cancelled workspaces, and preserve completed captures during call-end
  cleanup. Reject an audio capture before answering an already-viewed ring.
- Cover Wyoming audio transmission, response reading and connection cleanup
  with bounded waits; abort the transport on cancellation.
- Retain pending SSH-install follow-up within a repair retry and verify media
  and device-user repairs against the resulting device status. Report installation
  error types without logging credentials or private error text.
- Keep cleared page and Alarmo fields empty after validation errors. Validate
  action lists on their own form, preserve older quick-action selections, and
  expire stateless display feedback and obsolete lock confirmations.
- Keep saved access and maintenance keys out of reconfigure/options forms;
  empty key fields retain the existing credentials. Validate addresses, ports
  and callback hosts before saving, including IPv6 and alternative IP spellings.
- Redact diagnostic addresses and bound client debug formatting, including
  nested session identifiers. Handle malformed agent numbers and encodings.
- Deliver full memo lists using nonblocking HTTP output with a shared 512 KiB
  queue budget. Avoid a flash sync for every staged update chunk; installed
  files still sync before replacement.
- Resynchronize display events immediately after an agent restart, reject auth
  configurations that would prevent restart, and refuse truncated routing backups.
  Backup size checks use the legacy-compatible device filesystem interface.
- Preserve device-owned configuration during SSH reinstalls and sync saved
  configuration, installed update files and private SIP account files before publishing
  them. Restore routing only from a verified stock backup.
- Reserve local-display HTTP capacity, bound unauthenticated RTSP connections,
  and clear inbound SRTP keys after on-demand media stops.
- Bound Wyoming data size and keep late talkback keepalive errors from failing
  completed clips.
- Validate non-finite numbers, addresses and message IDs; keep token fingerprints
  admin-only. Log repair failures, avoid reloads for internal bookkeeping, and
  retain the Alarmo command tap guard until the alarm state changes.
- Reject malformed webhook credentials without an unhandled error, and release
  webhook registrations when integration setup fails or is cancelled.
- Do not send saved agent credentials to newly discovered addresses or replace
  an existing entry's address from an unsolicited discovery announcement. Use
  **Reconfigure** to confirm an address change.
- Clearing optional display-dashboard fields now removes their saved values.
  Media-player play/pause controls require the capability needed for the
  player's current state.
- Enforce explicitly configured RTSP credentials before admitting media clients,
  and collect completed home-call threads before starting another call.
  Empty RTSP credentials retain the existing local-network setup; see the
  [RTSP access limitations](SECURITY.md#rtsp-access) before configuring credentials.
- Discard queued display commands after timeout or page exit, refresh alarm
  state after events that arrive during a read, and expire command feedback
  with a one-shot timer. Already sent actions cannot be recalled.
- Reconnect memo and message updates after transport failures with bounded
  backoff and refresh unread counts after recovery. No additional idle polling.
- Cancel ring captures when their integration runtime is unloaded and avoid
  hanging up a replacement runtime or an observed replacement call. Stop
  announcement workers cooperatively before releasing capture ownership.
- Keep a shared on-demand stream alive when another WebRTC offer fails.
- Preserve complete HTTP requests delayed by another handler and finish partial
  responses through bounded nonblocking output buffers.
- Decode JSON escapes consistently in HTTP inputs, saved configuration and
  update manifests. Create temporary configuration files with private
  permissions before writing credentials.
- Bound mDNS query processing and ignore responses and unrelated queries.
- Reject duplicate device endpoints before starting installation, preserve
  customized obsolete blueprints, and resume unfinished display-update steps
  when retrying an agent update.
- Refresh message details before deleting the latest item. Extract capture
  images using the video's actual duration and clear unavailable image aliases.
- Keep RTSP probe errors scoped to their request and suppress automatic
  preview retries after failure until a new ring.
- Cancel in-flight media setup on stop, bound socket-write delays, reclaim
  completed SIP workers and partially initialized SRTP sessions, and match
  SDES keys to their own crypto attribute. Run device-media renewal outside
  the audio worker.
- Preserve pending configuration during MQTT changes and normalization,
  retain coalesced MQTT commands until consumed, and round-trip activations
  without an optional address.
- Honor custom agent installation paths in maintenance scripts and normalize
  absent notification action IDs for the device's Qt runtime.
- Validate release ZIP contents against the checkout, stop local HA installation
  on copy errors, correlate RTSP capture responses by connection and CSeq, and
  prevent routing-patch output from overwriting its input.
- A light or fan that is off shows 0 % on its display tile in place of `?`.
- Keep the Alarmo quick entity's name and secondary line when saving pages.

### Upgrade Notes

- Update the native agent to **2.2.0** through the offered Repair after updating
  the integration. The package includes a rebuilt agent and new display files.
  Reapplying an active Display patch restarts the device GUI once.
- RTSP supports TCP interleaving only. UDP requests are explicitly rejected;
  Home Assistant already uses TCP.
- Requires Home Assistant **2026.10.0** or newer; CI tests that minimum and the
  latest stable HA release on every run. Update older HA installations before upgrading the integration.
  Existing entries and cards can be kept.

## v2.1.3 - 2026-11-13

### Added

- A pages dialog for the native display. Set up to 8 pages, the status page
  included, each with a name, a position and its entities. Pages are shown by
  position, so the status page can be moved as well; the entities of a page
  appear in the order they are picked and can be dragged into a new order. An
  entity can be on one page only, and the name `C300X` is kept for the status
  page. Existing entries open the dialog with their current pages.

### Changed

- The entity-display dialog no longer has **Page** and **Position**; it sets
  tile size, name and secondary line. The page and position fields of each
  entity moved to the pages dialog.
- The weather card always heads the status page. **Weather - Page** and
  **Weather - Position** are gone, and a placement saved with 2.1.2 is
  dropped.

### Fixed

- Entities without a page name no longer end up on a separate untitled page
  that the user cannot name or order: every page is set up in the pages
  dialog, and pages no longer follow the order their names first appear in.

## v2.1.2 - 2026-11-13

### Added

- Choose width and height for each entity tile on the native display. Width is
  half or full; height is half (the compact tile) or full. A full-height tile
  carries the entity's own buttons: up/stop/down for a cover, minus/plus for a
  thermostat target, light brightness, fan speed or number, and previous/next
  for a select. Brightness steps by ten percent on the tile, fan speed by
  about ten percent and at least one of the fan's own speeds. A fan's tile
  shows its speed next to on/off, as a light's shows its brightness.
  Sensors, switches and buttons can be resized the same way. Automatic keeps
  the size each type had before, so existing dashboards do not change.
  Requires updated display files on the device.
- Media players on the native display. A tile shows what is playing; at full
  height it carries previous, play/pause and next. The submenu adds volume,
  mute, source and sound mode. Only features the player reports are offered,
  and no command can start arbitrary media. Requires updated display files on
  the device.
- Place the weather card on the native display: **Weather - Page** and
  **Weather - Position** in the entity-display dialog move it to a named page
  and sort it among that page's tiles; the unnamed page of entities without a
  page name cannot take it. Unplaced, it stays at the top of the status page.
- Record the doorstation without a ring: `capture_doorbell_call` gains
  `capture_mode: on_demand`, which captures video with or without audio while
  media is idle and no other camera client is active. Until the capture ends,
  new camera clients are turned away. `ring` stays the default, so existing
  automations do not change; announcements remain available in ring mode only.

### Changed

- Write the display's QML and JavaScript files to the device without comments,
  blank lines and indentation. The installed files are about 30 % smaller
  (roughly 140 kB instead of 200 kB); their behaviour is unchanged. The first
  update rewrites the display files once because their content hash changes.
- The agent reports a failed takeover of the device's media service as
  `media_takeover_failed`, and its log lines about the device media service
  start with `device-media:`. Nothing in Home Assistant evaluates either; they
  only appear in the agent's last error and log.
- Alarm service calls fail with a translated error when the alarm rejects the
  command or does not confirm the new state, instead of reporting success.
  Only an explicit code rejection is reported as a wrong PIN; a missing
  confirmation is reported as `alarm_state_unconfirmed`. Automations that call
  the alarm services against a slow alarm can now see that error.

### Fixed

- Fan speed minus/plus moves to the fan's next speed. It stepped by one
  percent, and a fan rounds a percentage up to its next speed, so on a fan with
  few speeds minus never lowered it.
- On a number with a fractional step, such as 0.05 to 1 in steps of 0.05, the
  slider reaches the top of the range and plus at the top no longer lowers the
  value.
- Setting a light's brightness or a fan's speed to 0 on the display is
  confirmed once it is off, instead of ending as unconfirmed.
- A choice on the display, such as a select's options or a media player's
  sources, offers its first options, at most 50 and at most 2 kB of the
  display's answer, and the longest choice lists are shortened further, one
  after another, when the dashboard would still not fit. A list of hundreds of entries, or several
  players sharing a long favourites list, made the dashboard larger than the
  agent reads in one response, and every page then showed Home Assistant as
  unavailable. A dashboard too large for other reasons is logged as a warning.
- Emptying a page name in the entity-display dialog clears it, emptying a
  custom name shows the Home Assistant name again, and an emptied position
  returns to the automatic one. Home Assistant leaves an emptied field out of
  the form it sends, so the saved value came back.
- Emptying the weather entity, the alarm entity, the alarm page entity or the
  action list in the dashboard settings of an existing entry removes it. The
  saved value came back for the same reason.
- The entity-display dialog cuts a page name to 60 characters and rounds a
  position to a whole number. Such a value used to send the user back to the
  dashboard settings without a message, and the dialog's changes were lost.
- A delayed status answer during camera reconciliation can no longer close a
  doorbell session that is just starting. Closing a go2rtc session also closes
  its websocket on current Home Assistant versions, which wrap it.
- Overlapping event registrations no longer let an older event selection
  overwrite a newer one or leave several renewal timers running.
- A card action still in flight when the card is reconfigured finishes against
  the camera it started on and reports only to the card that started it. While
  an answer is pending, a second Answer press is ignored and Hang Up still
  works.
- Hanging up, a closed connection or a replaced card cancels a microphone start
  that is still waiting for permission, so a late permission cannot restart
  the call. A Home Call can no longer take over a doorstation answer that is
  still waiting for the microphone.
- The native agent measures its call, media, command and ringer deadlines on
  the monotonic clock, so setting or correcting the device clock no longer
  shortens or extends them. Its MQTT reconnect and keepalive timers, the
  network recheck, mDNS announcements and the display's long-poll waits still
  follow the device clock.
- Voicemail and memo downloads no longer block the agent. They are sent in
  small steps from its poll loop, at most four at a time; a fifth is answered
  with `503 media_transfers_busy`. A download that makes no progress for two
  seconds is closed.

### Upgrade

- The native agent moves to `2.1.2`. The agent-update Repair offers the
  update, the new display files come with it, and the integration re-applies
  an active Display patch itself, which restarts the device GUI once. Tile
  sizes, media player tiles and the placed weather card need these display
  files.
- Home Assistant 2026.7 remains the minimum. Existing integration entries and
  card configurations can be kept.

## v2.1.1 - 2026-11-10

### Fixed

- Serialize the display's requests to Home Assistant. The agent keeps one
  forwarded request in flight and answers a second one with
  `display_command_pending`, so a page opened while the home page was still
  refreshing its buttons could show a red `API error: 503` once. Requests now
  queue instead of competing, and an overflowing queue reports the reason
  instead of dropping the request silently.
- Show the alarm page's status error in the configured language. The status
  error was the only message that bypassed the display translations and printed
  the raw English transport string; the numeric code is kept in brackets.
- Let a changed home page button mode reach the device. The mode is part of the
  page the Display patch generates, so changing it now re-applies the patch
  when the patch is active, instead of requiring the Display patch switch to be
  turned off and on again.
- Stop an absent home page button mode from meaning two things. The dashboard
  form offered the dynamic buttons while applying the patch read a missing
  setting as the fixed pair, so opening and saving the dashboard step could
  switch the device's home page without anyone choosing it. Existing entries
  keep the buttons they are running, recorded once on upgrade, and the form
  shows that state.

### Changed

- Answer display pages asking for the same state from a single request, so the
  home page buttons and a page's own status no longer cost two round trips.

### Upgrade

- The native agent stays at `2.1.0`; only its bundle changes, because the
  display files ship with it. The agent-update Repair offers the update, and
  the integration re-applies an active Display patch itself, which restarts the
  device GUI once.
- Home Assistant 2026.7 remains the minimum. Existing integration entries and
  card configurations can be kept.
- Upgrading records the home page button mode an entry is running. Nothing on
  the device changes; the dashboard options simply show the mode that is active.

## v2.1.0 - 2026-11-10

### Added

- Native C300X display dashboard in the original blue design, with controls for
  lights, covers, climate entities and fans next to read-only sensors. The
  two-column overview opens a tile's submenu from anywhere on the tile; lights
  and fans also keep an on/off switch on the tile itself. Lights offer
  brightness, color swatches and bounded white presets on separate white and
  color tabs. Covers show the actual position with fixed up/stop/down controls.
  Climate entities report activity separately from HVAC mode and expose the
  supported fan, swing and preset modes. Fans expose speed, oscillation,
  presets and direction. Sensors get larger readings and selected supplementary
  values. Sliders send on release, state updates are event-driven without
  periodic device polling, and command feedback distinguishes sending, accepted
  commands and state confirmed by HA.
- Display page assignment and per-page entity positions in the existing Home
  Assistant dialogs. Existing selections and labels are retained.
- HA-owned display notifications with stable IDs, a bounded priority queue,
  expiry, explicit dismissal and up to two allowlisted actions, plus a calendar
  reminder blueprint. No display wake or overlay during PIN entry or calls.
- Context-sensitive Alarmo subpage. The PIN keypad appears only when needed,
  including entry delay; modes without a PIN execute directly and pending
  commands block repeat taps until the status is refreshed. An optional Alarmo
  quick entity with confirmed state can be left empty to hide the action.
- Optional native Home Assistant camera microphone support on HA 2026.11+,
  disabled by default. Requires the option, HA Labs Two-way audio, WebRTC,
  HTTPS and microphone permission. Card talkback is unchanged, and no agent
  update or extra idle polling is required.
- Opt-in beta and release-candidate support with the same bundled card, agent
  and release validation as stable versions. Prereleases never replace GitHub
  Latest, and publication verifies downloads and preserves existing assets.
- Independent card-editor options to show or hide the Open door and Staircase
  light buttons. Both remain visible by default.

### Fixed

- Require the existing maintenance credential for agent configuration changes;
  the API token cannot enable maintenance or replace its token. Explicit
  bootstrap and re-enabling maintenance with its own token remain supported.
- Enforce camera control permission on Home Call WebSocket commands, bind ICE
  candidates to the originating connection's live subscription, and enforce HA
  caller permissions for C300X services while preserving the caller's context.
- Cancel pending WebRTC offers on stop and media-end events, block new offers
  until explicit stopping finishes, discard late provider callbacks, and cancel
  in-flight camera connection setup when the player closes or the camera
  unloads. Recheck media ownership before stopping a closing camera session and
  serialize Home Call admission and start with teardown and idle cleanup.
- Isolate simultaneous captures and Wyoming results, return exact artifact
  paths to automations, and reject guarded unlock for another device's capture.
  Bound temporary workspaces to 64 per directory, expiring after one hour.
- Reserve ring captures atomically before an unlock attempt and keep all used
  IDs for the freshness window, including across restarts. Corrupt ledgers are
  rejected instead of allowing a replay.
- Validate the complete agent update before installation, restore previous
  files on an apply failure and publish bundle metadata only after successful
  activation. Rebuild the native agent when its version or build settings
  change, and reject ABI checks when the verification tool fails.
- Replace the optional legacy Paramiko installer with current AsyncSSH, keeping
  device-required legacy algorithms scoped to explicit bootstrap and recovery.
  Normal agent updates remain SSH-free.
- Forward display commands asynchronously so HA can call back into the agent
  without a timeout deadlock, and reject concurrent display commands instead of
  queueing physical actions. Preserve complete display request targets and
  options, rejecting oversized requests instead of truncating them.
- Reject HTTP errors, empty responses and incomplete display callback headers
  instead of reporting Home Assistant as connected.
- Defer ringer status verification until device confirmation instead of feeding
  the previous mute state back into the GUI during a queued change. Guard
  concurrent status reads and handle missing events with a final verification.
- Keep notification actions pending until the HA service call finishes, and
  cancel pending work when the integration unloads. Replace event registrations
  without leaving orphaned renewal timers or registry listeners, and stop and
  reap capture subprocesses when their owning task is cancelled.
- Keep the selected PIN mode across unchanged alarm status updates, clear PINs
  on page exit, ignore stale replies and show unavailable alarm data as
  offline.
- Refresh stored-message metadata again when a newer change arrives during an
  ongoing fetch, without adding periodic device polling.
- Do not report temporary agent unavailability as a repairable media setup
  fault; media setup Repairs now name the failed checks in their title.
- Record only actual watchdog trigger values in the diagnostics CPU attribute,
  avoiding duplicate history for healthy CPU observations.
- Keep card controls in the top footer row when text wraps on narrow cards.

### Changed

- Consolidate WebRTC session ownership and ICE candidate handling, group camera
  session ownership, and separate native display callback transport,
  update-file handling and shared file operations from HTTP orchestration.
- Scope Home Assistant test mocks to individual tests, removing global module
  replacements that made combined and isolated test runs behave differently.
- Update the pinned CodeQL actions to 4.39.3.

### Upgrade

- Includes a freshly built native agent `2.1.0`. Install the integration,
  restart Home Assistant, complete the agent-update Repair and apply the
  **Display patch**. Applying the patch restarts the device GUI.
- Upgrading from `2.0.0` or from any `2.1.0` beta uses the same steps. The
  Display patch has to be reapplied in both cases.
- Home Assistant 2026.7 remains the minimum. Existing integration entries and
  card configurations can be kept.
- Ringer feedback corrections are covered by local tests; confirmation with the
  corrected agent on affected devices is still open (issue #65).

## v2.0.0 - 2026-11-02

### Fixed

- Cancel in-flight timer-driven event registrations when unloading the
  integration, preventing late callbacks into a removed runtime.
- Send a complete 20 ms PCMU silence frame when the microphone is inactive,
  matching the RTP timestamp increment. Speex silence is unchanged. This
  corrects undersized agent packets. Repeated on-device PCMU on-demand tests
  passed without a reboot.
- Bound incoming HTTP request work, reject incomplete or ambiguous requests,
  and send complete responses even when sockets accept only part of a write.
- Deliver event callbacks outside the agent's main loop through a bounded
  queue. Record delivery only after confirmation and keep event IDs unique
  across buffer wraparound and agent restarts.
- Stop memory-diagnostic collection when debug logging is disabled and share
  one collector across integration entries.
- Reuse stored-media downloads and conversions through a bounded, short-lived
  RAM cache. Add byte-range playback and explicit download/conversion limits.
- Use one runtime watchdog for recovery commands, avoiding duplicate GUI reloads.
- Reject late message refresh results after an integration reload and complete
  entry cleanup even when releasing one resource fails.
- Cancel and await camera background tasks during removal, finish interrupted
  session cleanup, and dispose of old card sessions before reconfiguration.
- Run QML maintenance and GUI reload jobs with bounded execution outside the
  agent's event loop, keeping event processing responsive during maintenance.

### Changed

- Replace the misleading `device_reboot_count` diagnostic attribute with
  `agent_restart_count`, based on confirmed agent-instance changes. Adjust
  templates using the old attribute; agent restarts do not prove device reboots.
- Exclude volatile diagnostic attributes and memo text from new Recorder
  history entries. Live attributes remain available; existing history and
  backups are not deleted.
- Include direct external runtime dependencies in the release SBOM and clarify
  provenance, callback authentication, privacy, and accepted legacy SSH risks.
- Reuse the short-lived message cache for media browsing and resolution.
- Separate runtime resource ownership and display operations, and expand real
  Home Assistant lifecycle, browser, transport, and security validation.

### Upgrade

- Update the native agent to 2.0.0 to apply the PCMU correction and agent
  transport improvements; updating only the integration is insufficient.
  No firmware patch is required.
- Home Assistant 2026.7 remains the minimum supported version; validation also
  covers Home Assistant 2026.10. Keep existing integration entries when updating.

## v1.9.10 - 2026-11-02

### Added

- Door unlock and staircase-light buttons at the bottom right of the card,
  using the selected device's existing Home Assistant button entities.

### Fixed

- Keep card sensors and call controls associated with the selected camera's
  device, including current Home Assistant device-registry metadata. Missing
  assignments no longer fall back to another doorstation.
- Keep the reconnect-grace timer and entity-registry refresh listener on the
  Home Assistant event loop. A failed event registration could otherwise trigger
  a Repairs thread-safety warning after 15 seconds.
- Wait for a device state event and verified readback when the GUI has queued
  a ringer change but the device still reports its previous value. Keep the
  existing bounded command deadline without polling or repeating device writes.
- Report rejected ringer commands as handled Home Assistant errors rather than
  unexpected WebSocket exceptions. Allow the request to outlast device confirmation.

### Diagnostics

- Identify the failing registration stage in event-registration warnings without
  extra device requests. A connection closure is not treated as proof of a reboot.

### Upgrade notes

- Includes native agent 1.9.10 for the ringer confirmation fix. Update the device
  agent to activate it. The event-loop callback fix is Home Assistant-side only.

## v1.9.9 - 2026-11-02

Includes all changes from the withdrawn v1.9.8 release.

### Fixed

- Install all GUI components required for ringer mute/unmute with agent 1.9.9.
  Agent self-updates use existing maintenance access without extra SSH credentials.

- Send the core GUI's call-end notification to the agent's default UI port
  (8090). Detect and repair older hooks targeting 8092 when reapplying the
  core QML patch; reload the device GUI to activate the correction.
- Synchronize ringer mute/unmute with the device GUI's saved audio state so
  an unanswered call cannot restore an old mute setting (#65). Requires the
  updated agent and core QML hook, including a GUI reload. Commands fail
  explicitly when GUI confirmation is unavailable. Ringer operation is confirmed
  on the test device.

### Added

- Optional verified HTTPS for event and display callbacks through an explicit
  HTTPS callback base URL override. Requires an updated agent. HTTP keeps its
  existing transport without TLS initialization. Changing HTTP/HTTPS modes
  restarts only the agent, deferred while media is active. HTTPS adds TLS work
  on the device; certificate errors never fall back to HTTP. HTTPS operation is
  confirmed on the test device.

### Changed

- Prepare Marketplace installation documentation and the doorbell/intercom
  manifest category while retaining the HA 2026.7 minimum and HACS archive layout.
- Construct DeviceInfo through its public constructor for forward compatibility
  without relying on dictionary mutation. Document API deadlines and LTS work.
- Do not load the unused AnyIO pytest plugin, avoiding its deprecated
  CallSpec2 import without suppressing warnings or changing HA dependencies.
- Validate against Home Assistant `2026.10.0`, keeping the `2026.7.0` minimum.
  Use Probatio explicitly on HA 2026.9+ and Voluptuous on older supported HA
  versions. Keep schema validators, exception types and camera API imports
  aligned with each HA version, with real form, service and websocket tests.
- Raise the minimum supported Home Assistant version to `2026.7.0` to address
  the three reported HA security advisories. Align HACS, documentation, CI and
  release metadata with this baseline. Update HA before installing this
  release; HA 2026.5 and 2026.6 are no longer supported.
- Group routine Actions and Python tool updates quarterly, with one open PR per
  area. Keep security-update PRs independent and put both HA validation targets
  in Dependabot-readable manifests used directly by CI. Replace text-based
  dependency checks with parsed configuration checks and remove the unused
  pip-compile input that caused transitive pin churn.
- Remove the on-demand teardown settle window introduced in 1.9.7. Hardware
  testing showed it did not prevent the PCMU reboot while delaying reconnects
  by up to 8 seconds. SIP-setup failure reasons remain available.
- Tear an on-demand session down by removing only the agent's own media-service UDP
  clients instead of issuing a global pipeline stop. Log unacknowledged
  removals, distinguishing a NACK from a missing ACK; a NACK can occur after
  SIP BYE has already removed the pipeline.
- Offer only PCMU in the on-demand SDP when the device codec is PCMU, instead of
  a full multi-codec offer, so the negotiated codec matches the configured one
  (#55).
- Preserve separate SIP messages received together over TCP, including an INVITE
  final response following `100 Trying`. Reassemble fragmented messages within
  a bounded deadline and reject incomplete or invalid frames.
- PCMU device reboots in #55 remain unresolved. The cleanup and SDP changes
  require device validation and are not a confirmed reboot fix.

### Upgrade notes

- Includes a freshly built native agent `1.9.9`. Update the device agent and
  core QML hook together, then reload the device GUI to activate the ringer
  synchronization and corrected call-end notification. Updating only the HA
  integration is not sufficient.
- PCMU on-demand reboots (#55) remain unresolved; use `speex` to avoid the known
  PCMU-specific failure. The media changes are not a confirmed reboot fix.

## v1.9.7 - 2026-10-05

### Removed

- Remove the firmware teardown drain patch entirely. Hardware testing showed it
  did not stop the device from rebooting on an overlapping on-demand teardown, so
  the audio codec no longer applies it and PCMU no longer depends on it.

### Fixed

- Serialize on-demand media sessions: hold a new session off until the previous
  one has torn down on the device instead of starting into the overlap, which
  was what rebooted a PCMU device on a quick reconnect (#55). The start waits
  rather than returning an error, so a reconnect sees a slightly delayed connect.
- Name why on-demand SIP setup failed (the SIP reject code, an IO failure or a
  timeout) instead of reporting a bare `ondemand_sip_setup_failed`.
- Keep a completed codec switch successful when the closing read-only remount
  reports the root filesystem busy; the switch had already been written.
- Start SSH before the audio codec switch reboots the device, matching the
  explicit reboot and removal paths, so a codec change cannot lock out SSH.

### Upgrade note

- If your device is on the `pcmu` audio codec, switch it back to `speex` before
  updating. 1.9.7 no longer touches the media daemon, so a device still carrying
  the patch keeps it; the longer drain is harmless on speex. To return the daemon
  to the stock binary, run `--restore-media-patches` on the 1.9.6 agent before
  updating.

## v1.9.6 - 2026-10-04

### Fixed

- Keep CPU readings consistent between HTTP and push updates, recover missing
  updates after reconnect, and mark expired measurements unavailable.
  Requires the native agent update to 1.9.6.
- Report the running talkback codec and RTP payload type in agent capabilities.
- Stop blocking working media when no literal `c300x` SIP database entry exists
  (#56). Keep genuine HA-user and routing failures blocking, remove the false
  app-registration Repair, and retain entry presence as a diagnostic flag.
- Refuse PCMU media startup when its required teardown patch cannot be installed
  or is not loaded by the running media daemon. Keep the activation requirement
  visible after an agent restart, including devices already configured for PCMU.
- Roll the firmware teardown patch back before the agent removal deletes its
  backups. Removal used to drop the original copy while leaving the patched
  media daemon in place, so the device kept a modified binary with no way back.
  The codec is restored first so PCMU is never left without its drain patch, and
  a failed rollback keeps the agent files and backups untouched.
- Publish a confirmed forwarding change exactly once. The readback wrote the
  acknowledged state straight into the duplicate cache, which then swallowed the
  device's own notification, so automations never saw the change at all. Present
  since 1.9.5.
- Evaluate the CPU watchdog on the sample that trips it. Subscribers were
  notified before the watchdog had seen the new reading, so a session was only
  closed on the following sample; discarded or stale readings no longer reach the
  watchdog either.

### Added

- Couple the PCMU codec switch to a size-preserving media teardown-drain patch.
  Both drain delays change from 25 to 200 ms. Complete source and patched files
  are SHA-256 allowlisted; backups are verified before patching or restoration.
  Unknown, modified, partially patched and truncated files are rejected.
- Backfill the patch on already-PCMU devices at agent start or repeated apply.
  Repeated checks do not rewrite an installed patch. Restoring the codec leaves
  the drain patch in place, with a separate verified restore path.
- The drain extension targets the observed on-demand PCMU teardown hang;
  repeated physical-device teardown testing remains outstanding.

### Changed

- Share the range-patch mechanics (atomic copy, remount handling, per-range hash
  verification) between the device binary patchers instead of duplicating them,
  so the two cannot drift apart.

### Maintenance

- Update CodeQL Action to 4.38.2 and the pinned Hassfest action.

## v1.9.5 - 2026-10-03

### Fixed

- Confirm forwarding changes with a device readback before reporting success.
  Failed or rejected changes no longer appear as Home Assistant forwarding;
  the Ring Call receiver follows the confirmed device mode.
- Report a missing device-side C300X SIP user in media readiness and self-test.
  The guidance points to device provisioning through the BTicino app instead
  of offering a Home Assistant repair for a device-owned identity.

### Security

- Generate specification-valid SPDX 2.3 release SBOMs with the required file
  SHA-1 identifiers, SHA-256 checksums and package verification code, and
  validate them with the official SPDX tools before publication. SHA-1 is used
  only for SPDX compatibility; SHA-256 remains the release integrity checksum.
- Verify both SLSA provenance and SPDX SBOM Sigstore bundles against the release
  workflow, tag ref and commit before publishing release assets.

### Maintenance

- Update CodeQL Action to 4.38.0 and the pinned Hassfest action.
- Update validation dependencies to NumPy 2.5.3 and Ruff 0.16.9.

### Upgrade Notes

- Restart Home Assistant after updating the integration.
- This release includes a newly built ARMHF C300X device agent `1.9.5`.
  Update the device agent from Home Assistant to receive the forwarding and
  device identity fixes.

## v1.9.4 - 2026-09-06

### Changed

- Accept Ring Call forwarding on Smartphone as a deliberate operating mode
  (#48). Forwarding only selects which target receives incoming Ring Calls; it
  never gated on-demand video, its talkback or Home Call. Media readiness now
  reports a non-blocking warning instead of `blocked`, no media-setup Repair is
  raised for it, and the warning explains that answering Ring Calls in Home
  Assistant requires Home Assistant forwarding.
- The media-setup Repair never changes Ring Call forwarding anymore. It used to
  switch the device to Home Assistant as part of an unrelated "Fix now", which
  silently took incoming calls away from the app. The Forwarding
  select remains the only, deliberate switch.
- The card's readiness chip only offers to open Repairs for `blocked` or
  `unavailable`; a forwarding warning is informative and no longer rendered as
  a button.
- Installations can now find the integration directly in the HACS default
  repository list; adding it as a custom repository remains a fallback while
  the listing propagates.

### Upgrade Notes

- Restart Home Assistant and hard-reload dashboards after updating because the
  bundled C300X card changed.
- The packaged native C300X device agent remains at `1.9.2`; no agent update is
  required for this Home Assistant/frontend-only release.

## v1.9.3 - 2026-08-23

### Fixed

- Stop reporting media readiness as blocked when the smartphone forwarding
  state simply cannot be read. The select's internal "unknown" placeholder was
  scored like a real non-Home-Assistant mode, so a device whose forwarding was
  merely unreadable looked misconfigured.
- Make the Repair issues for media setup, the Home Assistant media user and the
  device QML hook appear at all. They were gated on a check that answered "video
  disabled" for every real installation, so none of them could ever be raised.
- Stop discarding the delete buttons' entity settings on every start. The same
  faulty check made the stale-entity cleanup run each time, removing the
  registry entries for the video-message and memo delete buttons -- including
  any rename, area or hidden flag -- which the button platform then re-created.
- Report an unprovisioned device as its own setup failure. A device with no
  smartphone pairing was told to switch forwarding to Home Assistant, and the
  repair offered to do it, although there is nothing to switch.
- Keep a known forwarding state when a push cannot be parsed, and report the
  pushed mode in the `smartphone_forwarding_changed` event instead of the
  previously stored one, so automations are not handed a stale value as a
  change.

### Changed

- Extend the diagnostics download so media problems can be answered from the
  file: the media-readiness verdict including the forwarding state in plain
  text, how the media-user setup switch is registered, the four agent fields
  the report previously dropped (among them the reason a media session was
  refused), and the video-bridge counters that show how far an RTSP attempt
  got, whether the agent refused it, and whether any media arrived.

### Upgrade Notes

- Restart Home Assistant after updating.
- The native C300X device agent is unchanged from `1.9.2`; no agent update is
  required for this Home Assistant-only release.
- If you keep the C300X display integration switched off in the integration
  options while a Display patch is active, the three delete buttons are no
  longer created. They were only present because the option could not be read;
  enable the option to get them back.

## v1.9.2 - 2026-08-22

### Fixed

- Recreate the Home Assistant media user when the device has lost it. The setup
  ran only once per config entry, so a device that lost the user later -- for
  example through a firmware update or a factory reset -- kept a repair hint
  that nothing could clear. A device that is already set up is still never
  written to, and opting out of the media-user creation still opts out.
- Stop the phone ringing when the door is opened. The Android and iOS Ring Call
  blueprints previously kept alerting until Answer, Hang up or the notification
  timeout, even though the visitor had already been let in. The Ring Call itself
  is left running.
- Keep on-demand streams stoppable from every card. Leaving the page (or opening
  the card on a second device) left a running stream that could no longer be
  stopped from the UI, because the stop control required a stream in that very
  browser. A passive ring preview stays non-stoppable.
- Update bundled blueprints that were installed before the managed-blueprint
  manifest existed (1.8.0). Those files looked customized and stopped receiving
  blueprint fixes; an untouched copy of previously shipped content is now
  refreshed, while genuinely edited blueprints are still preserved.
- Keep the (default-disabled) device-agent diagnostics sensor in sync with the
  media state. The agent pushes diagnostics only when it writes something, so
  the sensor kept whatever the last full refresh had seen: after a doorbell ring
  it stayed on "Doorbell call active" long after the call ended, and after a
  reload it stayed on "Idle" even while a call was running. It now follows the
  camera's live bridge view, without any additional request to the device.
- Say which half of the C300X media identity is missing. A Home Assistant media
  user that had simply never been created was reported as "no usable C300X media
  identity is configured", which points at the device instead of at the setup
  action; that wording is now reserved for a device without a SIP domain.
- Answer rejected RTSP pulls with `503` instead of closing the connection
  without a response. A busy or lost client slot reached go2rtc as a bare
  `error=EOF` with no explanation; the reason is now visible in the client log
  and in the agent's `last_rtsp_reject_reason` diagnostics field.

### Changed

- Report the Home Assistant media-user status and the device-agent self-test
  result (per-check verdict and reason code) in the integration diagnostics
  download, so a failed self-test can be diagnosed from the attached file.

### Upgrade Notes

- Restart Home Assistant after updating.
- Hard-reload all open Home Assistant browser dashboards after updating so the
  bundled frontend modules are refreshed from the installed integration
  version.
- Update the native C300X device agent from Home Assistant to `1.9.2`.
- Bundled blueprints are refreshed automatically on the next Home Assistant
  start. Blueprints you edited yourself are still preserved, so re-apply your
  changes if you customized the Ring Call blueprints.

## v1.9.1 - 2026-08-16

### Changed

- Default the WebRTC ICE candidate filter to `prefer_ipv4_ula` instead of `all`.
  Rotating global/SLAAC IPv6 and link-local candidates often won ICE and then
  stalled, making the video start noticeably slower; the new default drops those
  while keeping IPv4 and stable local ULA IPv6 (and never the TURN relay), so
  streams start faster without breaking IPv6-local setups. Existing entries that
  already stored a policy keep their choice; set it back to `all` to restore the
  previous behaviour.

### Fixed

- Refresh the native Alarmo display page when it becomes visible again and use
  the same configured "keep page open" option as the Home Assistant dashboard
  page when the C300X display turns off.
- Bump the packaged native-agent version to `1.9.0` after the v1.9.0 release
  changed the agent binary while still reporting `1.8.3`, so Home Assistant can
  reliably detect whether the restarted process is actually the updated agent.
- Add a release gate that rejects native-agent or device-bundle changes unless
  `native_agent/VERSION` is changed in the same release.

### Upgrade Notes

- Restart Home Assistant after updating.
- Update the native C300X device agent from Home Assistant so it reports
  `1.9.0`; active display patches should be refreshed by the agent update path.

## v1.9.0 - 2026-08-08

### Added

- Add opt-in WebRTC ICE candidate filtering for environments that need to avoid
  selected local candidate families.
- Keep the minimum Home Assistant baseline at `2026.5.0` while validating the
  current matrix against `2026.8.1`; CI now installs Home Assistant separately
  so repo-tracked dev locks do not pin Home Assistant transitive dependencies.

### Fixed

- Use the configured Callback base URL before asking Home Assistant for an
  internal URL, and fall back to the local agent-route source address when no
  internal URL is available.

## v1.8.4 - 2026-07-13

### Fixed

- Clear stale camera busy states after interrupted WebRTC/on-demand browser
  sessions once the device agent reports the camera is idle, so the doorbell
  card can start the next view again without waiting for a missed close event.
- Keep stale Home Call WebRTC sessions on their own cleanup path so a doorbell
  idle refresh cannot interrupt an active Home Call.
- Accept WebRTC start calls from the bundled card even when the browser omits
  optional start parameters.

### Upgrade Notes

- Restart Home Assistant after updating.
- Hard-reload all open Home Assistant browser dashboards after updating so the
  bundled frontend modules are refreshed from the installed integration
  version.
- The native C300X device agent is unchanged from `1.8.3`; no agent update is
  required for this Home Assistant/frontend-only fix.

## v1.8.3 - 2026-07-13

### Fixed

- Fix intermittent HA Cloud/on-demand video freezes during startup by keeping
  the native media window alive until the RTSP client has actually entered
  `PLAY`.
- Fix answered Ring Call sessions where the answering browser could remain on
  the preview stream while another dashboard continued to play the call preview.
- Reduce native-agent CPU work during streaming by forwarding interleaved RTP
  packets with a single write and throttling high-rate RTP timestamp bookkeeping.

### Upgrade Notes

- Restart Home Assistant after updating.
- Hard-reload all open Home Assistant browser dashboards after updating so the
  bundled frontend modules are refreshed from the installed integration
  version.
- Update the native C300X device agent from Home Assistant to `1.8.3`.

## v1.8.2 - 2026-07-12

### Fixed

- Keep HA Cloud on-demand WebRTC sessions alive across short transient
  `disconnected` ICE states instead of closing the card immediately.

### Upgrade Notes

- Restart Home Assistant after updating.
- Hard-reload all open Home Assistant browser dashboards after updating so the
  bundled frontend modules are refreshed from the installed integration
  version.
- The native C300X device agent is unchanged from `1.8.1`; no agent update is
  required for this frontend-only fix.

## v1.8.1 - 2026-07-11

### Added

- Add opt-in experimental native PCMU audio-codec mode for the C300X device
  agent, exposed through a Home Assistant audio-codec select that is disabled
  by default.
- Adapt the bundled doorbell card for PCMU doorstation audio gain, including a
  soft limiter so boosted audio does not hard-clip.

### Fixed

- Keep Ring Call capture, announcements and talkback aligned with the codec
  currently running on the device, including legacy Speex agents and unresolved
  startup codec state.
- Keep the audio-codec select on the live codec until the required reboot makes
  a pending PCMU/Speex change active.
- Reduce idle task/coroutine growth by coalescing repeated Display bridge alarm
  notifications.
- Preserve user-customized bundled blueprint files during setup and upgrades.

### Upgrade Notes

- Restart Home Assistant after updating.
- Hard-reload all open Home Assistant browser dashboards after updating so the
  bundled frontend modules are refreshed from the installed integration version.
- Update the native C300X device agent from Home Assistant to `1.8.1`.
- PCMU mode is experimental and opt-in; enable the audio-codec select manually
  before using it. Audio-codec changes require the device/agent reboot prompted
  by the integration before the new codec is active.

## v1.7.6 - 2026-07-07

### Fixed

- Stabilize WebRTC media shutdown so stopping an on-demand view or ring-call
  session closes Home Assistant/go2rtc clients before the C300X media session is
  stopped.

### Upgrade Notes

- Restart Home Assistant after updating.
- Hard-reload all open Home Assistant browser dashboards after updating so the
  bundled frontend modules are refreshed from the installed integration
  version.
- Update the native C300X device agent from Home Assistant to `1.7.6`.

## v1.7.5 - 2026-07-06

### Fixed

- Refresh Media readiness and related Repairs after the startup/reload sync
  reads the current device-user and self-test state.
- Keep Media readiness on stable agent-owned checks so reloads do not wait on
  a live SIP reachability probe.
- Avoid side effects while selecting the Home Assistant WebRTC provider for a
  C300X media session.
- Stop C300X doorbell media after failed or closed WebRTC provider sessions
  more reliably.
- Keep bundled blueprint installation compatible with existing Home Assistant
  installations.

### Upgrade Notes

- Restart Home Assistant after updating.
- Hard-reload all open Home Assistant browser dashboards after updating so the
  bundled frontend modules are refreshed from the installed integration
  version.
- Update the native C300X device agent from Home Assistant to `1.7.5`.

## v1.7.4 - 2026-07-06

### Fixed

- Fix Android Ring Call notification **Answer** handling so it answers first
  and then opens the configured Home Assistant dashboard in the Companion App.
- Fix iOS Ring Call notification **Answer** handling so it opens the configured
  dashboard when the Companion App comes to the foreground.
- Show the unprovisioned smartphone forwarding state as a read-only status
  instead of reporting it as an unknown mode.

### Upgrade Notes

- Restart Home Assistant after updating.
- Update the native C300X device agent from Home Assistant to `1.7.4`.

## v1.7.3 - 2026-07-06

### Fixed

- Fix the initial display dashboard setup page so Home Assistant receives the
  required Display patch status placeholder and no longer logs a missing
  `qml_patch_status` translation value.
- Add validation coverage for Display patch status placeholders and translated
  placeholder parity.

### Upgrade Notes

- Restart Home Assistant after updating.

## v1.7.2 - 2026-07-05

### Fixed

- Stop failed on-demand WebRTC provider starts cleanly so the C300X media
  session is not left running after a provider setup error.
- Keep Ring Call preview media running when one browser's provider setup fails.
- Emit stable door-unlock start/end events for lock activations so automations
  listening for unlock completion also work with additional activation buttons.
- Deduplicate local door-unlock and stair-light echoes from the device event
  stream.
- Add stair-light release events and complete translations for mapped device
  agent events.

### Changed

- Reduce redundant Lovelace card DOM updates during frequent Home Assistant
  state refreshes.

### Upgrade Notes

- Restart Home Assistant after updating.
- Hard-reload all open Home Assistant browser dashboards after updating so the
  bundled card module is refreshed from the installed integration version.
- Update the native C300X device agent from Home Assistant to `1.7.2`.

## v1.7.0 - 2026-07-05

### Added

- Add configurable device activation buttons in setup, options, and reconfigure
  flows.

### Fixed

- Keep Ring Call preview and busy state synchronized across multiple open
  dashboards.
- Prevent Ring Call answer events from toggling the C300X ringer mute switch.
- Deduplicate stair-light activation events.
- Keep on-demand video relay teardown stable so stopped streams do not leave
  stale sessions behind.
- Load SSH installer dependencies only when SSH-based agent install or repair
  is used, so normal integration startup is not blocked by optional installer
  packages.
- Keep manual stair-light activation configuration within the native 16-item
  limit.
- Reserve the generated `stair_light` activation ID in all activation modes to
  avoid conflicting custom buttons.
- Align Home Assistant activation-address validation with the native device
  agent limit.

### Upgrade Notes

- Restart Home Assistant after updating.
- Hard-reload all open Home Assistant browser dashboards after updating so the
  bundled card module is refreshed from the installed integration version.
- Update the native C300X device agent from Home Assistant to `1.7.0`.
- Use Reconfigure after updating if custom device activations were configured
  before this release.

## v1.6.6 - 2026-07-05

### Fixed

- Keep passive Ring Call preview browsers in sync after another browser answers
  the call, so they no longer freeze on a stale busy view.
- Return open Ring Call cards to idle after the answered browser hangs up.
- Keep Ring media state priority stable while the browser stream transitions.
- Harden native self-test and device-user route handling.
- Avoid exposing optional media conversion dependency details in HTTP error
  responses.

### Changed

- Add safe media timeline diagnostics for media/session troubleshooting.

### Upgrade Notes

- Restart Home Assistant after updating.
- Hard-reload all open Home Assistant browser dashboards after updating so the
  bundled card module is refreshed from the installed integration version.
- Update the native C300X device agent from Home Assistant to `1.6.6`.

## v1.6.5 - 2026-07-04

### Fixed

- Keep on-demand and Ring Call stop handling idempotent so duplicate stop
  events do not reopen a stopped media session.
- Close shared browser media sessions cleanly when another browser answers or
  hangs up a Ring Call.
- Reduce repeated go2rtc RTSP retry warnings after stopping doorstation media.

### Upgrade Notes

- Restart Home Assistant after updating.
- Hard-reload all open Home Assistant browser dashboards after updating so the
  bundled card module is refreshed from the installed integration version.
- Update the native C300X device agent from Home Assistant to `1.6.5`.

## v1.6.4 - 2026-07-04

### Added

- Add configurable live doorstation audio gain for on-demand video and Ring
  Call audio. The default is `0 dB`.

### Changed

- Keep neutral doorstation audio gain on the passthrough path, so the default
  setting does not add extra audio conversion.

### Upgrade Notes

- Restart Home Assistant after updating.
- Hard-reload all open Home Assistant browser dashboards after updating so the
  bundled card module is refreshed from the installed integration version.
- Update the native C300X device agent from Home Assistant to `1.6.4`.

## v1.6.3 - 2026-07-04

### Fixed

- Avoid Home Assistant 2026.7 startup risk by no longer importing the deprecated
  Home Assistant percentage unit constant for device load, memory and CPU
  sensors.
- Keep missing PyAV scoped to stored video-message MP4 conversion; normal
  integration startup and live video do not depend on PyAV.

### Upgrade Notes

- Restart Home Assistant after updating.
- Hard-reload all open Home Assistant browser dashboards after updating so the
  bundled card module is refreshed from the installed integration version.
- No native C300X device agent update is required when already running the
  v1.6.2 agent; the packaged device-agent bundle hash is unchanged.

## v1.6.2 - 2026-07-04

### Changed

- Raise the minimum supported Home Assistant version to `2026.5.0`.

### Fixed

- Close Home Assistant/go2rtc WebRTC sessions before stopping native RTSP media
  so hang-up does not leave go2rtc retrying a closed RTSP producer.

### Upgrade Notes

- Update Home Assistant to `2026.5.0` or newer before installing this release.
- Restart Home Assistant after updating.
- Hard-reload all open Home Assistant browser dashboards after updating so the
  bundled card module is refreshed from the new integration version.
- Update the native C300X device agent from Home Assistant to `1.6.2`.

## v1.6.1 - 2026-07-03

### Fixed

- Fix browser microphone talkback through Home Assistant's WebRTC
  provider/go2rtc path.
- Return the bundled card to idle after a Home Call is ended from the C300X
  display.
- Close passive Ring Call preview cards once another browser answers the call.
- Avoid short RTSP retry storms by waiting for native media-ready events before
  retrying a stream start.

### Upgrade Notes

- Restart Home Assistant after updating.
- Hard-reload all open Home Assistant browser dashboards after updating so the
  bundled card module is refreshed from the new integration version.
- Update the native C300X device agent from Home Assistant to `1.6.1`.

## v1.6.0 - 2026-07-03

This release moves browser media to Home Assistant's WebRTC provider/go2rtc
path and removes the integration-local `aiortc` WebRTC runtime.

### Changed

- Moves browser WebRTC handling for on-demand video, Ring Call and Home Call to
  Home Assistant's WebRTC provider/go2rtc path.
- Removes the integration-local `aiortc` media runtime so Home Assistant package
  resolution no longer has to satisfy an exact `aiortc` pin for video startup.
- Uses the same audio+video RTSP source for normal on-demand camera entity
  streams and the bundled card. Unanswered Ring Call previews stay video-only so
  multiple browser previews can keep sharing the ring media source.

### Added

- Adds native-agent RTSP backchannel support for browser microphone audio,
  forwarding go2rtc talkback audio into the existing local Speex/SRTP device
  media path.

### Fixed

- Loads Home Assistant's go2rtc integration as a required WebRTC provider and
  cleans up failed provider offers so rejected browser streams do not leave
  local media sessions active.

### Upgrade Notes

- Restart Home Assistant after updating.
- Update the native C300X device agent from Home Assistant to `1.6.0`; the
  go2rtc talkback path needs the matching native-agent RTSP backchannel support.
- Browser microphone/talkback still requires a secure frontend context such as
  HTTPS or Home Assistant Cloud. Receive-only viewing continues without
  microphone access.

## v1.5.4 - 2026-06-27

### Changed

- Reduces C300X display alarm refresh work by tracking the configured Alarmo
  blocker sensors instead of scanning unrelated binary sensors.
- Reduces duplicate WebRTC renewal work when several browser sessions share the
  same media resource.
- Avoids redundant media readiness and native-agent metrics state writes when
  the published sensor data has not changed.

### Fixed

- Reloads the C300X device GUI after a native-agent runtime update when the
  device UI is active, so the running display reconnects cleanly after the
  agent restart.
- Keeps Home Assistant integration setup from failing when optional WebRTC or
  SSH installer dependencies cannot be resolved by the current Home Assistant
  runtime.

### Upgrade Notes

- Restart Home Assistant after updating.
- No native C300X device agent update is required when already running the
  v1.5.3 agent.

## v1.5.3 - 2026-06-27

### Added

- Allows multiple Home Assistant browser sessions to watch the same doorbell
  call stream while keeping Answer and Hang Up controlled by the active call
  session.
- Adds a Home Assistant number entity for the C300X device ringer volume when
  the installed native device agent exposes ringer-volume support.

### Changed

- Updates the native C300X device agent API to expose ringer mute and volume
  state through the existing local ringer endpoint.
- Uses the C300X device UI scale for ringer volume: `0` to `10`, where `0`
  mutes the ringer on the device.
- Confirms C300X ringer volume changes against the device before updating the
  Home Assistant entity state.

### Fixed

- Keeps other browser previews from ending the active doorbell stream when one
  viewer closes its preview.
- Keeps on-demand Hang Up from stopping media when the current browser session
  is not the active stream owner.
- Keeps the C300X display alarm page in sync when an Alarmo sensor changes
  while the page is open.
- Prevents stale Alarmo blocker data from showing already closed binary sensors
  as open on the C300X display alarm page.

### Upgrade Notes

- Restart Home Assistant after updating.
- Update the native C300X device agent from Home Assistant to `1.5.3` so the
  ringer volume entity is available.
- Hard-reload the browser or clear the Home Assistant app/WebView cache if the
  doorstation card still shows old stream behavior.

## v1.4.3 - 2026-06-23

### Fixed

- Publishes the v1.4.2 package line as a stable maintenance update with the
  same packaged native C300X device agent bundle from v1.4.1/v1.4.2.

## v1.4.2 - 2026-06-22

### Breaking Changes

- Generated Lovelace dashboards now use the consolidated C300X Doorstation card.
  Older split-card dashboard layouts must be refreshed with the one-time
  Lovelace card Repair or replaced with the new card configuration.

### Added

- Adds Android and iOS Ring Call blueprints for phone alerts with Answer,
  Hang Up and dashboard actions.

### Changed

- Consolidates the Doorstation and Home Call Lovelace experience into one card.
- Reduces display dashboard load, especially while pages are hidden or the
  display is idle.
- Improves the Media Readiness flow and Repair guidance for local media setup.

### Fixed

- Improves on-demand video startup after Home Assistant restarts and after Home
  Calls.
- Keeps on-demand stop/hangup from briefly reporting an external media session.
- Restores the standard Home Assistant name picker in the card editor,
  including composed names in localized frontends.
- Keeps the card state correct after calls end.
- Improves display-side recovery after sustained high CPU load.
- Refreshes old generated C300X dashboard cards across Lovelace views when the
  one-time card Repair runs.

### Upgrade Notes

- Restart Home Assistant after updating.
- Update the native C300X device agent from Home Assistant if it is older than
  `1.4.1`.
- Run the one-time Lovelace card Repair if Home Assistant offers it.
- Hard-reload the browser or clear the Home Assistant app/WebView cache if the
  card picker or dashboard still shows old card behavior.

## v1.3.1 - 2026-06-20

### Added

- Updates the packaged native C300X device agent to `1.3.0`.
- Adds guided **Media readiness** repairs for the most common media setup
  problems, including agent reachability, media-user/routing setup, forwarding,
  firewall and callback URL checks.
- Adds bundled automation blueprints for doorbell notifications, Ring Call
  notifications, Companion App dashboard notifications, Ring Capture, local
  Wyoming transcription and strict phrase decisions.
- Adds richer C300X display dashboard options, including the dynamic home page
  default, per-entity display names/secondary text, selectable Alarm page quick
  action and improved weather display.

### Changed

- Refocuses the README setup section on the guided Quickstart path so new users
  start with HACS, agent setup, Media Readiness and the bundled card in the
  right order.
- Installs the bundled automation blueprints into Home Assistant's blueprint
  folder when the integration loads, so they appear in the normal Blueprint UI.
- Keeps dashboard entity order aligned with the configured order instead of
  grouping mixed entity types by class.
- Reduces C300X display dashboard refresh traffic and keeps image/dashboard
  tiles consistent in mixed dashboard payloads.
- Improves Ring Call and on-demand RTSP recovery when the first media frame or
  a stale media reader fails.

### Fixed

- Prevents Alarm page quick actions from refreshing the wrong display page.
- Keeps Wyoming transcription blueprints from running without the raw audio
  file they need.
- Keeps Media Readiness and forwarding state more actionable for normal users.
- Keeps the device-agent diagnostics entity idle when the RTSP bridge is merely
  ready with no active clients, media session, Ring Call or Home Call.

### Upgrade Notes

- Restart Home Assistant after updating.
- Hard-reload the browser or clear the Home Assistant app/WebView cache if a
  dashboard still shows old card behavior.
- If you use C300X display pages, update the native C300X device agent from
  Home Assistant so active display patches can be refreshed.

## v1.2.4 - 2026-06-20

### Fixed

- Updates the packaged native C300X device agent to `1.2.3`.
- Reduces repeated C300X display dashboard payload traffic with a revision
  check.
- Recycles stale display-event waiters instead of keeping blocked long-poll
  connections around.
- Fixes dashboard configuration flow layout and per-entity display options.
- Keeps Media Readiness forwarding and media-user attributes consistent after
  refreshes.

### Upgrade Notes

- Restart Home Assistant after updating.
- Hard-reload the browser or clear the Home Assistant app/WebView cache if a
  dashboard still shows the old Lovelace card behavior.
- Update the native C300X device agent from Home Assistant.

## v1.2.2 - 2026-06-16

### Added

- Adds an optional local Home Call ringback tone in the bundled Home Call card
  while Home Assistant waits for the C300X to answer.

### Fixed

- Updates the packaged native C300X device agent to `1.2.2`.
- Bootstraps the local Home Assistant media-user files when no usable existing
  media identity is present, so Ring Call/Home Call media setup can recover on
  devices where `c300x@...` is not detected.
- Treats the Home Assistant media user as the required local media identity
  instead of relying on a detected native `c300x` user.

### Changed

- Refocuses the README on user-facing features and keeps technical setup
  details in the user guide.
- Clarifies in the user guide that Ring Calls can be answered from Home
  Assistant only when **Forwarding** is set to **Home Assistant**.
- Clarifies that the bundled media card uses the selected camera entity and
  media-state attributes, so localized or renamed state entities do not need
  separate card configuration.

### Upgrade Notes

- Restart Home Assistant after updating.
- Update the native C300X device agent from Home Assistant so the updated local
  media-user setup is installed on the C300X.

## v1.2.1 - 2026-06-15

### Fixed

- Updates the packaged native C300X device agent to `1.2.1`.
- Corrects the advertised Home Assistant minimum version to `2025.5.0`.
- Validates both the supported minimum Home Assistant version and the current
  Home Assistant development pin in CI.
- Improves user-facing setup and repair wording around local media setup.
- Keeps the Home Assistant media user on the local C300X route only, so the
  original smartphone forwarding route is not modified by the dedicated Home
  Assistant media user.

### Upgrade Notes

- Restart Home Assistant after updating.
- Update the native C300X device agent from Home Assistant so the updated local
  media-user routing behavior is installed on the C300X.

## v1.2.0 - 2026-06-13

### Changed

- Updates the packaged native C300X device agent to `1.2.0`.
- Uses one shared media-state model for on-demand camera video, Ring Calls,
  Home Call and external media. This makes the doorstation card, camera entity
  and media services agree on whether a call can be answered, streamed, stopped
  or captured.
- Adds configurable audio gain for live doorstation audio and Ring Call
  captures in the integration options.
- Adds a local microphone mute control to the bundled media card. New calls
  still start with the microphone enabled; the button only mutes the current
  browser microphone track.
- Keeps Ring Call capture analysis files on stable overwritten paths below
  `/config/c300x/` and ties local transcription/phrase-match decisions to a
  fresh capture id before optional unlock automation can run.
- Keeps bundled doorstation and Home Call cards on the same camera-derived
  media state, so localized or renamed Doorbell/Home Call state entities no
  longer have to be selected manually for normal setups.
- Improves the detailed device-agent diagnostics entity with a readable
  `status`, the reason for the latest change and the source that updated it.
- Adds media safety handling for sustained high device CPU load so Home
  Assistant can close local media sessions and raise a repair issue instead of
  keeping a stuck stream alive.

### Fixed

- Reduces unnecessary Home Assistant state writes by ignoring unchanged
  device-agent diagnostic push payloads.
- Keeps Ring Call capture and announcement playback from timing out after the
  device agent already reports that audio is ready.
- Blocks Ring Call capture with a clear busy state when the same Ring Call media
  path is already used by the doorstation card, another browser or another RTSP
  client.
- Improves Ring Call talkback keepalive reliability during capture and
  announcement playback.
- Keeps Ring Call preview, answer and hang-up handling aligned with the current
  native agent while preserving the public services and Lovelace card type.
- Resets stale Ring Call media state after close events so the card does not
  stay on **Hang Up** after the call has ended.
- Hardens device-side media-user setup so failed setup steps are reported
  cleanly instead of leaving a silently partial state.
### Upgrade Notes

- Restart Home Assistant after updating.
- Update the native C300X device agent from Home Assistant before testing media
  features so the packaged 1.2.0 agent and bundle metadata are installed.
- Hard-reload the browser or Home Assistant mobile app WebView if a dashboard
  still uses an old cached Lovelace card.

## v1.1.0 - 2026-06-11

### Added

- Adds the tested dedicated media-user forwarding mode for local Ring Call
  handling from Home Assistant.
- Adds HA-side Ring Call capture diagnostics. MP4 clips default to
  `/media/c300x/`, while retained WAV/JPEG capture files default to
  `/config/c300x/`.
- Adds local Wyoming Whisper transcription for the newest retained Ring Call raw
  WAV without requiring image analysis or cloud AI.
- Adds an optional strict phrase-match evaluation service that can unlock the
  configured C300X door only when explicitly requested with `unlock_on_match`.

### Changed

- Updates the packaged native C300X device agent to `1.1.0`.
- Reduces Ring Call capture audio distortion risk by removing dynamic
  normalization and keeping only moderate gain plus limiting for the MP4 audio
  track. The raw WAV remains unfiltered for Whisper.
- Splits detailed device-agent runtime diagnostics into a disabled-by-default
  diagnostic entity. The normal device-agent status entity now stays compact,
  and diagnostic push events are subscribed only when that entity is enabled.
- Improves doorstation card ICE handling for non-local frontend access.
- Normalizes smartphone forwarding state handling around the new three-state
  select entity and removes obsolete forwarding switch leftovers.

### Fixed

- Hardens event-registration repair sync so a repair issue update cannot break
  device-agent event subscription setup.

### Upgrade Notes

- Restart Home Assistant after updating so the new services are registered.
- Update the native C300X device agent from Home Assistant so the new media
  user setup, display labels and capture APIs are installed.
- Ring Call MP4 captures, retained WAV files and local analysis JSON are local
  runtime artifacts and must stay outside the repository.

## v1.0.2 - 2026-06-08

### Fixed

- Prominently addresses the `C300X RTSP bridge did not become ready` failure
  reported in issue #12: active firewall patches now also initialize the live
  IPv4/IPv6 firewall rules immediately, without requiring a C300X reboot.
- Fixes the managed C300X firewall patch so reboot-persistent IPv4 and IPv6
  rules open the API, RTSP and talkback RTP ports required by the local media
  workflows.
- Refreshes already active firewall patches during native-agent updates when the
  packaged firewall patch source changes.
- Detects incomplete display core media-close hooks as a partial patch state
  instead of reporting them as cleanly patched.

### Changed

- Updates the packaged native C300X device agent to `1.0.2`.

### Upgrade Notes

- After updating, install/update the native device agent from Home Assistant so
  the updated firewall helper and agent binary are copied to the C300X.
- If RTSP/talkback ports stay closed after a C300X reboot, re-apply the active
  firewall patch once from the integration repair/configuration flow.

## v1.0.1 - 2026-06-07

### Fixed

- Fixes bundled Lovelace card loading in Home Assistant's Add to dashboard / By
  card picker. The picker metadata is now loaded separately from the actual card
  module and frontend cache busting is based on file content.

### Notes

- The native C300X device agent is unchanged from `1.0.0`; this is a Home
  Assistant frontend/repair hotfix.
- After updating, restart Home Assistant and hard-reload the browser or mobile
  frontend WebView so the old Lovelace card module is not reused from frontend cache.

## v1.0.0 - 2026-06-07

### Added

- Adds the three local media workflows: on-demand camera, real doorbell Ring
  Call answer/hang-up with video, device audio and talkback, and audio-only Home
  Call.
- Adds the dedicated Home Assistant media-user flow so video, Ring Call and Home
  Call can use a separate `homeassistant` device-side identity when available.
- Bundles Lovelace cards for the doorstation and Home Call workflows with
  visual editor support and multi-device entity matching.
- Shows the reported C300X device software version in the Home Assistant device
  information.
- Adds documentation examples for mobile door-call notifications, Android
  high-priority/alarm-stream delivery and iOS critical alerts.

### Changed

- Updates the native C300X device agent to `1.0.0`.
- Consolidates redundant diagnostic entities into compact status attributes.
- Keeps the bundled Lovelace card as the supported dashboard control for
  on-demand/Ring Call and Home Call workflows.

### Breaking Changes

- Several previously separate entities were removed or moved into attributes to
  reduce entity noise. This affects doorbell-video availability, latest
  message/memo metadata, agent connection diagnostics, agent write counters,
  agent info and Display patch status.
- Technical camera attributes such as raw bridge dumps, stream paths, recorder
  paths and internal media ports are no longer exposed as public camera
  attributes.
- Dashboards and automations that used the removed entities must be updated to
  use the remaining status entities, camera attributes or the bundled Lovelace
  cards.

### Upgrade Notes

- Restart the C300X after installing or updating the `1.0.0` native agent so no
  old media or display-bridge process keeps running.
- Restart Home Assistant after updating the integration so the bundled frontend
  card and the new entity model are loaded cleanly.
- If media entities or agent capabilities stay inconsistent after the upgrade,
  use `Remove device agent`, remove the integration entry, then reinstall the
  integration and native agent cleanly.
- Microphone talkback requires a secure Home Assistant frontend such as HTTPS or
  Home Assistant Cloud. Without browser microphone access, the cards try to
  start receive-only audio where supported.
- For separate rooting or SSH-enablement workflows, select device software
  target `1.7.19`; this integration is validated against the `1.7.x` device
  software family.

### Notes

- The bundled Lovelace cards are the supported dashboard UI for on-demand video,
  Ring Call answer/hang-up and Home Call.

## v0.7.0 - 2026-06-05

### Added

- Adds the native local Home Call path with Home Assistant services to start
  and stop calls.
- Adds explicit doorbell video stop controls for dashboards and mobile
  notification call-end actions.
- Adds the separate native doorbell ring media mode used by real ring-call
  sessions.
- Bundles the Lovelace doorstation/Home Call card with the integration and
  loads it automatically through Home Assistant's frontend module registry.

### Changed

- Updates the native C300X device agent to `0.7.0`.
- Keeps doorbell audio requested for media sessions while preventing a missing
  or slow audio track from delaying the first video frames.

### Fixed

- Corrects Home Call stop while still ringing to match local media call handling.
- Clears stale doorbell media state on closed media windows and TTL fallback.
- Keeps the Home Assistant video availability state focused on HA-usable video
  instead of any unrelated external media session.

## v0.6.1 - 2026-06-05

### Fixed

- Requests door-station audio whenever the browser media session can receive
  audio, while keeping microphone talkback capability separate.
- Buffers early camera connection candidates until the media session has a
  remote description, avoiding noisy `addIceCandidate` race warnings without
  dropping browser candidates.

### Notes

- The native C300X device agent is unchanged from `0.6.0`; this is a Home
  Assistant integration hotfix.

## v0.6.0 - 2026-06-05

### Changed

- Updates the native C300X device agent to `0.6.0`.
- Adds a brand-new local media doorbell streaming path for the on-demand live
  view.
- Opens the Home Assistant camera as video-only by default so browsers can
  autoplay the live view. Interactive media sessions can still request audio
  and talkback.

### Fixed

- Camera start recovers cleanly after failed or interrupted media sessions.
- Repeated camera starts no longer trip over stale native-agent media state.

## v0.5.1 - 2026-06-04

### Changed

- Fixes Home Assistant 2026.6 thread-safety warnings from doorbell video TTL
  callbacks.
- Buffers early camera connection candidates until the media session has a remote
  description, avoiding noisy `addIceCandidate` race warnings.
- Gives Alarmo arm-mode buttons on the C300X display immediate visual feedback:
  yellow while checking/sending, green when accepted, and red when blocked or
  rejected.

### Notes

- Includes the full `0.5.0` feature set: callback URL override, French
  localization, event replay cleanup, and doorbell video recovery improvements.
- The native C300X device agent is unchanged from `0.5.0`; this is a Home
  Assistant integration hotfix.

## v0.5.0 - 2026-06-03

### Update note

- During an update, handle the **device agent update** Repair first. Other
  C300X Repairs can appear temporarily while Home Assistant and the device
  agent are not on the same bundle yet; ignore those until the agent update
  Repair has completed and the integration has reloaded.

### Added

- Dedicated local callback base URL override for reverse-proxy and HTTPS
  frontend setups where the C300X agent must call Home Assistant over local
  HTTP.
- French Home Assistant translations and French C300X display labels.

### Changed

- Replayed event snapshots no longer re-trigger doorbell notifications after a
  Home Assistant restart.
- Doorbell video activation recovers automatically when a device display or app
  video-close callback is missed.
- Callback setup now rejects unsuitable targets such as HTTPS, `.local`,
  loopback, link-local and malformed port URLs before they break device events
  or display actions.

## v0.4.0 - 2026-06-02

### Added

- Configurable local media identity settings for the C300X media path.
- Talkback state reporting for Home Assistant, including HTTPS
  requirement, requested/active state, and last local error.
- Optional local Home Assistant frontend HTTPS helper for browser microphone
  testing; the native C300X agent itself remains HTTP-only on the local LAN.

### Changed

- Doorbell audio handling now distinguishes door-station audio playback
  from browser microphone talkback direction.
- Legal notes explicitly document codec-binary and codec-patent boundaries.

## v0.3.3 - 2026-06-02

### Added

- Home Assistant Repairs can update a mismatched native C300X agent through the
  maintenance API when the installed agent supports self-update.
- First-install and fallback repair flows can still install the packaged agent
  over SSH when no self-update-capable agent is available.
- Native MQTT bridge support mirrors the legacy C300X topics while keeping the
  broker settings in the agent configuration.
- Guarded legacy MQTT controls can disable the old `TcpDump2Mqtt` autostart
  path without rewriting unrelated media startup files.
- Agent diagnostics expose safe runtime health details such as write counters,
  wake reason, open file descriptors, video state, and media startup marker
  state.

### Changed

- Device-agent bundles use deterministic file hashes so unchanged payloads,
  scripts, display files and firewall patches are skipped instead of rewritten.
- Update and maintenance paths refresh only patches that are already active.
- The doorbell camera path stays on the local media on-demand media path and
  remains independent from the legacy MQTT runtime.
- Native-agent runtime buffers and MQTT status handling are sized for the C300X
  environment, and the ARMHF stack budget is enforced in CI.

### Security and Privacy

- Maintenance actions stay token-protected and explicit.
- SSH credentials are used only for bootstrap/fallback install flows and are not
  stored.
- Diagnostics avoid token values, broker passwords, private callback URLs and
  user-specific device details.
- Repository hygiene checks continue to reject vendor/APK payloads, copied
  stock QML pages, foreign runtime directories, and third-party controller code.

## v0.2.0 - 2026-05-31

Initial public release candidate for the native BTicino Classe 300X / C300X
Home Assistant integration.

### Added

- Home Assistant custom integration with config flow, options flow,
  translations, diagnostics, services, and capability-gated entities.
- Native C device agent with authenticated local API, push callbacks, event
  subscriptions, optional mDNS bootstrap discovery, and explicit maintenance
  controls.
- Doorbell camera support through Home Assistant camera handling.
- Door unlock, stair light, ringer mute, smartphone forwarding, answering
  machine, video-message, text-memo, and voice-memo surfaces where supported by
  the installed agent.
- Optional C300X display integration with project-owned Alarmo and Home
  Assistant dashboard pages.
- Guarded display, firewall, and IPv6 firewall maintenance flows with status
  reporting and explicit user control.

### Security and Privacy

- Local-first, push-based architecture without a polling controller or Node.js
  runtime on the device.
- Separate API and maintenance tokens, with bootstrap `noAuth` intended only for
  initial setup.
- Diagnostics avoid token values and private callback details.
- Repository hygiene checks reject vendor/APK payloads, copied stock QML
  pages, foreign runtime directories, obvious private values, and third-party
  controller references in runtime code.
- SSH installer dependency intentionally pinned to `paramiko==3.5.1` for legacy
  C300X `ssh-rsa` compatibility.

### Notes

- The C300X must already be rooted or SSH-enabled before the native agent can be
  installed.
- Device patching/rooting is intentionally outside this repository.
- The project includes trademark, attribution, and third-party-code hygiene
  documentation.
- Thanks to SlyOldFox for the public C300X groundwork and original community
  controller work.
- Thanks to Niels Faber for building and maintaining Alarmo for Home Assistant.
