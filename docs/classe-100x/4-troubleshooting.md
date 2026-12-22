# Classe 100X: Troubleshooting

**Step 4 of 5:** [1. Setup](1-setup.md) | [2. Use](2-use.md) | [3. Station display](3-display.md) |
**4. Troubleshooting** | [5. Update and removal](5-update-and-removal.md)

Start with **Settings > Repairs** for the affected monitor. For card,
call, sound, picture and network issues, see the
[Classe 300X troubleshooting](../classe-300x/4-troubleshooting.md); it
applies to the Classe 100X as well. A Repair's title starts with the name
of the station it belongs to; this page names the part after it.

If only the manufacturer's app rings, check the
[Smartphone forwarding setting and media readiness](../classe-300x/4-troubleshooting.md#the-card-shows-stream-instead-of-answer).
The option to ring both destinations depends on the station's call routing.

## Setup and Update

| Message | Meaning | Do this |
| --- | --- | --- |
| **This package does not support this station** | The package is not made for a Classe 100X, or the model could not be confirmed. Nothing was changed. | Install the current release. |
| Repairs: **Call routing was replaced by another tool** (`foreign_active_route`) | Another tool, for example BTicino Companion, replaced the station's call routing file. Nothing was written. The integration can no longer manage the call routing or check that ring calls reach Home Assistant. | Only a reflash of the station's firmware brings back the stock call routing. A reflash also removes the agent; SSH root access on the station is needed again to install it. Afterwards add the integration again with the station's address and tick **Install native agent on the C100X**; the existing entry takes over the new agent, and Home Assistant then sets up the media user. If you used the Home Assistant display pages, press **Activate display pages** on the device page after the install; they come back with one reboot of the C100X. |
| Repairs: **Call routing cannot be read** (`unsupported_active_route`) | The agent cannot read the station's call routing or finds one it does not know. Nothing was written. The integration can no longer manage the call routing or check that ring calls reach Home Assistant. | If it stays, report it with the integration's **Download diagnostics** file. |

## Start Over After a Failed Repair

If **Settings > Repairs** does not restore the station, back up Home Assistant
and export any visitor media you want to keep. Then follow the
[Classe 100X removal steps](5-update-and-removal.md#go-back-to-the-original-station):
remove the agent while its HA entry still exists. If removal fails, keep
the entry and follow the recovery instructions there.

After successful removal and restart, [delete only this station's HA entry](../classe-300x/5-update-and-removal.md#remove-the-integration).
Only uninstall and reinstall the integration package if needed and no other
station uses it. Follow [Setup](1-setup.md) to install the matching agent,
then check cards and automations. No factory reset is needed.

## Stream Shows No Picture

First let the other indoor screens go dark and try again. If video works
until a particular screen wakes, check the
[shared video channel](3-display.md#shared-video-channel) on that monitor.
If **Done** cannot restart it, check the connection, end any calls and
streams, then retry when the station is idle.

For other video failures, follow
[Stream Shows No Picture](../classe-300x/4-troubleshooting.md#stream-shows-no-picture)
and use **Download diagnostics** on the integration
right after the failed attempt. In the `video_bridge` section, `last_error`
names the step the start failed at and `last_error_at` says when (UTC);
`last_start_failure` and `station_dial` are explained there. Add the file to
a report.

## Home Assistant's Address and Certificate

Rings and events need an address the station can reach. To change it, open
**Reconfigure** on the integration. If Home Assistant already accepts HTTP
on your trusted network, you can enter its local `http://` address, for
example `http://192.0.2.10:8123`. If it accepts only HTTPS, use a host name
covered by its certificate, not an IP address.

**Station has no local https address for Home Assistant**

Set the internal URL under **Settings > System > Network**, for example
`https://ha.example.com:8123`. The external and Home Assistant Cloud URLs
are not selected automatically. If the internal URL has the same host name as
the external URL (DuckDNS or split DNS), enter it by hand as **Address of
Home Assistant for the C100X**. This address is used exactly as entered.
Once a usable address exists, the message disappears at the next check,
within about five minutes, or at once after reloading the integration.

**Station cannot reach Home Assistant over https**

Check that the station can resolve the name and connect to Home Assistant
on the specified port. The station may look names up in public DNS only.
This is proven on the C300X with firmware 1.7.19, whose DNS servers are fixed,
with no local DNS and no `.local` names; the C100X is not checked.
If the name resolves to your router's public address, the router needs
NAT loopback to reach Home Assistant from inside your network.

**Station does not trust Home Assistant's certificate**

Check the station's clock and the certificate's host name. Use a certificate
from a public certificate authority. The station rejects self-signed or
otherwise untrusted certificates.

The two delivery warnings clear within about five minutes of a successful
delivery. After a restart of the agent on the station, this message and the
"cannot reach Home Assistant over https" message disappear until the next
failed delivery shows them again.

## Display Pages

| Problem | Do this |
| --- | --- |
| No display settings, **Ringer volume**, **Ringer mute** or **Touch tone** | Expected until the pages are active. Press **Activate display pages** ([steps](3-display.md#activate-the-display-pages)). |
| The activation waits and does not reboot | The station reboots only when it has been idle for about two minutes, with no call, stream or sound. A call postpones it. |
| Repairs: **Display pages were rolled back** | The pages did not start after the reboot, so the station went back to its original display. Press **Activate display pages** again. If it rolls back again, report it with the diagnostics. |
| Repairs: **The station runs without the integration's changes** | Three starts in a row did not get the display running, so the station now starts with its original files ([details](../classe-300x/4-troubleshooting.md#the-station-keeps-restarting)). Run the Repair to start it with the changes again. |
| A notification is refused | The Classe 100X plays no tone and has no speaker or message LED. Send `display` without `sound_duration`. |
| No **Reload device display** button | Expected on the Classe 100X. |

## High Wi-Fi traffic when idle

If several monitors keep exchanging LLC-XID responses, check the
[optional Wi-Fi filter](../reference.md#wi-fi-filter-for-multiple-monitors).
Leave it off for ordinary connection problems.

## Stop and Go Back When

- the station reboots unexpectedly (the activation's own reboots are
  expected);
- a door call, a call in the manufacturer's app or a key on the station stops working;
- setup fails.

Do not repeat a failing installation, delete files of the agent or restart the station's
own programs. Go back as described in
[5. Update and removal](5-update-and-removal.md#go-back-to-the-original-station)
and report it in a [GitHub issue](https://github.com/memphi2/ha-bticino-c300x/issues)
with a photo of the screen, the versions and the diagnostics.

**Next: [5. Update and removal](5-update-and-removal.md)**
