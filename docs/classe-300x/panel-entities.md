# Classe 300X: Smart Home panel

This is the reference. For step-by-step use and setup, see the
[Smart Home panel guide](smart-home-panel.md).

The Smart Home panel opens from the monitor's **Home Assistant** button.
It has its own pages and does not require the dashboard renderer.
**Smart Home panel (app)** is the recommended display mode and the default
wherever it is available. Change it under **Configure → Display → Display mode**.

<table>
  <tr>
    <td align="center"><strong>Favourites</strong><br><img src="../images/readme/panel-favorites-en.webp" alt="Smart Home panel, Favourites page with eight tiles, the weather, the edit pencil and the page bar" width="400"></td>
    <td align="center"><strong>Lights</strong><br><img src="../images/readme/panel-lights-en.webp" alt="Smart Home panel, Lights page: four lights with switch, brightness slider and colour or white tone" width="400"></td>
  </tr>
  <tr>
    <td align="center"><strong>Light with colour wheel</strong><br><img src="../images/readme/panel-light-detail-en.webp" alt="Smart Home panel, light detail: colour wheel, brightness slider and colour presets" width="400"></td>
    <td align="center"><strong>Alarm</strong><br><img src="../images/readme/panel-alarm-en.webp" alt="Smart Home panel, Alarm page: the alarm system disarmed, with Home and Away buttons" width="400"></td>
  </tr>
</table>
To return to the [built-in display pages](3-display.md), select **Display pages (QML, Legacy)**.

Under **Display → Smart Home**, expand **TV and cameras**
to see the current cameras and change their order. If the page is missing,
choose **Add → TV and cameras**. Standard pages, including Favorites, hold up to 16 entities.
The camera page shows four at a time. Use the arrows to see the next group.

Edit individual tiles on the monitor or in Home Assistant under **Display →
Smart Home**: expand a page and select the pencil next to a tile. Both edit
the same settings: an entity on several pages has one set of tile settings.

The panel uses its own colors to match the selected monitor background.
No wallpaper image is transferred to Home Assistant.

## Edit on the monitor

1. In the integration options, open **Display → Smart Home**.
   Choose a few favorites or select **All visits** or **Missed visits only** under **Visitor history**.
2. Under **Display → Smart Home**, leave **Allow editing on the wall display** enabled (the default).
   Save, then reopen Smart Home on the monitor.
3. Tap the pencil at the top of a page and use the **top +**. Choose how
   to add:
   - **By entity** searches by name or ID, lists all eligible entities or
     opens an area, including **Unassigned**. After you pick an entity,
     **Select more** adds others to the selection. **Add to page** places
     them as tiles; a suggested page card, such as **Gauge** or **Map**,
     puts the selection on a new page instead.
   - **By card** lists the controls with an entity to choose, such as
     **Light** or **Thermostat**, and the page cards. Pick a control to see
     matching entities. **New page** keeps the current page as it is;
     **Use this page** turns an empty custom page into the chosen page card.
     On a tile page, **Shortcut** adds an entity and opens its tap and hold
     actions at once. **Heading** creates a Markdown page card with a
     single heading.

   The list depends on the page and excludes entities already on it. A
   page card offers only entities it can draw, for example only numeric
   values for a gauge or entities with a position for a map. Use
   Favorites for the widest selection. The search skips hidden entities,
   password fields, diagnostics and configuration entities, except for
   visible restart buttons. In a menu with more choices than fit, drag left
   or up for more and right or down to go back; the next choices follow your
   finger, and letting go before a quarter of the width keeps the current
   ones. Flick the entity list to scroll it; touch the moving list to stop it
   before you choose an entry.
   When a page card needs an entity, removing its last one asks whether to
   remove the whole page; cancel to keep it.
4. Use the **bottom + → New page card** to create a page. For example, choose
   **Gauge** and select a temperature sensor, or choose **Clock** without an entity.
   Tap the page pencil to change the name or layout. **Card and area** contains
   settings for the selected layout.
5. Tap **Save** and confirm. To keep the layout but remove the pencil, disable
   **Allow editing on the wall display** in Home Assistant and reopen the panel.

**Anyone at the monitor can add and operate entities while editing is enabled.**
Set up **Alarmo features** under **Smart Home → Alarm**.
The alarm view lists up to 64 open or bypassed sensors. Swipe up or down
through the list.
Grant lock and alarm controls separately under **Smart Home → Locks and alarms
with controls**. Hiding a page
is not an access restriction.

## Page cards

A page card fills the page with one view of its entities instead of
tiles. Home Assistant draws the view and sends it to the panel as a
picture; the panel handles the taps. Set a page card's options under
**Card and area** on the monitor, or with **Edit card settings** in the
page's layout under **Display → Smart Home**.

A tap on an entity in a page card runs the tap action set for its tile,
for example a toggle or a jump to another page; **No action** ignores the
tap. Without a tap action, the tap opens the entity's details.

For **Activity**, **History graph**, **Statistic** and **Statistics
graph**, **History in hours** sets the span: 1 to 24 hours, 6 by default
for Activity and History graph, 24 for the statistics cards. The **Map** card is described under
[Maps and locations](#maps-and-locations).

- **Active alerts** lists, in red, only the page's entities that are on,
  active, triggered, notifying or report a problem, by default six per
  page; without one it shows **No alerts**.
- **Activity** lists the recorded state changes of the page's entities,
  newest first, each with its time, name and new state. Text entities and
  password fields are left out.
- **Area** shows how many of the page's entities are available, how many
  lights are on and how many covers and valves are open, with the entities
  below, by default in two columns. **Show power switches** adds a switch to the
  chosen lights, switches, fans, input booleans and humidifiers; anyone at
  the monitor can use it.
- **Clock** shows Home Assistant's local time or a chosen time zone; on
  the monitor, **Time zone** searches by city. A digital clock offers 12 or
  24 hours and can hide the date. An analog clock offers numbers or Roman
  numerals, tick spacing and a hidden border. **Show seconds** redraws the
  visible clock every second. In the Home Assistant form, switching
  **Analog clock** on or off shows the options of the new style before
  the page is saved.
- **Conditional** shows its page only while its condition holds; the
  page leaves the tab bar otherwise and returns without a new session.
  Test the chosen entity for raw states (separate several with commas),
  for **Above** and **Below** a number or the value of another entity on
  the page, and add up to 16 conditions in total on other entities. By
  default all conditions must match; **Match any condition** shows the
  page when one does. An unknown or unavailable entity fails its test.
  If every page's condition fails, the first page stays reachable for
  editing. **Show as** draws the entities as a list, glance, gauges, grid
  or stack.
- **Date** shows the month with today highlighted. Use the arrows or
  swipe to change the month; tap the month to return to today.

  Clock and Date pages hold no tiles and no area. Remove them before you
  switch a page to one of these cards; an area page switched in the page
  layout keeps only the tiles you pinned. On the monitor, open the card's
  options from its **Settings** row.
- **Distribution** draws a ring with each entity's share of the total and
  lists each entity with its value and share; the middle shows the total.
  All entities need a numeric state in the same unit: different units show
  **Check units**, a missing number **No data**.
- **Energy balance** draws the same ring and list, but the middle shows the
  **Balance**: the sum of the readings with their signs.
- **Entities** lists the page's entities with name and shown value, by
  default six per page.
- **Entity filter** shows only the pinned entities that pass the same
  tests as a conditional page, each on its own state, and says when none
  match.

  Each rule of a conditional page or an Entity filter can compare an
  attribute instead of the state with **Compare using**. **At least** and
  **At most** include their limit, while **Above** and **Below** exclude
  it. A conditional page can rely on its rules alone: leave its **Check
  entity** empty, which only the state and limit tests need. An Entity
  filter rule without an entity tests each pinned entity.
- **Grid**, **Horizontal stack** and **Vertical stack** show each pinned
  entity as a value, a button, a heading, a gauge or a history graph;
  choose this per entity in the page settings. The history span is 1 to
  24 hours for the whole page, 6 by default. A heading shows the entity's
  name and takes no tap. **Clock first** puts the current time in the
  first of the 16 places. In the wall editor, the page preview shows the
  arrangement the card is drawn in. Leave the columns and rows empty for
  the default arrangement.
- **History graph** draws the recorded history of the page's entities:
  numeric entities as lines on one scale, other entities as coloured bands
  of their states. Text entities are left out.
- **Markdown** shows plain text, headings and list lines. Write
  `{sensor.temperature}` for the shown value of an entity on the page or
  `{{ states('sensor.temperature') }}` for its raw state. These are
  literal substitutions; HTML and Jinja are not evaluated.
- **Picture elements** shows an image entity, chosen as **Background
  image**, with a label for each pinned entity: its name and shown value.
  **Label positions** places each label in percent of the image width and
  height; labels without a position fill rows of four. Without the
  image the card shows **Missing image**.
- **Picture glance** shows an image entity with up to four live values at
  a time along its lower edge. Tap a value for its assigned action.
- **Statistic** shows one value per entity over the last 1 to 24
  completed hours from the Recorder statistics. **Hourly values** chooses
  **Mean** (the average of the hourly means, the default), **Minimum**,
  **Maximum** or **Change** (the change of a cumulative total). A change
  needs the totals at both ends of the span; otherwise the value stays
  blank.
- **Statistics graph** draws the last 1 to 24 completed hours as lines, or
  as grouped bars with **Bar chart**. Under **Hourly values**,
  **Automatic** uses the means or the cumulative totals; you can also
  choose **Minimum**, **Maximum**, **Mean**, **Sum** (the cumulative total)
  or **Change** from one hour to the next. A change needs the totals of
  both hours.
- **Gauge** draws each entity as a gauge. Set a **Unit**, a **Base color**
  and **Color bands**; a band label replaces the reading. In a grid or
  stack, a gauge uses the range and thresholds of its tile.
- **Glance** shows up to four entities per row with symbol, name and
  state. **Show name**, **Show icon** and **Show state** switch these
  parts off for the whole page; one stays visible. With fewer than four
  entities the row fills the width.

## Move between pages

Drag the bottom bar to reveal more tabs. Drag across several tabs or flick
to coast. Touch the bar to stop it. Tap a tab to open it.

Swipe sideways to open the previous or next page. On a page with more
cards than fit, or on a card with several pages, a swipe below the header
turns its cards or pages instead; swipe across the header to change pages.
While you drag, the next cards follow your finger. In views that load on
demand, such as a camera, a forecast, an agenda or the energy views, the
panel first shows the name or page number of the next view; dragging
alone starts no video. Let go before a quarter of the width to stay.

On the visitor page, swipe up for older visits or down for newer ones.
Flick to keep scrolling through the photos. Touch the list to stop it.

## Tile interactions

In the wall editor, select a tile and open **Interactions**. Choose what a tap,
a long press or a double tap does on the tile or its icon. You can open a page,
start Assist when available, or choose a supported action such as closing a
shade or pausing playback.

## Edit tiles in Home Assistant

Under **Display → Smart Home**, expand a page and select the pencil next to a
tile. Its settings open in the page row: name, icon, color, state content and
time format, the six gestures, features, minimum and maximum, colors,
favorite values, visibility, width, height and code overrides. They are the
settings the wall editor shows, and a change in one place appears in the
other. An entity on several pages has one set of settings. **Apply** keeps
the change in the form, **Reset** returns to the automatic tile and
**Cancel** discards the change. Nothing is saved before you submit the form;
then it is saved at once.

**Hide name**, **Hide icon** and **Hide state** work independently; keep
at least one visible unless the tile shows a camera or image. A hidden icon
takes no tap. **Displayed unit** changes only the label of a sensor or
gauge reading; the details keep the original value.

**Gauge** under **Features** draws a semicircle over the range set with
minimum and maximum. **Needle** shows the whole scale with a pointer;
without it the arc fills up to the reading. **Color thresholds** apply to
a gauge or a **Value bar**: each entry starts at a value with a color, up
to 16 entries. Below the first entry the tile color applies. A gauge entry
can carry a label that replaces the reading, for example *Charge soon* from
0 and no label from 20 on a battery. On the monitor, enter a threshold as
`20 #ffa600`, optionally followed by `| label`; clear an entry to remove
it. A gauge and a value bar on the same tile share range and thresholds.

For a sensor, choose **Trend graph** under **Features**. **History in
hours** sets 1 to 24 completed hours, 24 by default. **Graph resolution**
draws one point per hour or one every 10 minutes; the finer graph needs
Home Assistant's short-term statistics and combines two five-minute means
per point. Energy meters show the change between totals. The details
show how many intervals have data; missing ones stay blank. **Lower graph
limit** and **Upper graph limit** fix the scale, for example to compare
several sensors; points beyond it are drawn at the edge. The average and
the energy total still use the original readings. A Sensor card in the
dashboard import keeps its line or no graph, hours (more than 24 become
24), detail level, limits and unit.

For a mode or command feature, **Choices for row 1** and **Choices for
row 2** select up to 16 entries in the order shown, for example Heat and
Cool in a thermostat's first row and High and Low in its fan mode row.
Clear the selection to show the device's own list again. **Display for
row 1** and **Display for row 2** choose **Buttons** or **Dropdown**; more
than three chosen entries open a list. Mode rows cover climate HVAC, fan,
preset and swing modes, fan presets, humidifier and water heater modes,
media sources and sound modes and
vacuum fan speeds; command rows cover timers, counters, vacuums, mowers
and media playback. A command appears only when it applies to the
current state. The selection changes the tile's row only; permissions
and the details stay as they are.

For an alarm, select **Open alarm modes** under **Features** and choose
the **Alarm modes** the tile and its details offer. Leave
it empty for every mode the alarm supports. Include **Disarm** to switch
the alarm off from the panel; the panel still asks for confirmation and
the code. An imported Alarm panel card keeps its arming choices and
Disarm, Home and Away if it lists none; an imported Alarm modes feature
keeps its list. Neither grants control: that still needs **Locks and
alarms with controls**.

For a weather tile, **Forecast interval** chooses **Daily**, **Hourly** or
**Day and night** for its forecast preview and details; **Automatic** uses
the first one the provider offers. **Round temperature** shows whole
degrees. Under **State content**, **High and low, precipitation or
humidity** shows the high and low of the first forecast period, else its
precipitation amount, else the current humidity. **Forecast high and low**,
**Precipitation amount**, **Feels like**, **Dew point**, **Wind gusts**,
**Wind direction**, **Cloud cover**, **Visibility** and **UV index** show
that reading in the provider's unit; a missing one stays blank. An
imported Weather forecast card keeps its forecast type, rounding and
second reading, and one without the current weather hides the state.

Under **Visibility**, **Compare using** tests a reported attribute instead
of the state, for example **Brightness** **Above** `127` for a light above
half brightness. A missing attribute hides the tile. When a dashboard tile
is imported, several numeric conditions on its own entity become the
narrowest range and several state conditions the states they all allow;
numeric and state tests together, or limits that exclude every value,
stop the import.

A gesture can open a page or run a tile script. A page target follows a
renamed page, also one renamed in the same form. A new action must suit the
entity, for example a shade that can stop. A script appears in the list only
after it is granted for that tile under **Tile scripts** and the form is
saved. If a gesture is not allowed, the form shows an error, keeps your edit
and saves nothing. If the wall editor or another dialog saves the Smart Home
settings while the form is open, the form closes without saving. Open it
again.

To start from a Home Assistant dashboard, open **Import dashboard tiles** at
the bottom of **Display → Smart Home**, pick the dashboard and submit. The
form is saved first. Then the list shows its tile cards and the simple
entity, button, picture entity, light, thermostat, humidifier, media control,
to-do list, timer list, sensor, gauge, plant status, weather forecast and alarm panel cards,
including those inside sections, grids and stacks, one line per card. Button
and picture entity cards keep their **Show name**, **Show icon** and **Show
state** choices; a gauge card keeps its range, unit, color, needle,
severity and segments. Choose at most one card per entity. Its name, icon, features,
visibility, layout and gestures replace the current settings of that entity.
A ⚠ marks gestures the panel cannot run, actions the entity does not support
and scripts not granted for the tile; select **Disable unsupported gestures**
to import such a card with those gestures set to No action. The import returns
to **Smart Home** with the result in the tile settings, and nothing is saved
until you submit the form. Choose no card to return without importing. Add
the entities to a page separately.

To add a script, open **Tile scripts** at the bottom of **Display → Smart
Home** in Home Assistant.
Select the tile, enter a label and choose a script without required inputs.
Anyone at the monitor can run it. Remove the assignment here to revoke access
through that tile.

## Arrange pages in Home Assistant

Under **Display → Smart Home**, expand a page to see, add or reorder
its entities. The pages follow the order on the monitor. Energy and visitor
history use their own data.

Drag a page by its handle to move it. Choose **Add room** to use a Home
Assistant area. Areas with more than 16 matching entities are split across
pages. Changing the tiles or card type of an automatic room fixes its selection.

**Add** offers standard pages not already on the display. You can also type
a new name to create one of up to five custom pages, including rooms.
Submit to choose the tiles. The new page opens in the list. Review its
grid preview and layout, then submit again to save. Removing a standard
page hides it but keeps its selection. Removing a custom page deletes it.

## Messages from Home Assistant

Home Assistant can show one short line at the top of the open panel for
12 seconds, for example a reminder or "Parcel at the door". Use the action
`bticino_c300x.panel_message` with the monitor as target, or the monitor's
**Smart Home message** entity with `notify.send_message`.

- The message has up to 48 characters on one line. Tabs, line breaks and
  other control characters become spaces. ä, ö, ü, ß and ° take two of the
  48 places; a longer line is cut at the end. Other accents are shown
  without them, and characters the panel cannot show are left out.
- Without `wake` the panel must already be open. A closed panel shows
  nothing, and the action fails with "The Smart Home panel is not open on
  the display".
- With `wake: true` a closed panel opens like **Open Smart Home on display**
  and then shows the message. This needs the **Smart Home panel (app)**
  display mode. A call, a busy station or a notice on the display keeps the
  panel closed; the action then fails after about 25 seconds. The
  **Smart Home message** entity always opens the panel.
- Everyone at the monitor can read the message. The action and the entity
  need an administrator when a user calls them.

## Maps and locations

Tap a person or device tracker tile to see its current position on a map
when Home Assistant reports coordinates. Anyone at the monitor can see that
location. The detail map shows no trail. A map page card, created with
**+ → By card → Map** or **New page card → Map** in the wall editor, can
also show trails from the
Recorder history. Drag a map to move it and use **+** and **−** to zoom.
The map follows your finger at once, and Home Assistant draws the new
area while you drag; the zoom buttons enlarge or shrink the current
picture until the new one arrives. The station's touch screen reports one
finger, so there is no pinch zoom.

Without tiles the map draws a location grid. **Online street maps** under
**Configure > Display > Smart Home > Header and display** is off by
default. Turned on, it shows OpenStreetMap street maps behind every map
that does not use local tiles: Home Assistant loads the visible tiles from
`tile.openstreetmap.org` while the map is open, starting at the centre and
showing the tiles that have arrived after a moment, keeps them in memory and
draws "© OpenStreetMap contributors · openstreetmap.org/copyright" on the
map. Map data © OpenStreetMap contributors, available under the Open
Database License (ODbL). The tiles are served by the OpenStreetMap
Foundation under its
[tile usage policy](https://operations.osmfoundation.org/policies/tiles/),
which gives no guarantee and can block access without notice; the
integration loads only the tiles of the map being shown and never for
offline use. The OpenStreetMap Foundation then learns the approximate area
shown and Home Assistant's public IP address; see
[Online street maps](../../PRIVACY.md#online-street-maps). If tiles cannot
be loaded, the map shows **Street map unavailable** on the grid; missing
tiles are requested again at most twice. To correct the map itself,
[report a map issue](https://www.openstreetmap.org/fixthemap) to
OpenStreetMap.

For a background map from your own tiles,
place 256 × 256 PNG tiles under
`<HA config>/bticino_c300x_maps/{zoom}/{x}/{y}.png` using XYZ numbering.
Each file must be at most 1 MiB and inside that folder; links that point
elsewhere are ignored. Enable **Use local map tiles** on the card and enter
the credit your provider requires in **Map credit**. Local tiles take
priority: a card that uses them never loads online tiles.
Use a source that permits offline storage and display, and check that the
entire required credit fits. For OpenStreetMap data, follow the
[attribution and ODbL requirements](https://www.openstreetmap.org/copyright)
and the terms of your tile provider. The
[standard OSM tile service](https://operations.osmfoundation.org/policies/tiles/)
does not permit offline downloads.

## Energy

The Energy page uses the sources configured in the Home Assistant Energy
dashboard: power sensors for live watts and energy meters for daily kWh.
Under **Display → Smart Home**, expand **Energy** or tap the pencil on the
Energy page to choose the start view and switch individual views on or off.
If the start view is off, the first enabled view opens. Keep at least one view.
Swipe across the view buttons or tap one to change the view.

- **Overview** shows live watts and today's distribution. Tap the
  distribution to switch to hourly home consumption. Tap again or use
  **Back** to return.
- **Power profile** plots five-minute mean power in kW since local midnight.
  Tap a legend item to hide or restore a curve. This needs Recorder power
  statistics. For sources with hourly statistics only, each hour uses its
  hourly mean. Energy readings alone cannot supply this chart.
- **Live power flow** shows the largest loads by area. Tap an area to see
  its devices with power sensors in the Energy dashboard. Nested meters do
  not add to their parent's total. With more than five active loads, the
  last row groups the rest. Anyone at the monitor can see these names and
  readings. Switch this view off to keep them off the display.
- **Balance** uses hourly statistics for net grid import, solar self-use,
  self-sufficiency and low-carbon energy. The last gauge needs historical
  fossil fuel percentages from the CO2 Signal integration. Gauges without
  enough data are hidden.

A configured home meter takes priority. Otherwise the panel calculates
consumption like the Home Assistant power flow card: from grid import minus
export, solar generation and battery discharge. A meter with only kWh
readings does not cancel other live readings, and an unavailable power
sensor counts as zero. A dash means that no power sensor is configured
for that flow. Daily totals need meter readings, follow Home Assistant's
local time and depend on Recorder statistics. Reopen Smart Home after
changing the sources in Home Assistant.

## When the connection drops

If the panel loses contact with Home Assistant, it shows an offline banner.
The overview may still show old values. Controls stay disabled until a fresh
page arrives. The panel stops video and Assist, discards unfinished edits
and does not replay taps. Use **Back** to leave. A door call still takes
priority, and the normal display timeout still applies.

## Talk to Assist

To hide the microphone and disable Assist gestures, turn off **Assist in
Smart Home** under **Display → Smart Home → Header and display**. This does
not disable the station's Assist satellite.

When the station's Assist satellite is available and the selected assistant
has speech recognition and speech output, tap the microphone in the header.
Speak when the listening indicator appears. Tap the banner to cancel.
The panel shows the microphone level, recognised words and spoken answer
during the conversation. Opening a camera or a recorded visit, a door call
or closing the panel ends the panel conversation. There is no wake word.

## Video and sound

Open a camera or a recorded visit. Tap the picture for full screen and tap
again to return to the controls. The speaker control appears for videos with
an audio track. A door call takes priority. Still pictures have no sound.
Home Assistant remembers the last nonzero volume for each monitor when you
release the slider. Muting keeps that volume for the next time you turn sound
on. The setting for starting videos muted still applies.

## Weather and agenda

In a weather forecast, swipe sideways to switch between daily, hourly and
day/night periods. It opens with the tile's **Forecast interval**. In an
agenda with several pages, swipe or use the arrows to change the page.

## Timer lists

Open a timer list to see the remaining times. Tap **Refresh** for a new
reading. Tap a timer to see its actions. **Cancel** stops it silently;
**Finish now** can sound the timer. Removed timers disappear from the list.

## Entity types

An entity must have a state in Home Assistant to appear in the picker.
The controls depend on the features the entity reports. Some types show
information only. Password fields are excluded.

On a color light, drag around the wheel to choose the hue. Move toward the
center for white or toward the edge for a stronger color. Brightness, white
temperature and color follow your finger. If a lamp responds slowly, the
panel skips intermediate settings and sends the last value when you let go.
Drag brightness to zero to switch the light off. Other sliders and dials
send their value when you let go.

For an exact setting, open the tile and tap the value button in the detail
view. Enter a target temperature, brightness, white temperature, humidity,
fan speed, blind or valve position, slat angle or volume. The keypad shows
the range and step. Fans with fractional speed steps use the slider.

For a selection helper, choose **Quick choices** in the tile features to
show up to three options directly. Longer lists show the previous and next
choices and a button for the full list. **Option buttons** keeps the current
choice visible even on a long list. **Open choices** always opens the list.

A plant's detail view lists the moisture, temperature, conductivity,
brightness, peak brightness and battery readings the plant reports. They
are readings only.

For a media player, add mute, shuffle or repeat buttons to the tile. For a
remote, choose an activity. On an automation tile, **Run if conditions are
met** checks the automation's conditions before running its actions.

Choose what the tile shows separately from what a tap does. For example,
show a blind's position and assign a gesture to tilt its slats. Only actions
supported by the entity are available.

| Entity domains | Examples |
|---|---|
| `light`, `switch`, `input_boolean` | Switch on or off, adjust brightness and color |
| `climate`, `water_heater`, `fan`, `humidifier` | Set a temperature, fan speed or humidity |
| `cover`, `valve` | Open, close or stop |
| `alarm_control_panel`, `lock` | View status; control only with permission |
| `sensor`, `binary_sensor`, `air_quality`, `plant` | Measurements and states |
| `camera`, `image` | Pictures and supported live views; the station camera shows its last picture |
| `calendar`, `todo` | Agenda, events and tasks |
| `person`, `device_tracker`, `zone`, `geo_location`, `proximity` | Presence, location and distance |
| `weather`, `sun` | Weather and daylight |
| `button`, `input_button`, `automation`, `script`, `scene` | Press a button or run an action |
| `select`, `input_select`, `number`, `input_number`, `text`, `input_text` | Choose an option or edit a value |
| `date`, `time`, `datetime`, `input_datetime`, `timer`, `counter` | Dates, times, timers and counters |
| `timer_list` | Create timers, pause or resume, add or subtract a minute, cancel, finish or remove ended timers (Home Assistant 2026.12 or later) |
| `media_player`, `remote`, `assist_satellite`, `notify` | Playback, power, announcements and messages |
| `vacuum`, `lawn_mower`, `siren` | Device controls |
| `update`, `image_processing` | Skip an update or scan an image |
| `alert`, `event`, `group`, `persistent_notification`, `schedule`, `tag` | Status and events |
| `ai_task`, `configurator`, `conversation`, `infrared`, `radio_frequency`, `remember_the_milk`, `stt`, `tts`, `wake_word` | State only |
