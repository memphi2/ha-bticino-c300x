# Classe 100X: Update and Removal

**Step 5 of 5:** [1. Setup](1-setup.md) | [2. Use](2-use.md) | [3. Station display](3-display.md) |
[4. Troubleshooting](4-troubleshooting.md) | **5. Update and removal**

This page explains how to update a Classe 100X and how to bring the station
back to its original state.

## Update

1. Install the update offered by Marketplace or HACS. Restart Home Assistant
   if it asks you to.
2. Open **Settings > Repairs** and run **Device agent update required**. It
   updates the agent and its display files with the saved maintenance key;
   no SSH is needed.
3. If Repairs offers **Add the Lovelace card**, run it. If the card
   still looks old, reload the browser page without cache.
4. Check **Media readiness**.
5. When updating from 3.0.x to 3.1, follow the [3.1 migration guide](../migrate-to-3.1.md)
   to check automations and blueprints, then ignore the migration notice in Repairs.

Updating the integration alone does not change the station: always run the
agent update Repair.

If the display pages are active and the update brings newer pages, the
station reboots once after about two minutes of idle time, never during a
call. A station with its original display is not rebooted.

Only packages made for the Classe 100X update it; Home Assistant and the agent
refuse any other. Never go back to a release older than the joint Classe
300X/100X package (`3.0.0`), and never use the SSH installer of such a
release on a Classe 100X.

Keys, maintenance switches, going back from 3.1 to 3.0.x and the integration
removal work as on the Classe 300X, except that the Classe 100X has no
**Reload device display** and has **Activate display pages** and **Restore
original display** instead:
[Classe 300X update and removal](../classe-300x/5-update-and-removal.md).

## Go Back to the Original Station

Do these steps in order:

1. If the display pages are active, press **Restore original display** and
   wait for the reboot.
2. Turn off **Home Assistant media user**. The original call routing program
   comes back from its backup; the added user lines stay. Home Assistant
   remembers this choice when the station entry reloads.
3. If Home Assistant asks for a station reboot, press **Reboot** and wait
   for the station to reconnect. Restarting just the agent is not enough.
4. Enable **Remove device agent** on the device page and press it.

Removal first checks that the display files and the call routing program are
the originals, or restores them from their backups. If that fails, it stops
before deleting anything and does not reboot. Removal is not a factory reset
and does not unroot the station. Removal on a Classe 100X is in test.

If removal fails and you have to put files back by hand, follow
[Manual recovery](../c100x-backup.md#manual-recovery).

To remove the entry and the package from Home Assistant, follow
[Remove the integration](../classe-300x/5-update-and-removal.md#remove-the-integration).

**Back to the [overview](../../README.md#start-here)**
