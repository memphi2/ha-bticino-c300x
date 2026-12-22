# Classe 300X: Troubleshooting

**Step 4 of 5:** [1. Setup](1-setup.md) | [2. Use](2-use.md) | [3. Station display](3-display.md) |
**4. Troubleshooting** | [5. Update and removal](5-update-and-removal.md)

If you can see live video but cannot take a call, check
[forwarding](#the-card-shows-stream-instead-of-answer). If video fails
only when another display wakes, check the [shared channel](3-display.md#shared-video-channel).

Start every check with the **Media readiness** sensor and **Settings >
Repairs**. A Repair's title starts with the name of the station it belongs
to, for example **BTicino C300X: Device agent update required**; this page
names the part after the station name.

## Media Readiness

| State | Meaning | Do this |
| --- | --- | --- |
| Ready | No media problem was detected. | Use the card. |
| Warning | A check needs attention. | Read the `warnings` attribute. For a forwarding warning, [check where calls go](#the-card-shows-stream-instead-of-answer). |
| Blocked | Something needed is missing. | Open **Settings > Repairs** and run the fix. |
| Unavailable | Home Assistant cannot reach the agent. | Check that the station is on and its address is right ([address changed](#the-station-has-a-new-address)). |

For a firewall failure, open the sensor attributes: `firewall_blocked_ports`
lists the protocol and port, for example `UDP 40004` for talkback. An
unreadable rule is not proof of a blocked port. The check does not place
a call or test the network between Home Assistant and the station.

The `failed_checks` attribute names what is missing:

| Check | Fix |
| --- | --- |
| `agent_reachable` | Check the address, port and keys. Restart or update the agent. |
| `capabilities`, `rtsp`, `startup` | Run **Device agent update required** if Repairs offers it, else **Media setup checks failed**. |
| `firewall`, `talkback_rtp` | Run **Media setup checks failed** in Repairs. If Repairs shows **Firewall rule blocks the media ports** instead, a rule of your own in the station's firewall boot script comes before the integration's rules and closes the ports; **Configure > System and maintenance > Network > Firewall > IPv4** cannot change that. Remove or limit that rule. |
| `homeassistant_user`, `device_routing` | Run **Media user setup required** in Repairs. |
| `active_route` | Nothing to run: Home Assistant does not change the station's call routing. Follow **Call routing was replaced by another tool** or **Call routing cannot be read** in Repairs ([below](#the-card-shows-stream-instead-of-answer)). |
| `callback_url` | Fix the address of Home Assistant ([below](#events-or-display-pages-do-not-reach-home-assistant)). |

After a Repair that changes the station, wait until it is done and check
readiness again.

## Stream Shows No Picture

First let the other indoor screens go dark and try again. If video works
until a particular screen wakes, check the
[shared video channel](3-display.md#shared-video-channel) on that monitor.
If **Done** cannot restart it, check the connection, end any calls and
streams, then retry when the station is idle.

1. **Door station video and audio** is on under **Configure > Calls and forwarding**.
2. Media readiness is Ready, or Warning about forwarding only.
3. No other viewer or recording uses the camera. Press **Stop doorbell
   video** on the device page, then try again.
4. Right after an agent update, reload the integration once.
5. If Repairs shows **Outdoor unit at address ... does not answer the
   station camera**, follow it
   ([below](#outdoor-units-and-events)).
6. On a network with VLANs or IPv6, try another
   [connection path](../reference.md#connection-paths-for-the-live-picture),
   then close the stream and open it again.
7. If it still fails, use **Download diagnostics** on the integration right
   after the failed attempt. In the `video_bridge` section, `last_error`
   names the step the start failed at and `last_error_at` says when (UTC).
   `last_error` is empty again after the next start of any camera;
   `last_start_failure` keeps the failed start of the station camera
   (`station`) and of an outdoor unit's or named camera's own view (`fixed`)
   with its bus address until such a start works, and `station_dial` is the
   address the station camera calls. Add the file to a report.

## The Card Shows Stream Instead of Answer

The card shows **Answer** only when Home Assistant can take the call.
A **Station ring** event alone does not confirm this.

1. For HA-only answering, set **Forwarding** to **Home Assistant**.
   To keep the manufacturer's app as well, use **Smartphone** and the
   [extra HA recipient](2-use.md#ring-both-destinations). Smartphone alone
   does not send an answerable call to HA.
2. Check **Media readiness**. The `forwarding_homeassistant` attribute
   should be true. Resolve any `homeassistant_user` or `device_routing`
   failure in **Settings > Repairs**.
3. Test with a new ring, not an already open call.

If Smartphone forwarding works but the card does not offer **Answer**,
check that HA media access is enabled and the station's routing is supported.
Saving the preference is not proof that the route was applied. Do not edit
the station's routing files by hand. Turning the option off disarms HA's
Smartphone-mode receiver; a previously registered SIP contact can still
appear in the station's cache.

If Repairs shows **Call routing was replaced by another tool** (media
readiness: `active_route`, diagnostics: `foreign_active_route`), another tool,
for example BTicino Companion, replaced the station's call routing file. The
integration does not change it, so the media user cannot be set up, and the
integration can no longer manage the call routing or check that ring calls
reach Home Assistant. Only a reflash of the station's
firmware brings back the stock call routing. A reflash also removes the agent;
SSH root access on the station is needed again to install it. Afterwards add
the integration again with the station's address and tick **Install native
agent on the C300X**. The existing entry takes over the new agent, and Home
Assistant then sets up the media user. If the display pages were on, Repairs
then offers **Display pages still have to be applied**;
run it to bring them back.

If Repairs shows **Call routing cannot be read** (media readiness:
`active_route`, diagnostics: `unsupported_active_route`), the agent cannot read
the station's call routing or finds one it does not know. The media user cannot
be set up, and the integration can no longer manage the call routing or check
that ring calls reach Home Assistant. If it stays, report
it with the integration's **Download diagnostics** file.

## Answer Fails

1. Close old browser windows with the card.
2. Make sure no ring recording runs at the same time.
3. Reload the integration if the card was open during an agent update.

## Talking Does Not Work

- Open Home Assistant over HTTPS or Home Assistant Cloud and allow the
  microphone in the browser.
- From a phone notification, open the card and answer there.
- Talking in Home Assistant's own camera view needs the option **Talk through
  the Home Assistant camera view** and **Two-way audio** in **Settings >
  System > Labs**. Answer in the card first.

## Sound Is Too Quiet or Too Loud

**On the monitor:** use **Outdoor call volume** for door calls or **Indoor
call volume** for intercom calls, if available. **Ringer volume** changes
the ringtone, not the conversation.

**In Home Assistant:** adjust **Door level** and **Fine adjustment (dB)**
under **Configure > Audio > Levels and talking**
([details](2-use.md#door-level-and-fine-adjustment)). For clearer sound,
choose **PCMU** under **Configure > Audio > Audio codec** if available.

A [transcript](2-use.md#transcription) that stays empty or makes no sense can
have the same cause: speech-to-text needs a clear voice. Raise **Door level**,
for example to +12 dB, and make a new recording.

If the station restarts during a PCMU stream, report it. On `1.7.19` and
`2.0.2`, switch back to **Speex**. Firmware `3.0.6` has no codec setting.

## Picture Problems

| Problem | Try |
| --- | --- |
| Blurry or blocky | Under **Configure > Video**, raise the bit rate for the [stream in use](2-use.md#camera-quality). |
| Grey blocks or stalls | Lower the bit rate. |
| Jerky | Raise the frame rate. |
| Top and bottom cut off on High | Try 704x576 in **Camera quality (High)**. |
| 960x576 not offered | It needs the exact media program of `1.7.19` or `2.0.2`. Do not force it. |
| No change after saving | The station must restart first. Wait, then open a new stream. |
| Visitor image squeezed or with bars | Under **Configure > Video > Visitor images**, try 800 x 480 or 400 x 240. Old images stay as they are. |

## Home Call Looks Connected Too Early

Home Call is audio only. If the display rang but nobody answered, hang up in
Home Assistant once. If the next stream fails, stop it and check readiness.

## Recording Fails

- With **Include audio** a recording answers the ring call; without a ring it
  fails. Use `capture_mode: on_demand` for a recording without a ring.
- A recording without a ring needs the camera free: close your live view.
- Only one recording per station at a time.
- Files must go below `/media/c300x/`.

## Assist

| Problem | Why, and what to do |
| --- | --- |
| No **Assist satellite** and no **Talk to Assist** | The agent reports no microphone on this station, or there is no **Speaker**. A Classe 100X has no Assist. |
| **Talk to Assist** is refused | The message says why: the station still listens or answers, plays a sound, rang less than a minute ago, shows a camera view or runs a call. Try again when it is over. |
| The house symbol opens the **Integration** tab | The symbol has its yellow mark (Home Assistant not reachable), or the station has no Assist. |
| The house symbol is not the talk key although the station has Assist | It is the talk key only when the assistant selected with **Assistant** (without the select: the preferred one) has speech-to-text and text-to-speech; otherwise it opens the **Integration** tab. Set both for the assistant under **Settings > Voice assistants**; the symbol follows the next time the home page is shown. |
| Nobody can tell when to speak | Turn on **Listening tone**. |
| The station stops listening too early or too late | Change **Finished speaking detection**. |
| The answer comes late or not at all | The answer waits until the station has its sound path back, a few seconds after a door call. Check the assistant in Home Assistant under **Settings > Voice assistants**; its debug view shows each run. |

How the last capture ended: the **Assist satellite** attribute `last_result`
([values](../reference.md#assist-satellite)).

## Outdoor Units and Events

| Problem | Why, and what to do |
| --- | --- |
| The unit's **Doorbell ring event** fires later than the **Station ring** | The unit's event waits until the station names the calling unit (about 0.3 s, at most 1 s). For the fastest reaction use the **Station ring**. |
| A ring shows at the default unit, but **Open door** is disabled | After one second without a caller address, the default unit stands in for display only (`attribution`: `default_fallback`). This does not authorize its lock, even in a single-entrance setup. If the station later identifies the caller, the matching pinned card can offer **Open station call**. |
| No **Door contact** sensor | It appears only on a unit wired with a door contact, with the unit's first door message. |
| **Door contact** is unknown | After an agent restart the state is unknown until the door opens or closes again. |
| Repairs: **Outdoor unit at address ... does not answer the station camera** | The station asked the outdoor unit at that bus address for its picture and the unit did not answer, so the station camera shows no picture. Either no outdoor unit has this address, or the unit was not reachable or was busy with another call. Check the outdoor unit's address in the station's configuration and that the unit has power and is connected to the bus. For about a minute after the failed start, the card and `activate_doorbell_video` say that the outdoor unit did not answer and send nothing to the station. The message names the time of the failed start and disappears once the station camera shows a picture again. |
| An old outdoor unit device stays | Delete it on its device page once the station no longer reports the unit. |
| `answer_call` or `hangup_call` is refused | The `call_id` belongs to a call that is over or no longer current, or the target is an outdoor unit and the current call is another unit's (also without `call_id`). Right after a ring the unit target waits until the station has named the calling unit. Nothing was sent to the station. |
| `hangup_call` says "The station is busy with a call" | No one rang, and the view runs on the station's display or in the manufacturer's app: Home Assistant ends only a view it started. End the view where it runs. Nothing was sent to the station. |

## The Station Has a New Address

When the station gets a new IPv4 address, Home Assistant finds it again by
itself. That can take about 15 minutes; meanwhile readiness shows
Unavailable.

Enter the new address yourself with **Reconfigure** on the integration when:

- you entered a host name or an IPv6 address;
- **Configure > System and maintenance > Network > Agent mDNS discovery** is off;
- the log says the station "did not prove the saved identity": check that it
  is your station and that the access key is right;
- you do not want to wait.

A DHCP reservation in your router avoids this.

## Events or Display Pages Do Not Reach Home Assistant

The station sends rings and display requests to the **Address of Home
Assistant for the C300X**. Empty is right for most homes.

If Repairs shows **Callback URL is not usable by the device agent**,
run it and accept the suggested address, or enter one yourself with
**Reconfigure** on the integration:

- Use an address the station can reach directly, for example
  `http://192.0.2.10:8123`.
- Do not use `homeassistant.local`, `localhost` or an internet-only address.
- `https://` needs a trusted certificate for that host name. Display picture
  tiles need `http://`.

HTTPS for your browser does not need HTTPS here. With the field empty, the
station uses Home Assistant's internal URL (**Settings > System > Network**),
never the external or Home Assistant Cloud address. If that URL starts with
`https://` and names a host, not an IP address, the station uses HTTPS
automatically after a restart of its service; an `https://` internal URL with
an IP address is not used.

If Repairs shows **Station has no local https address for Home Assistant**,
Home Assistant answers only on `https://` (it serves its own certificate) and
the station knows no local address with a host name for it. An `https://`
address with an IP address fails the certificate check, and the external or
Home Assistant Cloud address is never used. Either:

- enter Home Assistant's address with a host name its certificate is valid
  for, for example `https://ha.example.com:8123`, as **Address of Home
  Assistant for the C300X** with **Reconfigure** on the integration, or
- set Home Assistant's internal URL (**Settings > System > Network**) to such
  a host name.

An internal URL with the same host name as the external URL (for example a
DuckDNS name or split DNS) is not used automatically either. To use it, enter
it by hand as **Address of Home Assistant for the C300X**: an address
entered there is used exactly as entered.

The station may look names up in public DNS only. This is proven on the C300X
with firmware 1.7.19, whose DNS servers are fixed, with no local DNS and no
`.local` names; the other firmwares are not checked. A public name is
therefore the safe choice; it leads to your router's public address, which
must forward it back to Home Assistant (NAT loopback). Once a usable address
exists, the message disappears at the next check, within about five minutes,
or at once after reloading the integration.

If Repairs shows **Station cannot reach Home Assistant over https**, the
station could not deliver to its `https://` address at all: the name was not
found, no connection came up or Home Assistant did not answer. Rings and
events do not arrive. The station may look names up in public DNS only (see
above), so a name known only in your network may not work, and a public name
needs NAT loopback on your router. Either:

- if Home Assistant also answers on `http://` in your network, enter its
  local `http://` address, for example `http://192.0.2.10:8123`, as **Address
  of Home Assistant for the C300X** with **Reconfigure** on the integration,
  or
- use a public host name with a valid certificate that reaches Home Assistant
  from the station.

The message disappears once the station delivers events again, at the latest
about five minutes later.

If Repairs shows **Station does not trust Home Assistant's certificate**, the
station rejected the certificate of that `https://` address, and rings and
events do not arrive. The station never accepts a self-signed or otherwise
untrusted certificate. Either:

- enter a local `http://` address, for example `http://192.0.2.10:8123`, as
  **Address of Home Assistant for the C300X** with **Reconfigure** on the
  integration, or
- give Home Assistant a certificate from a public certificate authority that
  is valid for the host name in that address (not for its IP address).

If Home Assistant answers only on `https://`, there is no local `http://`
address: use the certificate and a host name, not an IP address.

A wrong clock on the station has the same effect. The message disappears once
the station delivers events again, at the latest about five minutes later.
After a restart of the agent on the station, this message and the "cannot
reach Home Assistant over https" message disappear until the next failed
delivery shows them again.

## Display Problems

If **Star key** is unavailable, check **Display patch** and the station's
Repairs. If a single tap runs your automation twice, filter the
[Star key event](2-use.md#star-key) for `pressed` or `released`, not both.
Turning off the default action does not filter events.

For a suspected reboot, check **Station started** on the device page.
Restarting the display alone does not restart the station.

| Problem | Do this |
| --- | --- |
| **Display brightness** is unavailable | Wake the monitor locally and check **Screen on**. The control needs a confirmed, lit screen. It cannot turn the screen on. |
| The Visitors page is missing | Check **Show visitors on the monitor**. The page needs at least one visit and is hidden while [renderer mode](3-display.md#home-assistant-dashboard) is on. |
| Repairs: **Display pages still have to be applied** | Run it. The display goes dark and restarts. |
| Repairs: **The station runs without the integration's changes** | Three starts in a row did not get the display running, so the station now starts with its original files ([details](#the-station-keeps-restarting)). Run the Repair to start it with the changes again. |
| Repairs: **Display pages are not available** | The agent does not know this display. The station keeps its original display; report it. |
| The house symbol has a yellow mark | The station cannot reach Home Assistant. Open the **Integration** tab for the reason ([list](3-display.md#integration-tab)). |
| A display page the integration does not know (another firmware) | The Display patch stops instead of guessing and the display stays as delivered. Report it. |

## The Station Keeps Restarting

The agent lays the display pages, the call routing, the codec and the camera
settings over the station's files at every start. If three starts in a row do
not get the display running, the next start uses the station's original files
and the agent keeps its changes off. The station then works as delivered,
without the Home Assistant pages, the ring to Home Assistant and the codec and
camera settings; your settings are kept.

Home Assistant shows the Repair **The station runs without the integration's
changes**. Before you run it, open
[an issue](https://github.com/memphi2/ha-bticino-c300x/issues) with the
diagnostics. The Repair restarts the station with the changes; if the display
does not come up again, the station goes back to its original files by
itself.

## Update or Removal Reports an Error

Do not delete files of the agent by hand and do not force the step. Run the
agent update Repair again; an update cut off by a power loss is finished or
undone by the next one. If removal fails, the agent starts again so you can
retry; follow the message.

## Start Over After a Failed Repair

Try **Settings > Repairs** first. If you still cannot use the station and want
a clean installation, no factory reset is needed:

1. Back up Home Assistant and export any visitor images or recordings you want
   to keep. Stop calls and recordings.
2. [Remove the device agent](5-update-and-removal.md#remove-the-device-agent)
   **before deleting the HA entry**. Wait for removal to succeed and the
   station to restart. If removal fails, keep the entry, read the message and
   try again.
3. [Delete only this station's HA entry](5-update-and-removal.md#remove-the-integration).
   Reinstall the integration package only if needed and no other station uses it.
4. Follow [Setup](1-setup.md) to add the station and install the agent bundled
   with the integration. Check your cards and automations against the new entry.

## High Wi-Fi traffic when idle

If several monitors keep exchanging LLC-XID responses, check the
[optional Wi-Fi filter](../reference.md#wi-fi-filter-for-multiple-monitors).
Leave it off for ordinary connection problems.

## Reporting a Problem

Open an issue at <https://github.com/memphi2/ha-bticino-c300x/issues> with:

- Home Assistant version, integration version, agent version and firmware;
- the Media readiness state and its attributes;
- the **Forwarding** setting;
- the integration's **Download diagnostics** file;
- the relevant log lines.

Do not include keys, passwords, private addresses, recordings or network
captures.

**Next: [5. Update and removal](5-update-and-removal.md)**
