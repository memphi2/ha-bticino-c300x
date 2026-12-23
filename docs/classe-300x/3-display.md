# Classe 300X: Station Display

**Step 3 of 5:** [1. Setup](1-setup.md) | [2. Use](2-use.md) | **3. Station display** |
[4. Troubleshooting](4-troubleshooting.md) | [5. Update and removal](5-update-and-removal.md)

Choose **Configure > Display > Display mode**. Both home buttons follow this choice.
Changing modes reloads the monitor interface. The station only installs the pages
needed for that mode.

**Recommended: Smart Home panel (app).** It is the default wherever the
station supports it: a fast full-screen panel with favourites, lights, climate,
shades, alarm, cameras and visitor history, which you can change directly on
the monitor. The other two modes remain for special cases.

<table>
  <tr>
    <td align="center"><strong>Favourites</strong><br><img src="../images/readme/panel-favorites-en.webp" alt="Smart Home panel, Favourites page: light with brightness, blinds, thermostat, lock, garden lights, speaker, power and alarm tiles, the weather and the page bar" width="400"></td>
    <td align="center"><strong>Light with colour wheel</strong><br><img src="../images/readme/panel-light-detail-en.webp" alt="Smart Home panel, light detail: colour wheel, brightness slider and colour presets" width="400"></td>
  </tr>
  <tr>
    <td align="center"><strong>Climate</strong><br><img src="../images/readme/panel-climate-en.webp" alt="Smart Home panel, Climate page: thermostat dial with set and current temperature and the room's heating modes" width="400"></td>
    <td align="center"><strong>Shades</strong><br><img src="../images/readme/panel-shades-en.webp" alt="Smart Home panel, Shades page: two blinds with position and controls and a garage door" width="400"></td>
  </tr>
</table>

More about the panel: [Smart Home panel guide](smart-home-panel.md) (step by step) and
[reference](panel-entities.md).

On supported monitors, updating switches active QML pages to the Smart Home
panel once. Your QML layout stays saved. Select **Display pages (QML, Legacy)**
to use it again. The renderer and disabled displays are not switched.
The first switch to a panel without pages of its own brings the QML pages
along: entities of the status page and entities without a page become the
favourites, every other QML page becomes a panel page. The panel has up to
five such pages; further QML pages join the last one.

| Mode | Home Assistant | Alarm |
|---|---|---|
| **Smart Home panel (app, recommended)** | [Pages edited on the monitor](panel-entities.md) | The panel's Alarm page, if visible and populated |
| Display pages (QML, Legacy) | Built-in pages and tiles | Alarmo page, if configured |
| HA dashboard (renderer) | [Home Assistant dashboard](#home-assistant-dashboard) | The view set under **Alarm dashboard path** in the renderer. Requires paired touch. |

In App mode, start with **Display > Smart Home**. Pick a few favorites and
add rooms or custom tiles later. App and QML share the visitor filter, energy
page visibility and weather entity. A temperature sensor chosen instead of a
weather entity stays specific to the Smart Home panel. After the first switch,
page layouts and permissions stay separate.
The Smart Home panel's own texts are in German when Home Assistant uses
German and in English otherwise; its settings in Home Assistant are available
in all five languages. Home Assistant only sends the panel to the station and
turns it on while **Home Assistant pages on the display** is on.

In App or Renderer mode, **Display > Home buttons and actions** controls the
layout of the two home buttons and which actions a notification can run.
In QML mode, the same fields are under **Display > Display and Display patch**.
Changing the button layout restarts the display, not the station.

The [star key](2-use.md#star-key) has its own automation settings.

The following examples show the built-in QML pages (Legacy mode).

<table>
  <tr>
    <td align="center"><strong>Start page</strong><br><img src="../images/readme/display-start-en.webp" alt="Home Assistant start page on the station with status, weather and the favourites bar" width="360"></td>
    <td align="center"><strong>Lights</strong><br><img src="../images/readme/display-lights-en.webp" alt="Eight light tiles with state, brightness and on-off controls" width="360"></td>
  </tr>
</table>

The **Display patch** adds **Home Assistant** to the station's home page
for your pages and **Alarm** if you select an Alarmo panel.
The QML pages follow the station's
language (German, English, French, Italian or Spanish; otherwise English).

## Enable the Display Pages

A new setup has the pages on when the agent confirms the station's display;
otherwise they start off. To turn them on later:

1. Open **Configure > Display > Display and Display patch**.
2. Turn on **Home Assistant pages on the display** and submit.
3. Wait up to a minute: the station's display restarts with the new buttons.

<img src="../images/readme/ha-options-display-en.webp" alt="Display settings menu in Home Assistant: Display and Display patch, Display pages, Alarm (Alarmo) and Back" width="320">

| Field | Meaning |
| --- | --- |
| **Home Assistant pages on the display** | On adds the pages. Off restores the original display and forgets the weather, page, tile and action settings (the Alarmo settings stay). |
| **Keep the page open on screen standby** | Off (default): the pages go back to the home page when the screen sleeps. On: they stay open. |
| **Page navigation** | **Favourites bar** (default) or **Arrows (previous / next)**. |
| **Home page buttons** | Where **Alarm** and **Home Assistant** sit. **Stock view (when needed, also stacked)** (default): each button appears only when it has something to open, among the station's own buttons. **Fixed side by side**: both keep two fixed places after **Settings**. A change restarts the display once. |
| **Allowed actions (for experts)** | Actions that display tiles and notices may run, as JSON ([format](../reference.md#allowed-actions)). Leave empty if you use none. |

The Display patch also:

- adds an **Integration** tab to the station's **Settings** menu
  ([below](#integration-tab));
- shows a house symbol next to the power button; a yellow exclamation mark
  means the station cannot reach Home Assistant. Where the station is an
  Assist satellite, the symbol is also its talk key
  ([Assist Satellite](../reference.md#assist-satellite));
- makes taps more reliable: a tap that moves a little is no longer taken for a
  swipe (not on `3.0.6`).

Turning off the pages keeps the core media hook and the display name of
an enabled Home Assistant media user. To remove the agent itself, see
[Remove the device agent](5-update-and-removal.md#remove-the-device-agent).

## Open the Display from Home Assistant

On the station's device page, press **Open Smart Home on display** to
open the Home Assistant pages with the Display patch active. An incoming
call takes priority.

- Use **Display woke up** to trigger an automation and **Screen on** to
  check whether the screen is awake. Dimming or keeping an already lit
  screen awake during a call does not trigger a second wake event.
  An unconfirmed state shows as unavailable.
- **Display brightness** adjusts the lit screen in the monitor's own steps.
  It does not wake the monitor or save a default. In standby the control
  is unavailable.

## Visitors

In App mode, use **Display > Smart Home > Visitor history**. Choose all visits,
missed visits only, or off. In QML mode, use **Display > Display and Display patch >
Show visits** to see
up to 12 recent visits, four at a time. Tap a visit to enlarge it, use
the arrows to browse, and tap again to return to the overview. The page
appears after the first visit. Anyone at the monitor can see it.

Photos use the same local HTTP connection as picture tiles. Without it,
visits show without pictures. Opening a visit never starts a camera.
Renderer mode replaces the native pages, including Visitors.

## Pages

In **Configure > Display > Display pages**, the numbers show the order of
the tile pages on the display. An unnumbered tile page is switched off or
has no entities. Select a page to change it, or use **Add a page** to add
one of your own (up to seven).

| Page | Shows |
| --- | --- |
| **Status page** | Connection, alarm and time, an optional **Weather** card and the entities you pick. On by default. |
| **Energy** | Home Assistant's energy data. Off by default. |
| **Agenda** | Upcoming calendar events. Off by default. |
| **Leave home** | Open doors and windows, lights on, and actions to run before leaving. Off by default. |
| **Situations** | Only the entities that need attention. Off by default. |
| Your own pages | A **Name** and the **Entities** you pick, in the order you pick them. |

- **Position** (1-12) sets where a page appears; the others move around it.
- An entity can be on one page only.
- A page of your own with no name and no entities is removed.

With **Favourites bar**, the bar at the bottom has one button per page; with
more than four pages the fourth is **More**, which lists the rest.
Swipe left or right along the bottom bar to move the visible buttons by
one position. **More** stays on the right. Tap a button to open its page.
Swiping the title or the tiles does not change pages.

## Home Assistant dashboard

Renderer mode shows your Home Assistant dashboard on the Classe 300X display. It
needs the Display patch, the matching station agent, and the separate
[C300X Dashboard Renderer](https://github.com/memphi2/ha-c300x-dashboard).
It is off until you enable it.

[![Add the C300X Dashboard Renderer app repository](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fmemphi2%2Fha-c300x-dashboard)

1. In Home Assistant's app store, install **C300X Dashboard Renderer** from
   the repository above. Home Assistant builds it locally on ARM64 or AMD64.
2. Set **Dashboards** in the renderer's configuration to the views you want,
   for example `/lovelace/0`. Start the renderer and check its still picture
   with **Open Web UI**.
3. In the integration, choose **Configure > Display > Display mode >
   HA dashboard (renderer)**. Review the detected addresses and save.
   For the monitor's Alarm button, enter the path of your Home Assistant
   alarm view under **Alarm dashboard path** in the renderer, for example
   `/lovelace/alarm`. Leave it out of **Dashboards** so it stays separate
   from the regular pages. Back or a sideways swipe returns to the previous
   dashboard. Leave the field blank if you do not use the Alarm button.
4. On the station, tap **Home Assistant**. The still picture appears first,
   then the live dashboard. Swipe sideways to change views if you configured
   more than one. Select **Display pages (QML, Legacy)** to return to your saved tiles.
5. A round back button shows at the bottom left when the page opens and for
   3 seconds after each touch. Tap it to go one page back in the dashboard;
   when there is no page to go back to, or the dashboard is view-only, the tap
   closes the dashboard. Hold it to close the dashboard immediately.

For touch, use the Supervisor-managed renderer at **800 × 480**. The
integration configures encrypted touch when you save the renderer settings. With the matching
agent and media-capable renderer, the detected addresses start with `rtsps://`
for live video and `https://` for the still. Save them together: no keys to
enter, and the touch key cannot open the video. The unpaired view-only setup
with `rtsp://` and `http://` is not encrypted. Keep the
renderer ports on your trusted LAN and do not forward them to the Internet.
See the renderer's [setup and troubleshooting guide](https://github.com/memphi2/ha-c300x-dashboard/blob/main/DOCS.md).

## Tiles

<table>
  <tr>
    <td align="center"><strong>Sensors and switches</strong><br><img src="../images/readme/display-general-en.webp" alt="Page with a switch, temperature, CPU load, window and alarm tiles and the favourites bar" width="360"></td>
    <td align="center"><strong>Light detail</strong><br><img src="../images/readme/display-light-detail-en.webp" alt="Light detail page with brightness slider and colour presets" width="360"></td>
  </tr>
  <tr>
    <td align="center"><strong>Media player</strong><br><img src="../images/readme/display-media-player-en.webp" alt="Media player with current program, previous, pause and next, volume and mute" width="360"></td>
    <td align="center"><strong>More pages</strong><br><img src="../images/readme/display-more-en.webp" alt="The list of further pages that More opens" width="360"></td>
  </tr>
</table>

**Configure > Display > Display tiles** has one section per tile:

| Field | Choices |
| --- | --- |
| **Width** | Automatic, Half or Full. |
| **Height** | Automatic, Half or Full. A full-height tile shows the entity's own buttons. |
| **Name** | Your own text; empty shows the Home Assistant name. |
| **Secondary line** | State, Entity ID, Last changed, Last updated or Nothing. |

A tile with a chevron opens a detail page. Lights, covers, climate, fans,
media players, locks, vacuums, valves, humidifiers, water heaters, numbers
and selects get controls there; sensors show their value. Unlocking or
opening a lock needs a second tap ("Sure?").

**Picture tiles:** a camera or image entity shows a still picture that
refreshes (a camera about every five minutes). Picture tiles need the
station to reach Home Assistant over `http://`. When the station reaches it
over `https://` (an `https://` **Address of Home Assistant for the C300X**, or
that field empty and an `https://` internal URL in Home Assistant) they are
left out; enter a local `http://` address there to keep them.

**Live camera view (firmware `1.7.19` and `2.0.2`):** tap a camera tile that
has a **Live stream address** (options, **Display tiles**) to see the
camera's live video on the whole display. **Back** or a touch anywhere on
the video returns to the page. The screen stays on during the view for up to
3 minutes from its start; after that it goes off after the display's usual
time without a touch, which ends the view. A door call takes the display as
usual, and a display alert ends the view so that it can be read. If the
camera cannot be reached or sends no picture, the display says so for a few
seconds. The station logs in to a camera with Basic login only:
a camera that asks for Digest login shows as not reachable. For such a camera,
enter the RTSP address of a restream such as the go2rtc add-on (the go2rtc
built into Home Assistant serves RTSP to Home Assistant only). On firmware
`3.0.6` the tile stays a still picture.

Use an `rtsps://` address to encrypt the camera's live video when its server
supports TLS 1.2 and RTP over the same connection. Enter the camera's numeric
IPv4 address and port. Its certificate must be trusted by the station and
cover that IPv4 address. A failed TLS connection never falls back to
`rtsp://`. This setting does not encrypt the separate still image.

During a connection outage the tiles keep their last state, marked as stale,
and their buttons are off.

## Energy Page

<table>
  <tr>
    <td align="center"><strong>Now</strong><br><img src="../images/readme/display-energy-flow-en.webp" alt="Energy page: current flow between grid, solar, battery and home" width="260"></td>
    <td align="center"><strong>Power</strong><br><img src="../images/readme/display-energy-power-en.webp" alt="Energy page: power over the day" width="260"></td>
    <td align="center"><strong>Consumers</strong><br><img src="../images/readme/display-energy-consumers-en.webp" alt="Energy page: consumers ranked by power" width="260"></td>
  </tr>
</table>

The page uses Home Assistant's own energy setup (**Settings > Dashboards >
Energy**); nothing is entered twice. Turn on **Show the energy page** and
pick the views:

| View | Shows |
| --- | --- |
| **Now** | Solar, grid, battery and home with the current power. |
| **Today** | Energy per hour and today's costs. |
| **Power history** | Today's power curve. |
| **Consumers** | The ten devices using the most power now. |
| **Balance** | Own solar use, self-sufficiency and today's cost. |

For live watts, add power sensors in Home Assistant's energy settings. Gas and
water are not shown.

## Agenda, Leave Home and Situations

<img src="../images/readme/display-appointments-en.webp" alt="Agenda page with four upcoming events and the scroll bar for the further ones" width="360">

- **Agenda:** turn on **Show Agenda** and pick up to eight calendars. The page
  shows up to five events of the next seven days.
- **Leave home:** turn on **Show Leave home** and pick doors and windows,
  lights and up to eight **Actions**. An action runs only after a second tap
  on **Confirm**. **Show Alarmo readiness** adds a button to the Alarm page;
  it never arms the alarm by itself.
- **Situations:** turn on **Show Situations** and pick up to 24 entities in
  all. The page lists only open doors and windows, open garage doors,
  lights that are on and to-do lists with open items.

An entity that is unknown or unavailable is never counted as closed or off.

## Alarm Page (Alarmo)

<img src="../images/readme/display-alarmo-en.webp" alt="Alarm page while arming: Away and Night modes, PIN keypad, countdown and a Leaving Home shortcut" width="360">

The **Alarm** button opens a page for an [Alarmo](https://github.com/nielsfaber/alarmo)
panel. Set it under **Configure > Display > Alarm (Alarmo)**:

| Field | Meaning |
| --- | --- |
| **Alarmo alarm panel** | The panel to show. Empty: no Alarm button. |
| **Quick action** | Optional button beside the alarm, for example the stair light. |

The page shows the state, the sensors that block arming and the countdowns. A
mode that needs a PIN opens the keypad.

## Display Notifications

An automation can put a quiet notice on the station's Home Assistant page.
By default it does not wake the screen or make a sound. For a silent popup
on a supported display, set `wake_duration` to 1–300 seconds, or use
**Wake display** in the [calendar reminder](2-use.md#blueprints).

```yaml
action: bticino_c300x.show_display_notification
data:
  notification_id: front_window
  title: Front window
  message: The front window is still open.
  priority: important
```

`bticino_c300x.dismiss_display_notification` with the same `notification_id`
removes it. With more than one station, add a `target` with the station's
device. Up to eight notices are kept. A restart of Home Assistant clears
them. All fields: [Reference](../reference.md#actions). For notices that wake
the screen or speak, use [Notifications](2-use.md#notifications-on-the-station).

## Shared Video Channel

If waking this monitor prevents another indoor station on the same bus
from starting video, change the setting on **the monitor that wakes up**.
Leave it off (the default) if you do not have this problem.

1. On C300X firmware `1.7.19`, `2.0.2` or `3.0.6`, open **Configure >
   System and maintenance > Advanced settings**.
2. Select **Release the video channel while the screen is on** and submit.
3. When the station is idle, choose **Back > Done**. Changing this setting
   **restarts the station**. If the screen is on, let it go dark once.
4. Wake this screen and try starting video on the other monitor.
   To undo the change, clear the option and finish with **Done** again.

## Integration Tab

<img src="../images/readme/display-settings-home-assistant-en.webp" alt="Content of the Integration tab: status block, display switches and the station section" width="360">

The Display patch adds **Integration** to the station's **Settings** menu. It
shows whether Home Assistant is reachable, the address the station uses, the
last contact and both versions.

| Control | Effect |
| --- | --- |
| **Status messages** | Shows or hides routine confirmations such as "Sending" on the pages. Errors always show. |
| **Keep page open in standby** | Same as the option **Keep the page open on screen standby**. |
| **Page change: favourites bar / arrows** | Same as the option **Page navigation**. |
| **SSH** | Switches the station's SSH access. |
| **Reboot station** | Restarts the station after **Yes**. |
| **Remove agent** | Removes the device agent after **Yes**. |

**Settings > Generals > Tone buttons** stays the station's own touch sound.
The **Touch tone** switch on the device page sets the same thing.

When Home Assistant is not reachable, the tab names the reason:

| Reason shown | Do this |
| --- | --- |
| **Home Assistant has not registered since the agent started.** | Wait a few minutes after a restart; check that the integration is loaded. |
| **The station pages are switched off in Home Assistant.** | Turn on **Home Assistant pages on the display**. |
| **Home Assistant does not answer.** | Check **Address of Home Assistant for the C300X** ([callback address](4-troubleshooting.md#events-or-display-pages-do-not-reach-home-assistant)). |

## Firmware 3.0.6

The **Smart Home panel** is available on `3.0.6` when the agent confirms
display and touch support. The panel is not yet tested on a device. If the
panel is not listed under **Display > Display mode**, check for an agent
update under **Settings > System > Repairs**. The live dashboard renderer
is not available on this firmware.

The built-in pages have the same buttons and **Integration** tab. They load
each time the station's display starts. On a `3.0.6` station the pages loaded
at start with the buttons in place; the other pages are not yet tested on a device.

- If the display fails to start with the pages, the agent starts it as
  shipped until the station restarts. With the pages still enabled, confirm
  **Settings > System > Repairs > Retry display patch** to try again.
  The core hook Repair or an agent update also retries the pages;
  saving the display settings does not.
- If the agent does not know the station's display, Repairs shows
  **Display pages are not available** and the display
  stays as shipped.
- If the station keeps restarting after an install or update, follow
  [Troubleshooting](4-troubleshooting.md#the-station-keeps-restarting).

**Next: [4. Troubleshooting](4-troubleshooting.md)**
