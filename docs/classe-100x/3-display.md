# Classe 100X: Station Display

**Step 3 of 5:** [1. Setup](1-setup.md) | [2. Use](2-use.md) | **3. Station display** |
[4. Troubleshooting](4-troubleshooting.md) | [5. Update and removal](5-update-and-removal.md)

Activate the pages once, then choose the tiles in Home Assistant.
Use the [station keys](#use-the-pages-with-the-keys) to move between
pages, select a tile and adjust it.

<table>
  <tr>
    <td align="center"><strong>Home Assistant</strong><br><img src="../images/readme/c100x-display-start-en.webp" alt="Classe 100X page Home Assistant: status fields, weather with two forecasts, page dots at the bottom" width="360"></td>
    <td align="center"><strong>Lights</strong><br><img src="../images/readme/c100x-display-lights-en.webp" alt="Classe 100X page Lights: eight light tiles with switches, the selected tile marked with a white line" width="360"></td>
  </tr>
  <tr>
    <td align="center"><strong>Light detail</strong><br><img src="../images/readme/c100x-display-light-detail-en.webp" alt="Classe 100X detail page of a light: brightness value, switch and a brightness bar set with the keys" width="360"></td>
    <td align="center"><strong>Energy: Now</strong><br><img src="../images/readme/c100x-display-energy-flow-en.webp" alt="Classe 100X Energy page, Now view: flows between grid, solar, battery and home" width="360"></td>
  </tr>
  <tr>
    <td align="center"><strong>Energy: Today</strong><br><img src="../images/readme/c100x-display-energy-today-en.webp" alt="Classe 100X Energy page, Today view: hourly bars with the sums below" width="360"></td>
    <td align="center"><strong>Agenda</strong><br><img src="../images/readme/c100x-display-appointments-en.webp" alt="Classe 100X Agenda page: four appointments, an arrow marks more below" width="360"></td>
  </tr>
  <tr>
    <td align="center"><strong>Alarmo</strong><br><img src="../images/readme/c100x-display-alarmo-en.webp" alt="Classe 100X Alarmo page while arming: state line, the modes Off, Away and Night, the number pad and the Leaving Home action" width="360"></td>
    <td></td>
  </tr>
</table>

The pictures are renders with example values; on the station the pages lie on
its wallpaper.

## Activate the Display Pages

The Classe 100X display cannot be restarted on its own, so the pages start
with one reboot of the station. Until then Home Assistant hides the display
settings, **Ringer volume**, **Ringer mute** and **Touch tone**.

1. Finish the [first test](1-setup.md#first-test).
2. Press **Activate display pages** on the device page.
3. Wait. The station reboots once it has been idle for about two minutes. A
   call postpones the reboot and is never interrupted.
4. After the reboot the agent checks the new display. Once it is confirmed,
   Home Assistant turns on **Home Assistant pages on the display** and offers
   **Display pages** under **Configure > Display**. **Display tiles** appears
   once you have an entity to configure on a page or as the Alarmo quick action.

If the new display does not start, the agent restarts the station once more
when it is idle, the station comes back with its original display, and
Repairs shows **Display pages were rolled back**
([what to do](4-troubleshooting.md)).

## Set Up Pages and Tiles

Pages, tiles, the energy page, the agenda, leave home, situations and Alarmo
are set up as on the Classe 300X:
[Pages](../classe-300x/3-display.md#pages),
[Tiles](../classe-300x/3-display.md#tiles),
[Energy](../classe-300x/3-display.md#energy-page),
[Agenda, Leave home and Situations](../classe-300x/3-display.md#agenda-leave-home-and-situations).

Before activation, use **Configure > Alarmo**. After activation, use
**Configure > Display > Alarmo**.

On the monitor's device page in Home Assistant, **Screen on** shows whether
the screen is lit. Use **Display woke up** as an automation trigger. To open
the configured pages from the station's home screen, press **Open Smart Home
on display**. This does not change the default page.

## Use the Pages with the Keys

- The station's main menu gets two items right after the ringtone item:
  **Home Assistant** (the pages) and **Alarmo**. Each one appears only when it
  has something to open.
- **Up** and **Down** move from page to page; dots show where you are. The
  last entry is **EXIT**.
- **Return** enters a page. **Up** and **Down** then move between its
  controls; past the first or last one you leave the page again.
- To set a number such as a brightness: **Return**, **Up** or **Down**,
  **Return**.
- The call, hang-up and numbered keys keep their station functions.
- The station's **Settings** menu gets **Status messages** (on or off) before
  **EXIT**. It shows or hides routine confirmations on the pages.

Display notices wake the screen without a tone. Text memos are not shown.

## Visitors

Under **Configure > Display > Home Assistant pages on the display**, turn
on **Show visitors on the monitor** by choosing **All visits** or
**Missed visits only**. The default is **Off**. Anyone at the monitor
can see the selected visits from the last 12 entries. Photos require a local HTTP
connection to Home Assistant. Without it, the visit details still appear.

Select a visit and press **Return** to enlarge the photo. **Up** and
**Down** browse visits. Press **Return** to go back to the overview.

## Shared Video Channel

If waking this monitor prevents another indoor station on the same bus
from starting video, change the setting on **the monitor that wakes up**.
Leave it off (the default) if you do not have this problem.

1. On C100X firmware `1.5.8`, open **Configure >
   System and maintenance > Advanced settings**.
2. Select **Release the video channel while the screen is on** and submit.
3. When the station is idle, choose **Back > Done**. Changing this setting
   **restarts the station**. If the screen is on, let it go dark once.
4. Wake this screen and try starting video on the other monitor.
   To undo the change, clear the option and finish with **Done** again.

## Restore the Original Display

Press **Restore original display** on the device page. The station reboots
once when idle. You can also turn off **Home Assistant pages on the
display** in **Configure > Display**. Turning off that switch discards the
weather, page, tile and action settings but keeps Alarmo settings.

**Next: [4. Troubleshooting](4-troubleshooting.md)**
