# Classe 300X: Update and Removal

**Step 5 of 5:** [1. Setup](1-setup.md) | [2. Use](2-use.md) | [3. Station display](3-display.md) |
[4. Troubleshooting](4-troubleshooting.md) | **5. Update and removal**

**Updating to 4.0.0?** Keep the existing entry and make a Home Assistant
backup first. Allow time for a station restart. To remove the agent
instead, [do that before deleting the entry](#remove-the-device-agent).

## Update

1. Install the update offered by Marketplace or HACS. Restart Home Assistant
   if it asks you to.
2. Open **Settings > Repairs**. For each station showing **Device agent
   update required**, run that Repair and wait for it to finish. It updates
   the monitor using the saved maintenance key; no SSH is needed.
3. If Repairs offers **Core media hook is missing**, run it, then press
   **Reload device display**.
4. If Repairs offers **Add the Lovelace card**, run it. If the card
   still looks old, reload the browser page without cache.
5. Check **Media readiness**.
6. If you use [ring blueprints](2-use.md#blueprints), open each automation and
   check **Monitor** and the optional **Entrance**. Test a ring at each door.
7. Coming from 3.0.x? Follow the [3.1 migration guide](../migrate-to-3.1.md)
   before dismissing the migration notice in Repairs.

When upgrading from 3.7.0, the agent update keeps your settings and
restarts the station to restore the original system files. From 4.0.0
the agent applies its display and media changes in memory at startup.

The [Smart Home panel](panel-entities.md) belongs to the agent build: it has
no update of its own and changes only with the agent. Home Assistant loads
it into the station's memory when it is switched on or opened; nothing is
written to the station. **Device agent status** shows `panel_version` (the agent's
version), `panel_sha256` (the first 12 digits of its SHA-256) and
`panel_loaded` (the agent holds it in memory).

### Check Existing Automations

- **Notifications:** use `notify.send_message` with the monitor's notify
  entity. For speech, LED or wake options use [send_alert](2-use.md#notifications-on-the-station).
- **Calls:** use [stop_doorbell_video](../reference.md#actions) instead of
  the stop button. For `unlock_call`, pass the door button and call ID.
  For picture adjustments choose the live camera. For video messages and
  voice memos, use `play_message` with the message type and media player.
- **Blueprints:** replace the separate phrase decision automation with
  the check in **BTicino Ring capture**. Keep only one automation that
  answers a given ring. [Review the blueprint inputs](2-use.md#blueprints).
- **Maintenance:** replace switch-based workflows with confirmed actions
  under **System and maintenance**. Access and display settings are under
  **Calls and forwarding** and **Display**. On a new installation, enable the text and
  voice memo sensors and delete buttons only if you use them.

- **MQTT:** replace actions on the old Native and Legacy switches with
  `select.select_option` on **MQTT bridge**. Enable the select on the device
  first if needed. Choose `native` (Agent's own), `legacy` or `off`. One
  selection replaces both switches.
- **Monitoring:** replace **Device load** with the load attributes of
  **Device CPU**. For station restarts, use **Station started**. For an
  agent restart, check `agent_started_at` instead of `agent_uptime_seconds`.
  **Flash writes since start** counts writes since the station last booted
  and is disabled by default on new installations.
- **Wi-Fi:** replace **Wi-Fi link rate** with the `transmit_rate_mbps`
  attribute of **Wi-Fi signal**. Its `receive_rate_mbps` attribute shows
  the other direction. Enable **Wi-Fi signal** first.
- **Agent health:** keep **Device agent status** for automations. For the
  details previously shown by **Device agent diagnostics**, use **Download
  diagnostics** on the integration and look under `agent_write_diagnostics`.
- **Display and media:** remove conditions that rely on backup files for
  display or firewall changes. Check the current patch status instead.

### Beta Versions

Choose a pre-release only when you want to test it.

1. Make a Home Assistant backup and read the beta's release notes.
2. In Marketplace, turn on **Pre-release** for this repository. In HACS, open
   **Redownload**, enable beta versions and pick the beta.
3. Follow the [update steps](#update), including the agent update Repair.

## Keys and Access

Setup creates two keys: the **Access key** for daily use and the
**Maintenance key** for updates and repairs. Home Assistant keeps both.

- **Change a key:** **Reconfigure** on the integration. An empty field keeps
  the saved key.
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

## System and Maintenance

As a Home Assistant administrator, open **Configure > System and maintenance**
on the station entry. **Access and security** contains SSH and authentication.
**Network** contains mDNS and firewall settings. Choose **Done** to apply changes.
Display recovery and routing cleanup appear in **Settings > System >
Repairs** only when needed.

| Action | Use |
| --- | --- |
| **SSH** | Starts or stops SSH on the station. If another tool runs SSH, use that tool instead. Turn SSH off again after use. |
| **API and maintenance access** | Keep **Keys required** selected. Allow access without keys only temporarily for recovery on a trusted network. |
| **Agent mDNS discovery** | Keep it on, so Home Assistant finds the station at a new address. |
| **Firewall > IPv4**, **IPv6** | Open the station's firewall for the agent. Repairs turns on what is needed. Turn IPv6 on only if Home Assistant reaches the station over IPv6. |
| **Restore original call routing** | Removes the extra Home Assistant recipient for smartphone forwarding, the call routing change and the account's name on the display. It also disables automatic setup. The SIP account stays (see [below](#remove-the-device-agent)). To set up access again, use **Configure > Calls and forwarding**. |
| **Retry display patch** | Retries the enabled display pages after a failed start. To turn pages on or off, use **Configure > Display**. |
| **Remove device agent** | See [below](#remove-the-device-agent). |

These controls remain on the device page:

| Entity | Use |
| --- | --- |
| **MQTT bridge** | Local MQTT: **Off**, **Agent's own** or **Legacy**. Only one runs at a time; anything but **Legacy** keeps fquinto's old bridge off. |
| **Reboot**, **Restart device agent**, **Reload device display** | Restart the station, the agent or the display. |

Starting Home Assistant only applies your saved settings to the station
again (door level, media user, a pending display setting) and, after a new
installation on `1.7.19` or `2.0.2`, the one PCMU switch with its restart.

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

- **On the station:** without step 2 the agent, its keys and the changes it
  keeps stay. The station may still try to reach Home Assistant. Deleting the entry
  does not revoke the agent's keys.
- **Visitor images:** under `<HA media root>/c300x/snapshots/`; they are no
  longer cleaned up. A new entry does not take over the old images.
- **Recordings:** check `c300x/` in your Home Assistant media folder
  (usually `/media/c300x/`), including `captures/` and `analysis/`. Remove
  the station's clips, pictures and transcripts separately. Other stations
  may share the same folder.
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
2. Turn off **Door station video and audio** and finish configuration. In **Settings > System > Repairs**, choose **Restore original call routing** if offered.
3. Choose **Configure > System and maintenance > Remove device agent**, check the station name and confirm
   **Remove the agent now**.
4. Home Assistant reports when removal is scheduled. Keep the entry until
   the station restarts.

What it does:

- stops the agent and takes the smartphone forwarding to Home Assistant out of
  the station's call settings;
- gives fquinto's old MQTT bridge (`/etc/tcpdump2mqtt/TcpDump2Mqtt`) its start
  rights back; its start link stays as the **MQTT bridge** select left it;
- deletes the agent's start entry and the agent folder with its keys
  (`config.json`) and the changes it keeps;
- starts SSH, so you can still reach the station;
- restarts the station. The display pages, the call routing, the codec, the
  camera and firewall changes were only laid over the original files while
  the agent ran; after the restart the station runs with its original files.

It is not a factory reset and does not unroot the station. It does not touch
Home Assistant media or backups.

The SIP account of the **Home Assistant media user** is written into the
station's own call settings in `/etc/flexisip/users/`: the account with a
hashed password in `users.db.txt`, its line in `accounts.txt` and its entry
in `route_int.conf`. Neither turning the media user off nor the removal
deletes them; they stay until the station is reset.

If a step fails before the start entry is gone, the removal stops, keeps the
agent and starts it again so you can retry; the message says what went wrong.
After that point the station restarts in any case and starts as delivered,
even if some files of the agent could not be deleted.

**Back to the [overview](../../README.md#start-here)**
