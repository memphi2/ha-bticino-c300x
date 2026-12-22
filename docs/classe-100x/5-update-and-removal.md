# Classe 100X: Update and Removal

**Step 5 of 5:** [1. Setup](1-setup.md) | [2. Use](2-use.md) | [3. Station display](3-display.md) |
[4. Troubleshooting](4-troubleshooting.md) | **5. Update and removal**

**Updating to 4.0.0?** Keep the existing entry and make a Home Assistant
backup first. Allow time for a station restart. To remove the agent
instead, [do that before deleting the entry](#go-back-to-the-original-station).

## Update

1. Install the update offered by Marketplace or HACS. Restart Home Assistant
   if it asks you to.
2. Open **Settings > Repairs** and run **Device agent update required**.
   The Repair normally uses the saved maintenance key. If the older agent
   cannot update itself, follow the SSH prompts instead.
3. If Repairs offers **Add the Lovelace card**, run it. If the card
   still looks old, reload the browser page without cache.
4. Check **Media readiness**.
5. If you use [ring blueprints](../classe-300x/2-use.md#blueprints), open each automation and
   check **Monitor** and the optional **Entrance**. Test a ring at each door.
6. Coming from 3.0.x? Follow the [3.1 migration guide](../migrate-to-3.1.md)
   before dismissing the migration notice in Repairs.

Marketplace and HACS update Home Assistant only. Wait for the Repair to
finish updating the monitor. If an older agent changed system files, the
station restarts to restore the originals and keeps your settings. From
4.0.0 the agent applies display and media changes in memory at startup.

If the display pages are active and the update brings newer pages, the
station reboots once after about two minutes of idle time, never during a
call. This display update does not require a reboot on a station still
using its original display.

If you monitor restarts, CPU load, Wi-Fi link rates or agent diagnostics,
[check your automations](../classe-300x/5-update-and-removal.md#check-existing-automations)
after updating.

Keys, **Configure > System and maintenance** and integration removal work as on the
Classe 300X, except that the Classe 100X has no
**Reload device display** or **Retry display patch** and has **Activate display pages** and **Restore
original display** instead:
[Classe 300X update and removal](../classe-300x/5-update-and-removal.md).

## Go Back to the Original Station

To remove only the pages, use [Restore original display](3-display.md#restore-the-original-display)
and keep the agent. To remove the agent too, stop calls and recordings
and keep the Home Assistant entry until the station restarts.

1. Turn off **Door station video and audio** and finish configuration. In **Settings > System > Repairs**, choose **Restore original call routing** if offered.
2. Choose **Configure > System and maintenance > Remove device agent**, check the station name and confirm
   **Remove the agent now**. Home Assistant reports when removal is scheduled.

The display pages and the call routing are only laid over the station's
original files while the agent runs. Removal deletes the agent and restarts
the station, which then runs with its original files. If it fails before the
agent's start entry is gone, it keeps the agent and starts it again; the
message says what went wrong. Removal is not a factory reset and does not
unroot the station.

The SIP account of the **Home Assistant media user** stays in the station's
call settings until the station is reset, as on the
[Classe 300X](../classe-300x/5-update-and-removal.md#remove-the-device-agent).

To remove the entry and the package from Home Assistant, follow
[Remove the integration](../classe-300x/5-update-and-removal.md#remove-the-integration).

**Back to the [overview](../../README.md#start-here)**
