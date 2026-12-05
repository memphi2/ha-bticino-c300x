# Classe 300X: Station Display

**Step 3 of 5:** [1. Setup](1-setup.md) | [2. Use](2-use.md) | **3. Station display** |
[4. Troubleshooting](4-troubleshooting.md) | [5. Update and removal](5-update-and-removal.md)

This page explains the Home Assistant pages on the station's own display and
how to set them up.

<table>
  <tr>
    <td align="center"><strong>Start page</strong><br><img src="../images/readme/display-start-en.webp" alt="Home Assistant start page on the station with status, weather and the favourites bar" width="360"></td>
    <td align="center"><strong>Lights</strong><br><img src="../images/readme/display-lights-en.webp" alt="Eight light tiles with state, brightness and on-off controls" width="360"></td>
  </tr>
</table>

The **Display patch** adds two buttons to the station's home page: **Alarm**
and **Home Assistant**. They open pages with tiles for your entities, an
energy page, an agenda and an Alarmo page. The pages follow the station's
language (German, English, French, Italian or Spanish; otherwise English).

## Enable the Display Pages

A new setup has the pages on. To turn them on later:

1. Open **Configure > Display > Display and Display patch**.
2. Turn on **Home Assistant pages on the display** and submit.
3. Wait up to a minute: the station's display restarts with the new buttons.

The **Display patch** switch on the device page does the same.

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

Turning the pages off, or removing the agent, restores every original file.

## Pages

**Configure > Display > Display pages** lists the pages in display order,
numbered 1, 2, 3 ... as the display shows them. A page without a number is
not shown: it is switched off or has no entities. Pick one to change it;
**Add a page** adds one of your own (up to seven). On a C300X with firmware
`1.7.19` or `2.0.2` the list starts with **Page 0: HA dashboard**
([below](#page-0-ha-dashboard)).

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

### Page 0: HA dashboard

On a C300X with firmware `1.7.19` or `2.0.2`, **Page 0: HA dashboard** shows a
Home Assistant dashboard on the whole display. It is off by default; switch
it on with **Show the HA dashboard page**.

While Page 0 is on, it is the only page: the display has no way from it to
another page, so the display shows no other page and the page list shows
only Page 0. The other pages keep their settings and are back as they were
when Page 0 is switched off.

#### Renderer setup

1. Install the [Dashboard Renderer](https://github.com/memphi2/ha-c300x-dashboard)
   on your HA host, not on the monitor. The app-store repository button in
   the [README](../../README.md) adds its public source repository and lets
   Home Assistant offer app updates. For a manual installation use the [local app instructions](https://github.com/memphi2/ha-c300x-dashboard/blob/main/docs/other-installs.md#local-app-on-home-assistant-os).
2. Select your dashboard in the renderer and start it. Leave **Touch input**
   off for view-only operation.
3. In the integration open **Display > Display pages > Page 0: HA dashboard**,
   turn the page on, check the addresses, and save. Live video and the still
   picture travel unencrypted: keep both on your trusted LAN.
4. For interactive use, follow the renderer's [secure touch setup](https://github.com/memphi2/ha-c300x-dashboard/blob/main/docs/secure-touch.md).
   Reserve the monitor's IPv4 address. Beside the agent's `config.json` on
   the monitor, install a private `renderer-touch/` directory (agent owner,
   mode 0700). Use mode 0600 for all three files:
   - `url`: the exact touch URL shown in Page 0, e.g. `https://192.0.2.10:8566/touch`;
   - `ca.pem`: the issuing CA of the renderer's certificate (the server certificate
     must list the renderer IPv4 address as an IP subject alternative name);
   - `station.token`: this monitor's 64-character lowercase hex token, mode 0600.
   Transfer the files over a trusted administrative connection. Never enter
   the token in a URL or HA option. Restart the agent to load the pairing;
   enable Touch input on the renderer, then reopen and save Page 0.
   Without a valid pairing, the dashboard remains view-only.

The dashboard is drawn by a renderer that opens it in a browser and offers
the same full 800x480 picture twice: as an H.264 stream over RTSP
(**Stream address**, with the rules of a **Live stream address**) and as a
still picture over HTTP (**Still picture address**,
`http://a.b.c.d[:port]/path`, PNG or JPEG, no name or password). Several
dashboards set in the renderer are switched there by a sideways swipe.

- **[C300X Dashboard Renderer app](https://github.com/memphi2/ha-c300x-dashboard#start-here):**
  Choose the dashboard views in the app and check its still picture with
  **Open Web UI** before setting up the monitor. When the app is installed on this Home Assistant (with
  the Supervisor), Page 0 opens with its addresses filled in and says so:
  `rtsp://HOST:8564/dash` (the add-on's **rtsp_path**), `http://HOST:8565/still`
  and `https://HOST:8566/touch` (not with the add-on's touch input off), with
  the ports the add-on is mapped to and HOST the IPv4 address of this Home
  Assistant host on the way to the station. Save to keep them; they are
  taken when the form opens, so open and save Page 0 again after the host's
  address or the add-on's ports change. The add-on has to run for the
  display to show the dashboard.
- **Renderer of your own:** without the add-on, enter its addresses.
- The page shows the still picture at once on the whole screen and the
  stream as soon as it plays.
- With a **Touch address** (`https://a.b.c.d[:port]/touch`, no name or
  password) the display sends every touch on the picture there while it
  happens, as authenticated HTTPS POSTs with a JSON body in the coordinates of the 800x480
  picture, so the renderer can pass it to the browser as a real touch:
  - `{"type": "down", "x": X, "y": Y}` when the finger touches the screen;
  - `{"type": "move", "x": X, "y": Y}` while it moves, at most every 40 ms;
  - `{"type": "up", "x": X, "y": Y}` when it is lifted.

  The browser decides itself what a touch is: tap, long press, scroll or
  swipe. The display reads no answer and ignores its status. It sends one
  request at a time and gives one up after 2 seconds; while one waits, only
  the newest position of a move follows, and none after the release.
  Without a touch address, touches do nothing. A touch after the stream
  ended starts it again and is not sent.
- A small round back button shows at the bottom left when the page opens
  and after every touch. It hides itself 3 seconds after the last touch,
  and then the whole screen is the dashboard. A touch on it leaves the Home
  Assistant page and ends the stream and is not sent to the touch address.
  A touch anywhere else is sent as usual and brings the button back. Keep
  that corner (about x 9 to 59, y 421 to 471) free of controls.
- A sideways swipe is sent to the renderer like any other touch.
- The screen going off, a door call and a display alert end the stream.
  With **Keep the page open on screen standby** the display shows the page
  again when it wakes, with the last still at once, and starts the stream
  again. The screen is not held on.
- The page takes one of the 8 live streams the station can name, shared
  with camera tiles that have a **Live stream address**.
- On firmware `3.0.6` and on the Classe 100X there is no Page 0.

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
- **Situations:** turn on **Show Situations** and pick up to 24 entities of
  each kind. The page lists only open doors and windows, open garage doors,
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

An automation can put a quiet notice on the station's Home Assistant page. It
does not wake the screen or make a sound; tap it to read it.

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

The display has the same buttons, pages and **Integration** tab. They load
each time the station's display starts. On a `3.0.6` station the pages loaded
at start with the buttons in place; the other pages are checked offline only.

- If the display fails to start with the pages, the agent starts it as
  shipped until the station restarts. The **Display patch** status then reads
  **applied, but the display started as shipped**. Turning the **Display
  patch** switch on, the core hook Repair or an agent update tries the pages
  again; saving the display settings does not.
- If the agent does not know the station's display, Repairs shows
  **Display pages are not available** and the display
  stays as shipped.
- If the station keeps restarting after an install or update, follow
  [Troubleshooting](4-troubleshooting.md#the-station-keeps-restarting-firmware-306).

**Next: [4. Troubleshooting](4-troubleshooting.md)**
