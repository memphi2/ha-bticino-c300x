# Classe 100X: Setup

**Step 1 of 5:** **1. Setup** | [2. Use](2-use.md) | [3. Station display](3-display.md) |
[4. Troubleshooting](4-troubleshooting.md) | [5. Update and removal](5-update-and-removal.md)

This page takes a Classe 100X from SSH access to a working doorbell card in
Home Assistant.

## Status: In Testing

Support for the Classe 100X on firmware `1.5.8` is in testing. Setup and the
doorbell card run on Classe 100X stations; not every function is confirmed on
a station yet. Testing continues in
[issue #51](https://github.com/memphi2/ha-bticino-c300x/issues/51). What works
and what does not:
[2. Use](2-use.md#what-works). Testers make a private backup first:
[C100X device test](../dev/c100x-device-test.md#make-a-private-backup).

## Requirements

- Home Assistant `2026.10.0` or newer.
- A Classe 100X with the original firmware `1.5.8`, changed only to enable
  SSH.
- The station is set up in the manufacturer's app.
- No BTicino Companion or other controller on the station.
- Home Assistant and the station are in the same trusted local network.

## Enable SSH on the Station

The integration needs root access to the station over SSH. It cannot root a
stock station itself, and this project provides no firmware images, no tools and
no rooting instructions.

Enable nothing but SSH: no camera, MQTT or other extras. Flashing can brick
the station; you do it at your own risk and without warranty.

## Install the Integration

[![Open your Home Assistant instance and open this repository in the Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=memphi2&repository=ha-bticino-c300x&category=integration)

The Classe 100X needs `3.0.0` or newer.

**Home Assistant 2026.11 or newer:**

1. Open the button above, or go to **Settings > Marketplace**.
2. Find **BTicino C300X/C100X** and install it.
3. Restart Home Assistant if it asks you to.

**Home Assistant 2026.10:**

1. Open **HACS** and search for **BTicino C300X/C100X**. If nothing is found,
   refresh the HACS catalog.
2. Download it and restart Home Assistant.

## Add the Station

1. Go to **Settings > Devices & services > Add integration** and choose
   **BTicino C300X/C100X**.
2. Keep the suggested **Name** or enter your own. Enter **Address of the
   C300X/C100X** (the station's IP address; give it a fixed address in your
   router) and **Port** `8091`. Leave **Address of Home Assistant for the
   C300X/C100X (optional)** empty.
3. The dialog **Native agent not found** appears. Tick **Install native agent
   on the C300X/C100X** and submit.
4. Home Assistant logs in with the station's factory login (checked against
   the original firmware only). If the station refuses it, enter your own SSH
   user (`root`), its password or a private key (RSA or ECDSA).
5. Home Assistant recognises the Classe 100X and shows **Classe 100X: in
   testing**. Tick **Set up the Classe 100X support (in testing)** and
   submit. Nothing is changed on the station before this.
6. Wait until the installation is done. The SSH login is not stored.

**An agent is already installed:** setup asks for its **Access key** and
**Maintenance key**. If you do not have them, tick **I do not have the keys:
reinstall the agent**. Home Assistant then installs the agent again over SSH
with new keys, after the same confirmation of the Classe 100X support.
If Home Assistant recognises the configured monitor at a new address with
both saved keys, it keeps the existing entry without reinstalling anything.

## Choose Options

Video is enabled by default. If the station offers camera quality, setup shows
the recommended Low settings; saving them does not restart the station, so
they take effect at its next restart.
To change media settings later, open **Configure > Video and audio** on the
integration. Choose **Live video and sound**, **Camera quality** for this
model's Low stream, or **Visitor Snapshot** for saved images. **Back** returns
to the main Configure menu.

| Setting | Choose |
| --- | --- |
| **Door station video and audio** | On. |
| **Set up Home Assistant video and audio access on the C100X** | On. |
| **Also ring Home Assistant when forwarding to the smartphone** | Off by default. To offer a ring call to HA as well as the manufacturer's app, turn it on and leave **Forwarding** on **Smartphone**. Requires a supported station route; C100X support is in test. [Details](../classe-300x/2-use.md#ring-both-destinations). |
| **Door level** | Stock. |
| **Fine adjustment (dB)** | `0`. |
| **Connection paths for the live picture** | **IPv4 and local IPv6 (ULA) - recommended**. Change it only when the live picture does not connect ([choices](../reference.md#connection-paths-for-the-live-picture)). |
| **Talk through the Home Assistant camera view** | Off. |
| **Visitor Snapshot** | Keep the defaults. |
| **Devices and functions** | Review the names, functions and addresses from the station. Only add a [manual function](../classe-300x/2-use.md#door-stair-light-and-activations) if needed. |
| **Alarmo** | Leave empty. |

If the station archive is empty, start with the default entrance and
camera path the station reports in **Devices and functions**, if shown.
Ring once at each entrance, use other devices normally and choose **Read
inventory again**. This can identify entrances, not every device on the bus.

The display pages come later, with one reboot:
[3. Station display](3-display.md).

## Check Media Readiness

Open the **Media readiness** sensor on the device page. Ready or Warning:
continue. Blocked or Unavailable: open **Settings > Repairs** and run the
offered fix.

## Add the Card

In **Settings > Repairs**, open **Add the Lovelace card**, select
**Create or refresh card**, then choose a dashboard and view. With one
entrance, confirm the station card. With several, leave **Include additional
entrances, cameras and devices** checked to add missing cards, or
uncheck it to add only the station card. One station card can handle calls
from all entrances.

For manual setup, add the **BTicino Doorbell Call Card** and select the
**Doorbell camera** on the indoor station (the wall monitor). For a separate
entrance, select **Card type** > **Outdoor entrance**, or **Outdoor unit
without camera (audio only)** for one without a camera, then its name under
**Device**. Cameras, intercoms and actuators have their own card types;
no second camera selection is needed. Ring at each entrance before setup:
an entrance that has not been used yet may not be listed. The repair does
not edit YAML dashboards.
See [manual setup](../classe-300x/1-setup.md#add-the-card) and
[what a pinned card shows](../classe-300x/2-use.md#pinned-entrances).

## First Test

Use the station card and stop at the first failed check. If the entrance
has no video source, skip the live picture and picture-slider checks; a
missing picture is not by itself a failed ring.

| # | Do | Expected |
| --- | --- | --- |
| 1 | Check the device page. | Model Classe 100X, firmware 1.5.8. |
| 2 | Press **Stair light** once. | The light comes on. |
| 3 | Press **Door unlock** on the outdoor unit's device once, with someone at the door. | The door opens. |
| 4 | Press **Stream** in the card. | Picture and sound; the stream ends cleanly. |
| 5 | Set **Forwarding** to **Home Assistant**, ring, press **Answer**. | Sound in both directions; picture if the entrance provides video. **Hang Up** ends the call. |
| 6 | Move the picture sliders in the card. | The picture changes. |
| 7 | Press **Call Home** in the card, then end the call. | The station display rings; sound in both directions. |

Also check that the station's own keys and calls in the manufacturer's app still work.

Report each step as pass, fail or not tested in
[issue #51](https://github.com/memphi2/ha-bticino-c300x/issues/51), with the
integration, Home Assistant and agent versions and the integration's
**Download diagnostics** (remove addresses first). Never upload the backup
files, passwords or keys.

Testers who want to go further: [C100X device test](../dev/c100x-device-test.md).

To go back to the original station, see
[5. Update and removal](5-update-and-removal.md#go-back-to-the-original-station);
to remove the entry and the package from Home Assistant, see
[Remove the integration](../classe-300x/5-update-and-removal.md#remove-the-integration).

**Next: [2. Use](2-use.md)**
