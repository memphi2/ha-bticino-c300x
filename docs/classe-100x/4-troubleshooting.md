# Classe 100X: Troubleshooting

**Step 4 of 5:** [1. Setup](1-setup.md) | [2. Use](2-use.md) | [3. Station display](3-display.md) |
**4. Troubleshooting** | [5. Update and removal](5-update-and-removal.md)

This page lists problems that only occur on a Classe 100X. For the card,
calls, sound, picture and network, use the
[Classe 300X troubleshooting](../classe-300x/4-troubleshooting.md); it
applies to the Classe 100X as well. A Repair's title starts with the name
of the station it belongs to; this page names the part after it.

If only the manufacturer's app rings, check the
[Smartphone forwarding setting and media readiness](../classe-300x/4-troubleshooting.md#the-card-shows-stream-instead-of-answer).
Having a C100X alone does not establish that its configured smartphone route is supported.

## Setup and Update

| Message | Meaning | Do this |
| --- | --- | --- |
| **This package does not support this station** | The package is not made for a Classe 100X, or the model could not be confirmed. Nothing was changed. | Install the current release. |
| Repairs: **Call routing was replaced by another tool** (`foreign_active_route`) | Another tool, for example BTicino Companion, replaced the station's call routing file. Nothing was written. The integration can no longer manage the call routing or check that ring calls reach Home Assistant. | Only a reflash of the station's firmware brings back the stock call routing. A reflash also removes the agent; SSH root access on the station is needed again to install it. Afterwards add the integration again with the station's address and tick **Install native agent on the C100X**; the existing entry takes over the new agent, and Home Assistant then sets up the media user. If you used the Home Assistant display pages, press **Activate display pages** on the device page after the install; they come back with one reboot of the C100X. |
| Repairs: **Call routing cannot be read** (`unsupported_active_route`) | The agent cannot read the station's call routing or finds one it does not know. Nothing was written. The integration can no longer manage the call routing or check that ring calls reach Home Assistant. | If it stays, report it with the agent diagnostics. |

## Start Over After a Failed Repair

If **Settings > Repairs** does not restore the station, back up Home Assistant
and export any visitor media you want to keep. Then follow the
[Classe 100X removal steps](5-update-and-removal.md#go-back-to-the-original-station):
restore the original display if active, turn off **Home Assistant media user**,
and remove the agent while its HA entry still exists. If removal fails, keep
the entry and follow the recovery instructions there.

After successful removal and restart, [delete only this station's HA entry](../classe-300x/5-update-and-removal.md#remove-the-integration).
Only uninstall and reinstall the integration package if needed and no other
station uses it. Follow [Setup](1-setup.md) to install the matching agent,
then check cards and automations. No factory reset is needed.

## Stream Shows No Picture

Go through
[Stream Shows No Picture](../classe-300x/4-troubleshooting.md#stream-shows-no-picture)
first. If it still fails, use **Download diagnostics** on the integration
right after the failed attempt. In the `video_bridge` section, `last_error`
names the step the start failed at and `last_error_at` says when (UTC);
`last_start_failure` and `station_dial` are explained there. Add the file to
a report.

## Home Assistant's Address and Certificate

If Repairs shows **Station has no local https address for Home Assistant**,
Home Assistant answers only on `https://` (it serves its own certificate) and
the station knows no local address with a host name for it. An `https://`
address with an IP address fails the certificate check, and the external or
Home Assistant Cloud address is never used. Either:

- enter Home Assistant's address with a host name its certificate is valid
  for, for example `https://ha.example.com:8123`, as **Address of Home
  Assistant for the C100X** under **Configure > Connection to the C100X**, or
- set Home Assistant's internal URL (**Settings > System > Network**) to such
  a host name.

An internal URL with the same host name as the external URL (for example a
DuckDNS name or split DNS) is not used automatically either. To use it, enter
it by hand as **Address of Home Assistant for the C100X**: an address
entered there is used exactly as entered.

The station may look names up in public DNS only. This is proven on the C300X
with firmware 1.7.19, whose DNS servers are fixed, with no local DNS and no
`.local` names; the C100X is not checked. A public name is therefore the safe
choice; it leads to your router's public address, which must forward it back
to Home Assistant (NAT loopback). Once a usable address exists, the message
disappears at the next check, within about five minutes, or at once after
reloading the integration.

If Repairs shows **Station cannot reach Home Assistant over https**, the
station could not deliver to its `https://` address at all: the name was not
found, no connection came up or Home Assistant did not answer. Rings and
events do not arrive. The station may look names up in public DNS only (see
above), so a name known only in your network may not work, and a public name
needs NAT loopback on your router. Either:

- if Home Assistant also answers on `http://` in your network, enter its
  local `http://` address, for example `http://192.0.2.10:8123`, as **Address
  of Home Assistant for the C100X** under **Configure > Connection to the
  C100X**, or
- use a public host name with a valid certificate that reaches Home Assistant
  from the station.

The message disappears once the station delivers events again, at the latest
about five minutes later.

If Repairs shows **Station does not trust Home Assistant's certificate**, the
station rejected the certificate of the `https://` address it uses for Home
Assistant, and rings and events do not arrive. The station never accepts a
self-signed or otherwise untrusted certificate. Either:

- enter a local `http://` address, for example `http://192.0.2.10:8123`, as
  **Address of Home Assistant for the C100X** under **Configure > Connection
  to the C100X**, or
- give Home Assistant a certificate from a public certificate authority that
  is valid for the host name in that address (not for its IP address).

If Home Assistant answers only on `https://`, there is no local `http://`
address: use the certificate and a host name, not an IP address.

A wrong clock on the station has the same effect. The message disappears once
the station delivers events again, at the latest about five minutes later.
After a restart of the agent on the station, this message and the "cannot
reach Home Assistant over https" message disappear until the next failed
delivery shows them again.

## Display Pages

| Problem | Do this |
| --- | --- |
| No display settings, **Ringer volume**, **Ringer mute** or **Touch tone** | Expected until the pages are active. Press **Activate display pages** ([steps](3-display.md#activate-the-display-pages)). |
| The activation waits and does not reboot | The station reboots only when it has been idle for about two minutes, with no call, stream or sound. A call postpones it. |
| Repairs: **Display pages were rolled back** | The pages did not start after the reboot, so the station went back to its original display. Press **Activate display pages** again. If it rolls back again, report it with the diagnostics. |
| Repairs: **Display check failed at the station start** | The agent could not check the pending activation at start. Press **Restore original display**. If that fails, run the agent update Repair first. |
| A notification is refused | The Classe 100X plays no tone and has no speaker or message LED. Send `display` without `sound_duration`. |
| No **Reload device display** button | Expected on the Classe 100X. |

## Stop Testing When

- the station reboots unexpectedly (the activation's own reboots are
  expected);
- a door call, a call in the manufacturer's app or a key on the station stops working;
- setup fails.

Do not repeat a failing installation, delete backups or restart the station's
own programs. Go back as described in
[5. Update and removal](5-update-and-removal.md#go-back-to-the-original-station)
and report in [issue #51](https://github.com/memphi2/ha-bticino-c300x/issues/51)
with a photo of the screen, the versions and the diagnostics.

**Next: [5. Update and removal](5-update-and-removal.md)**
