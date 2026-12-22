# Classe 300X: Smart Home Panel Guide

**Part of step 3:** [3. Station display](3-display.md) | **Smart Home panel guide** |
[Smart Home panel reference](panel-entities.md)

This guide shows how to use the Smart Home panel on the monitor and how to
set it up, step by step. For every option, page card and entity type, see the
[Smart Home panel reference](panel-entities.md).

The Smart Home panel is a full-screen touch app on the monitor. Home
Assistant loads it into the station's memory when needed and draws its
pages; nothing is written to the station. It needs the display mode **Smart Home
panel (app, recommended)** under **Configure > Display > Display mode**,
which is the default where the station supports it. On firmware `3.0.6` the
panel is not yet tested on a device.

<table>
  <tr>
    <td align="center"><strong>A room page</strong><br><img src="../images/readme/panel-room-en.webp" alt="Smart Home panel, Living room page: lamps with brightness sliders, a blind with up, stop and down, a thermostat with minus and plus, a TV speaker with playback keys, humidity, a door contact and a fan switch, with the weather, the edit pencil and the page bar" width="400"></td>
    <td align="center"><strong>Favourites</strong><br><img src="../images/readme/panel-favorites-en.webp" alt="Smart Home panel, Favourites page: light with brightness, blinds, thermostat, lock, garden lights, speaker, power and alarm tiles, the weather and the page bar" width="400"></td>
  </tr>
</table>

## Open and Close the Panel

Open the panel in one of these ways:

- Tap **Home Assistant** on the monitor's home page. **Alarm** on the home
  page opens the panel's Alarm page, if it is visible and has an alarm.
- Press **Open Smart Home on display** on the station's device page in Home
  Assistant, for example from an automation
  ([Open the display](3-display.md#open-the-display-from-home-assistant)).
- Send a message with `wake: true`, or to the **Smart Home message** entity:
  a closed panel opens and shows the message
  ([Messages](panel-entities.md#messages-from-home-assistant)).

The panel closes when:

- you tap the round back arrow at the top left on a page (in a detail view
  the arrow first returns to the page);
- nobody touches it for the time set under **Close Smart Home after
  inactivity** (1 minute by default). The screen dims 5 seconds before;
  one tap keeps it on and does not operate the control under your finger.
  **Never** keeps the panel and the screen on;
- someone rings. A door call always takes priority;
- the Smart Home settings are saved in Home Assistant. Open the panel again
  to see the new pages and settings.

## Find Your Way

- **Header:** the page name, the edit pencil (while wall editing is
  allowed), the microphone for Assist (when available), the weather or
  outdoor temperature and the clock. Tap the weather to open its details
  ([Weather and agenda](panel-entities.md#weather-and-agenda)).
- **Page bar:** one tab per page at the bottom. Tap a tab to open its page.
  With more tabs than fit, drag the bar sideways.
- **Swipe:** swipe sideways across a page to open the previous or next page.
  When a page holds more tiles than fit, a swipe below the header turns to its
  next tiles instead; swipe across the header to change pages
  ([details](panel-entities.md#move-between-pages)).
- **Visitors:** swipe up or down through the visits.

The panel's own words are English, or German when Home Assistant uses German.
Entity names and states come from Home Assistant.

## Use Tiles

Each tile shows one Home Assistant entity. By default:

| On the tile | Does |
| --- | --- |
| Tap the tile | Opens the entity's details. |
| Tap the icon | Switches the entity on or off, where it can be switched. |
| Controls on the tile | Brightness slider, blind keys, thermostat minus and plus, playback keys and similar act directly. |
| Hold, double tap | Nothing, until you assign an action. |

You can change all six gestures (tap, hold and double tap, on the tile and
on its icon) per tile, for example to open a page, run a script or start
Assist ([Set up tiles](#set-up-tiles-in-home-assistant)).

**Details:** the details show the entity's controls next to its state.
Tap a value button to type an exact number on the keypad.

- **Lights:** drag around the colour wheel for the hue, toward the centre for
  white. Brightness and white temperature follow your finger
  ([light controls](panel-entities.md#entity-types)).
- **Climate, blinds, valves, fans, media players:** dials, sliders and
  buttons send their value when you let go.
- **Sensors:** the details show the current value and the hours set under
  **History in hours** in the tile's **Trend graph** feature, 24 by
  default. If scripts are assigned to the tile, **Scripts** switches to
  them and **History** back.
- **Calendars:** **Add event** creates an event; **Agenda** returns to the
  list.
- **Persons and device trackers:** the current position on a map
  ([Maps](#maps)).
- **Timer lists:** see [Timer lists](panel-entities.md#timer-lists).

What each entity type offers: [Entity types](panel-entities.md#entity-types).

## Locks and Alarms

<img src="../images/readme/panel-lock-en.webp" alt="Smart Home panel, lock detail for the Werkstatttor: the state Locked on the left and the Unlock and Open door buttons on the right" width="400">

A lock or alarm can be operated only after you grant it under
**Configure > Display > Smart Home > Locks and alarms with controls**.
Without that grant its details say **Read only**.

1. Tap the lock or alarm tile. The Alarm page opens its alarm directly.
2. Tap the action, for example **Unlock**, **Open door** or **Away**.
3. If the entity needs a code, type it on the keypad; otherwise the panel
   asks you to confirm the action.
4. Tap the action again to send it, or **Cancel**.

Home Assistant checks the code; the panel does not keep it. With **Alarmo
features** on, the Alarm page also shows open sensors and whether each mode
is ready, and offers **No exit delay** and **Bypass open**. Hiding a page does
not restrict access.

## Cameras, Visitors and Talk

1. Open **TV and cameras** or tap a camera tile on any page. The camera page
   shows four cameras at a time; use the arrows for more.
2. Tap a camera for its live view. Swipe sideways or use the arrows at the
   sides to see the next picture on the page; the title shows its position,
   for example `2 / 3`.
3. Tap the picture for full screen; tap again for the controls.
4. If the video has sound, tap the speaker for the volume slider. Drag it;
   let go at the bottom to mute. Home Assistant remembers the volume for this
   monitor ([Video and sound](panel-entities.md#video-and-sound)).
5. Tap the back arrow to return.

**Talk:** a camera of a C3X2 entrance from the separate `bticino_c3x2`
integration, set up for this monitor, shows a microphone key in its live
view when the entrance offers two-way audio. Tap it to talk to the
entrance: the key lights up and **Microphone on** shows. Tap again to
stop; the microphone closes by itself after 20 seconds. Other cameras,
including the station's own camera, have no Talk key.

**Visitors:** the visitor page lists recent visits with their photos. Tap
a visit to enlarge it, use the arrows or swipe for the next one, and tap
the play button to play a saved recording. Choose which visits appear under
**Configure > Display > Smart Home > Visitor history**.

## Maps

<img src="../images/readme/panel-map-en.webp" alt="Smart Home panel, map detail of the person Alex on the location grid, with zoom, Fit and arrow buttons on the right" width="400">

Tap a person or device tracker tile to see its position. A map page card
can show several entities and their trails.

- Drag the map to move it, or use the arrow buttons.
- **+** and **-** zoom in and out; **Fit** shows all entities again.
- Without map tiles the map draws a location grid. To show streets, turn
  on **Online street maps** or use your own tiles
  ([Maps and locations](panel-entities.md#maps-and-locations),
  [privacy](../../PRIVACY.md#online-street-maps)).

## Page Cards

<img src="../images/readme/panel-grid-card-en.webp" alt="Smart Home panel, Overview page drawn as a grid page card: a clock, a humidity gauge, power, outdoor temperature and air quality values and a Sofa lamp button, with arrows and 1 / 2 for the second page" width="400">

A page card shows a whole page as one view instead of tiles, for example a
clock, a calendar month, a map, gauges, graphs or a grid of values.

- Tap an entity in a page card to run its tile's tap action, or open its
  details.
- A card with several pages shows arrows and `1 / 2`; swipe below the header
  or use the arrows.
- In a **Date** card, tap the month to return to today.

All cards and their options: [Page cards](panel-entities.md#page-cards).

## Assist and Messages

**Assist:** tap the microphone in the header and speak when the listening
indicator appears. The panel shows the recognised words and the answer.
Tap the banner to cancel
([Talk to Assist](panel-entities.md#talk-to-assist)). The key appears only
when the station's Assist satellite is set up and **Assist in Smart Home**
is on.

**Messages:** an automation can show one short line at the top of the panel
for 12 seconds, for example "Parcel at the door":

```yaml
action: bticino_c300x.panel_message
target:
  entity_id: notify.monitor_smart_home_message  # your monitor's Smart Home message entity
data:
  message: Parcel at the door
  wake: true
```

Limits and the notify entity: [Messages](panel-entities.md#messages-from-home-assistant).

## Set Up the Panel in Home Assistant

All settings are in one form: **Configure > Display > Smart Home**. Nothing is
saved until you submit it.

1. Open **Configure > Display > Display mode** and choose **Smart Home panel
   (app, recommended)** if it is not selected.
2. Open **Configure > Display > Smart Home**.
3. Expand **Favorites** and pick a few entities. Expand **Lighting**,
   **Shades**, **Climate** and **More** in the same way.
4. To add a room, choose areas under **Add room**. Under **Pages on the
   display**, choose **Add** for a standard page or type a name for your own
   page; drag the handles to change the order.
5. Expand **Header and display** and choose the weather entity, the time
   under **Close Smart Home after inactivity**, **Assist in Smart Home** and
   **Online street maps**.
6. Under **Locks and alarms with controls**, choose the locks and alarms
   that may be operated from the monitor.
7. Submit. Open the panel on the monitor to check it.

Arrange pages in detail: [Arrange pages](panel-entities.md#arrange-pages-in-home-assistant).

### Set Up Tiles in Home Assistant

1. In **Configure > Display > Smart Home**, expand a page and select the
   pencil next to a tile.
2. Change the name, icon, colour, features, gestures, visibility or size.
3. Select **Apply**, then submit the form.

A tile's settings apply on every page that shows the entity.

- **Run a script from a tile:** expand **Tile scripts**, choose the tile,
  a label and a script without required fields, and submit. The script then
  appears as a button in the tile's details and can be chosen as a gesture.
- **Copy tiles from a dashboard:** expand **Import dashboard tiles**, choose
  the dashboard and submit; this saves the form. Pick the cards to copy and
  submit. The **Smart Home** form opens again with the imported tile
  settings: submit it once more to save them. Add the entities to a page
  separately.

Every field and the import rules: [Edit tiles in Home Assistant](panel-entities.md#edit-tiles-in-home-assistant).

## Edit on the Monitor

<table>
  <tr>
    <td align="center"><strong>Wall editor</strong><br><img src="../images/readme/panel-editor-en.webp" alt="Smart Home panel wall editor on the Living room page: tiles with remove buttons, the page pencil, add and display buttons at the top, and the page tabs with add and remove page buttons at the bottom" width="400"></td>
    <td align="center"><strong>Tile settings</strong><br><img src="../images/readme/panel-editor-tile-en.webp" alt="Smart Home panel wall editor, settings of the Sofa lamp tile: Content, Interactions, Features, Visibility, Layout, Remove from page, Move to page and Copy to page, with a preview of the tile" width="400"></td>
  </tr>
</table>

The wall editor changes the same settings as the form. **Allow editing on
the wall display** is on by default; while it is on, anyone at the monitor
can add Home Assistant entities and operate them.

1. Tap the pencil in the header.
2. To add tiles, tap the **+** at the top and choose **By entity** (search or
   browse by area) or **By card** (a control or a page card, a
   **Shortcut** or a **Heading**).
3. Tap a tile for its settings: **Content**, **Interactions** (the six
   gestures), **Features**, **Visibility**, **Layout**, **Remove from page**,
   **Move to page** and **Copy to page**. Drag a tile to move it.
4. Tap the pencil at the top for the page's name, icon and layout; the gear
   for the header and the time until the panel closes.
5. Use the **+** at the bottom for a new page: your own page, a room page
   from an area, a page card or a standard page. The bin at the bottom
   removes the page.
6. Tap **Save**, then **Save for all users**. The circular arrow next to
   **Save** undoes the last step.

If the settings changed in Home Assistant while you were editing, saving shows
**Conflict. Reopen editor.** Close the editor, open it again and repeat your
change. To keep the layout and remove the pencil, turn off **Allow editing on
the wall display**.

More about adding entities and page cards: [Edit on the monitor](panel-entities.md#edit-on-the-monitor).

## Limits

- The panel shows its own pages. It does not show web pages, Home Assistant
  dashboards or custom Lovelace cards. For a live dashboard, use
  [Renderer mode](3-display.md#home-assistant-dashboard).
- The touch screen reports one finger: no pinch zoom.
- Anyone at the monitor can see what the panel shows and use every tile on
  it. Grant locks and alarms only where that is wanted.
- If the connection to Home Assistant drops, the panel shows an offline
  banner and its controls stay off until it reconnects
  ([When the connection drops](panel-entities.md#when-the-connection-drops)).

## If Something Does Not Work

- **Home Assistant** on the monitor does nothing or the panel does not
  open: check that the display mode is **Smart Home panel (app,
  recommended)**, then see
  [Troubleshooting](4-troubleshooting.md#events-or-display-pages-do-not-reach-home-assistant).
- A lock or alarm shows **Read only**: grant it under **Locks and alarms
  with controls**.
- No microphone in the header: see
  [Troubleshooting](4-troubleshooting.md).

**Back to [3. Station display](3-display.md)**
