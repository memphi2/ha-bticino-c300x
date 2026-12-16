# Classe 300X: Update and Removal

**Step 5 of 5:** [1. Setup](1-setup.md) | [2. Use](2-use.md) | [3. Station display](3-display.md) |
[4. Troubleshooting](4-troubleshooting.md) | **5. Update and removal**

This page explains how to update, how to handle the agent's keys and how to
remove the integration and the device agent.

## Update

1. Install the update offered by Marketplace or HACS. Restart Home Assistant
   if it asks you to.
2. Open **Settings > Repairs** and run **Device agent update required**. It
   updates the agent and its display files with the saved maintenance key;
   no SSH is needed.
3. If Repairs offers **Core media hook is missing**, run it, then press
   **Reload device display**.
4. If Repairs offers **Add the Lovelace card**, run it. If the card
   still looks old, reload the browser page without cache.
5. Check **Media readiness**.
6. When updating from 3.0.x to 3.1, follow the [3.1 migration guide](../migrate-to-3.1.md)
   to check automations and blueprints, then ignore the migration notice in Repairs.

Updating the integration alone does not change the station: always run the
agent update Repair.

### Beta Versions

Choose a pre-release only when you want to test it.

1. Make a Home Assistant backup and read the beta's release notes.
2. In Marketplace, turn on **Pre-release** for this repository. In HACS, open
   **Redownload**, enable beta versions and pick the beta.
3. Follow the [update steps](#update), including the agent update Repair.

To return to stable within the same line, select the stable version
and run the agent update Repair again. To return from 3.1 to 3.0.x, follow
[Going back from 3.1 to 3.0.x](#going-back-from-31-to-30x). A Home Assistant
backup does not restore the agent on the station.

### Going Back from 3.1 to 3.0.x

3.1 stores the station's entry in a form that 3.0.x cannot load. To go back,
restore the Home Assistant backup made before the update, then run the agent
update Repair. It installs the 3.0 agent again over SSH and asks for the SSH
login.

### Going Back to 2.10.0 or Older

No release before 3.1 can load the 3.1 entry either: restore the Home
Assistant backup made before the update, as
[above](#going-back-from-31-to-30x).

A **Door level** above Stock replaces the station's audio script and also
makes calls in the manufacturer's app louder. Set it to **Stock**, or remove the
agent, before you pick the older release and run the agent update Repair
again.

### Going Back on Firmware 3.0.6

Before going back to a release older than 2.10.0, remove the display pages
completely over SSH:
`/home/bticino/cfg/extra/c300x-native-agent/qml_patch.sh restore-all`. Its
last line must contain `"qt5_overlay":"off"`. Older releases cannot remove
the pages, and the agent update refuses an older agent with
`qt5_recovery_required` until then.

## Keys and Access

Setup creates two keys: the **Access key** for daily use and the
**Maintenance key** for updates and repairs. Home Assistant keeps both.

- **Change a key:** **Configure > Connection to the C300X**. An empty field
  keeps the saved key.
- **Key rejected:** Home Assistant asks for the current keys. A rejected
  maintenance key only blocks updates and repairs; calls, video and the door
  keep working.
- **Keys lost:** in the key dialog, tick **I do not have the keys: reinstall
  the agent**. Home Assistant reinstalls the agent over SSH with new keys. The
  old keys stop working; display pages and settings on the station stay.
- **After a factory reset:** use the existing station entry when recovering
  the agent. Its saved Wi-Fi hardware address can identify the monitor even
  after its keys are gone. If Home Assistant only knows the shared USB
  address, it cannot identify that monitor and does not overwrite it.
- **New webhook secret:** **Reconfigure > Rotate shared secret**.

## Maintenance Switches and Buttons

These entities on the device page change the station. All of them except
**Reboot**, **Restart device agent** and **Reload device display** are
disabled by default; enable them only when you need them.

| Entity | Use |
| --- | --- |
| **SSH** | Starts or stops SSH on the station. If another tool runs SSH, it shows on and cannot be switched. Switch it off again after use. |
| **Agent noAuth**, **Agent noAuth maintenance** | Recovery only. Keep them off. |
| **Agent mDNS discovery** | Keep it on, so Home Assistant finds the station at a new address. |
| **API firewall patch**, **IPv6 firewall patch** | Open the station's firewall for the agent. Repairs turns on what is needed. Turn IPv6 on only if Home Assistant reaches the station over IPv6. |
| **Home Assistant media user** | Sets up or restores call routing for Home Assistant. The switch also saves your choice. Turning it off removes the extra Home Assistant recipient for smartphone forwarding. |
| **Native MQTT bridge**, **Legacy MQTT bridge** | Local MQTT. **Legacy MQTT bridge** off keeps fquinto's old bridge off. |
| **Reboot**, **Restart device agent**, **Reload device display** | Restart the station, the agent or the display. |
| **Remove device agent** | See [below](#remove-the-device-agent). |

Starting Home Assistant only applies your saved settings to the station
again (door level, media user, a pending display setting) and, after a new
installation on `1.7.x` or `2.0.2`, the one PCMU switch with its restart.

## Remove the Integration

Removing the Home Assistant entry, removing the integration package and
removing the device agent are **separate operations**. Deleting the entry
does not uninstall the device agent and does not reset the station.

1. Make a Home Assistant backup before removing configuration
   ([backups](https://www.home-assistant.io/common-tasks/general/backups/)).
   Export visitor images and recordings you want to keep, and check that your
   backup actually includes their media storage. A Home Assistant backup is
   not a backup of the station.
2. Stop streams and recordings, and turn off automations that use the station.
   If you also want to [remove the device agent](#remove-the-device-agent), do
   that now, while its button still exists.
3. Go to **Settings > Devices & services**, open **BTicino C300X/C100X**, choose the
   three-dot menu of the entry, then **Delete**
   ([official steps](https://www.home-assistant.io/common-tasks/general/#removing-an-integration-instance)).
   With several stations, check the entry name.
4. Remove cards, dashboard views and automations that used the station.
   Blueprints are not removed automatically.
5. Only when no other station entry still uses it, uninstall the package:
   - **Marketplace (HA 2026.11+):** **Settings > Marketplace**, open BTicino
     C300X, three-dot menu, **Uninstall**
     ([official steps](https://www.home-assistant.io/integrations/marketplace/#uninstalling-a-repository)).
   - **HACS:** open BTicino C300X/C100X, three-dot menu, **Remove**, then restart
     Home Assistant
     ([official steps](https://www.hacs.xyz/docs/use/repositories/dashboard/#removing-a-repository)).
   - **Manual installation:** stop Home Assistant and delete only
     `custom_components/bticino_c300x`.

### Data That Stays

- **On the station:** without step 2 the agent, its keys, patches and backups
  stay. The station may still try to reach Home Assistant. Deleting the entry
  does not revoke the agent's keys.
- **Visitor images:** under `<HA media root>/c300x/snapshots/`; they are no
  longer cleaned up. A new entry does not take over the old images.
- **Recordings:** under `/media/c300x/`, with their sound, pictures and
  transcripts in `captures/` and `analysis/`. Delete the whole folder to
  remove what visitors said.
- **Settings file:** `.storage/bticino_c300x.snapshots.<entry_id>` can remain.
  Do not edit `.storage` while Home Assistant is running.
- **History and blueprints:** Home Assistant's history and the copied
  blueprints stay; removing the package does not purge them.
- **Backups:** older Home Assistant backups still contain the keys and media.
  Removing files does not erase older backup copies.

## Remove the Device Agent

**Remove device agent** writes to the station and restarts it. It is not the
same as deleting the entry. Use it only when you want the agent gone.

1. Choose a time with no active call or recording.
2. Turn off **Home Assistant media user**. If the switch is hidden, enable
   it on the device page first.
3. If Home Assistant asks for a station reboot, press **Reboot** and wait
   for the station to reconnect. Restarting just the agent is not enough.
4. Enable the **Remove device agent** button on the device page and press it.
5. Keep the Home Assistant entry until the removal reports its result.

What it does:

- restores the original display files, the original call routing and the
  firewall rules;
- deletes the agent folder with its keys (`config.json`) and, on success, its
  backups;
- starts SSH, so you can still reach the station;
- restarts the station;
- gives fquinto's old MQTT bridge (`/etc/tcpdump2mqtt/TcpDump2Mqtt`) its start
  rights back; its start link stays as the **Legacy MQTT bridge** switch left
  it.

It is not a factory reset and does not unroot the station. It does not touch
Home Assistant media or backups.

If a step fails, the removal stops and keeps the agent and its backups. Steps
that already ran are not always undone. In most cases it starts the agent
again so you can retry; the message says what to do. Do not delete recovery
files by hand.

**Back to the [overview](../../README.md#start-here)**
