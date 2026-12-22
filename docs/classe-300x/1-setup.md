# Classe 300X: Setup

**Step 1 of 5:** **1. Setup** | [2. Use](2-use.md) | [3. Station display](3-display.md) |
[4. Troubleshooting](4-troubleshooting.md) | [5. Update and removal](5-update-and-removal.md)

For a new station, check the firmware and SSH access first. Install the
integration in Home Assistant, then let setup install the agent on the
monitor. Already using this station? Follow [Update](5-update-and-removal.md#update)
instead of creating another entry.

## Requirements

- Home Assistant `2026.10.0` or newer.
- A Classe 300X (`344642` or `344643`) with firmware `1.7.19`, `2.0.2` or
  `3.0.6`. A Classe 300X2 is recognised but not supported; setup installs
  nothing on it.
- The station is set up in the manufacturer's app.
- Home Assistant and the station are in the same trusted local network.
- SSH access on the station (next section).

## Enable SSH on the Station

The integration needs root access to the station over SSH. It cannot root a
stock station itself, and this project provides no firmware images, no tools and
no rooting instructions.

Enable nothing but SSH: no camera, MQTT or other extras. Flashing can brick
the station; you do it at your own risk and without warranty.

## Install the Integration

[![Open your Home Assistant instance and open this repository in the Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=memphi2&repository=ha-bticino-c300x&category=integration)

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
2. Fill in the form:

| Field | What to enter |
| --- | --- |
| **Name** | Keep the suggestion, or give the station its own name. |
| **Address of the C300X/C100X** | The station's IP address. Give it a fixed address (DHCP reservation) in your router. |
| **Port** | `8091`. |
| **Address of Home Assistant for the C300X/C100X (optional)** | Leave empty. The station then uses Home Assistant's local (internal) address, and HTTPS automatically when that address is `https://` with a host name (an `https://` address with an IP address is not used). |

## Install the Device Agent

The device agent is a small program on the station. Setup installs it over
SSH.

Until the model is known, the forms say **C300X/C100X**. The field names
below leave the model out.

1. The dialog **Native agent not found** appears. Tick **Install native agent
   on the C300X/C100X** and submit.
2. Home Assistant logs in with the station's factory login. If the station
   refuses it, enter your own login:
   - **SSH user**: `root` or `root2`, never `bticino2`.
   - **SSH password**, or **SSH private key (optional)** with its **Key
     passphrase (optional)**. Paste the key as text. Firmware `1.7.19` and
     `2.0.2` take RSA or ECDSA keys, `3.0.6` also Ed25519. If your SSH access
     was set up with a key, use that key.
3. Wait until the installation is done. Home Assistant checks first that the
   host is a BTicino station and writes nothing to any other device. The SSH
   login is used once and not stored.

**An agent is already installed:** setup asks for its **Access key** and
**Maintenance key**. If you do not have them, tick **I do not have the keys:
reinstall the agent**. Home Assistant then installs the agent again over SSH
with new keys. Display pages, settings and the audio codec on the station
stay. When moving from an earlier release to 4.0.0, allow time for the
station to restart. If Home Assistant recognises an already configured
station at its new address with both saved keys, it keeps the existing
entry and keys. Nothing is reinstalled on that monitor.

If **Verify the station** appears, wait for the monitor to come back online
at the address you entered, then submit again. This checks the running
agent without reinstalling it or changing the keys.

## Choose Options

Video is enabled by default. When the station offers camera quality, setup
shows the factory, saved and recommended picture size, bit rate and frame rate for
each available stream. Recommendations are preselected only for unchanged
factory profiles. You can keep the current values or save a recommendation;
it takes effect at the next station restart. Saving camera quality during
setup does not trigger a restart. Changing it later under **Configure >
Video** does.

To change media settings later, open **Configure** on the integration:
**Calls and forwarding** turns video and audio on or off, **Video** holds the camera and
connection settings, **Audio** the door level and codec, and **Visitor
images** the saved images. See [Camera quality](2-use.md#camera-quality) for the firmware
choices. **Back** returns to the main Configure menu.

Good choices for the start:

| Setting | Choose |
| --- | --- |
| **Door station video and audio** | On. Home Assistant sets up its media account automatically. |
| **Also ring Home Assistant when forwarding to the smartphone** | Off by default. Turn it on to keep the manufacturer's app as a recipient and offer ring calls to HA as well. Leave **Forwarding** on **Smartphone** for this use. [Details](2-use.md#ring-both-destinations). |
| **Door level** | Stock. |
| **Fine adjustment (dB)** | `0`. |
| **Connection paths for the live picture** | **IPv4 and local IPv6 (ULA) - recommended**. Change it only when the live picture does not connect ([choices](../reference.md#connection-paths-for-the-live-picture)). |
| **Talk through the Home Assistant camera view** | Off. Talking in the card does not need it. |
| **Visitor images** | Keep the defaults. |
| **Devices and functions** | Review the names, functions and addresses from the station. Only add a [manual function](2-use.md#door-stair-light-and-activations) if needed. |
| **Home Assistant pages on the display** | On by default when the agent confirms the station's display, otherwise off; when on, the next step picks the pages ([station display](3-display.md)). |
| **Alarm (Alarmo)** | Leave empty. |

If the station archive is empty, **Devices and functions** shows the
station-reported default entrance and its camera path when available.
Start there. Ring once at each entrance and use other devices normally,
then choose **Read inventory again**. Not all equipment appears from bus
activity; you do not need to create a door for the default entrance.

**Firmware `1.7.19` and `2.0.2`:** a fresh agent installation switches
the station to [PCMU](2-use.md#audio-codec) automatically. The station
restarts once if needed, when no call or stream is running. Its entities
reconnect automatically. Reinstalls and updates keep the existing codec.

## Apply the Core Media Hook

1. Open **Settings > Repairs**.
2. If **Core media hook is missing** is listed, open it and confirm
   **Apply the core media hook**.
3. After applying the hook, press **Reload device display** on the device page.

The hook tells Home Assistant when the station display ends a video session.
The hook also lets the station confirm changes to **Ringer volume**
and **Ringer mute**.

## Check Media Readiness

Open the **Media readiness** sensor on the device page.

| State | Do this |
| --- | --- |
| Ready | Continue. |
| Warning | Check the `warnings` attribute. A forwarding warning alone does not prevent live video. [Check answering](4-troubleshooting.md#the-card-shows-stream-instead-of-answer) before testing a ring. |
| Blocked or Unavailable | Open **Settings > Repairs** and run the offered fix. Then see [Troubleshooting](4-troubleshooting.md#media-readiness). |

## Add the Card

The repair leaves the automatic Overview unchanged. If you have not
customized a dashboard yet, create a new empty dashboard under
**Settings > Dashboards** and select it in the repair.

In **Settings > Repairs**, open **Add the Lovelace card** and choose
**Create or refresh card**. Select the dashboard and view, then confirm.
Nothing is added before you confirm.

Ring once at each entrance first: an entrance not listed in the station's
configuration may appear only after someone uses it. The station card
follows calls from all entrances. Leave **Include additional entrances,
cameras and devices** checked for separate cards, or clear it to add only
the station card. Existing cards are kept. The Repair can offer newly
discovered equipment later.

The repair writes only to storage-mode dashboards. For manual setup:

1. Open a dashboard, switch it to edit mode and choose **Add card**.
2. Choose **BTicino Doorbell Call Card**.
3. For the station card, select the **Doorbell camera** on the indoor station
   (the wall monitor) and keep **Doorstation + Home Call**.
4. For a separate device, choose **Card type**: **Outdoor entrance**,
   **Outdoor entrance without camera (audio only)**, **Camera**, **Intercom**
   or **Actuator**. Select its name under **Device**; you do not need to
   choose a camera entity as well. For an entrance without a camera, choose
   **Outdoor entrance without camera (audio only)**: its card calls and
   answers with sound only.
   A stream-capable camera offers playback; an internal or external
   intercom with a **Call** button shows its calls and offers **Call**: the
   station calls that indoor unit, and **Hang Up** during a call with it.
   Other equipment offers device details.

The station is one device; each outdoor unit is a device below it
([outdoor units](2-use.md#station-and-outdoor-units)).

## First Test

1. **Live video:** if this entrance provides video, press **Stream** in
   the station card (not a pinned card).
2. **Home Call:** press **Call Home** in the card. The monitor rings.
   Press **Hang Up** before the next test.
3. **Ring Call:** set the **Forwarding** select on the device page to
   **Home Assistant**. Ring at the door, then press **Answer** in the card.
   To test the optional smartphone setting instead, leave the select on
   **Smartphone** and check both the manufacturer's app and the HA card.
4. **Door (optional):** this test **unlocks the physical door**. Have someone
   there to check it. On the correct outdoor unit's device page, press
   **Door unlock** or the lock's name (for example **Hoftor**).

Talking to the door needs Home Assistant over HTTPS (or Home Assistant Cloud)
and a browser that may use the microphone.

If a step fails, see [Troubleshooting](4-troubleshooting.md). To remove
everything later, see
[Remove the integration](5-update-and-removal.md#remove-the-integration).

## Firmware 3.0.6

Use the same setup steps as for `1.7.19` and `2.0.2`. On this firmware:

- The camera sends only its low-resolution stream. There is no **Video
  resolution** setting and no 960x576 picture.
- **Audio codec** is already PCMU from the factory; there is no codec setting.
- Picture controls may only work during a Ring Call until the station has set
  the contrast once after a start.
- The display pages load when the station's display starts
  ([details](3-display.md#firmware-306)).
- **Firewall > IPv6** is not offered under **Configure > System and maintenance**.
- [Assist](2-use.md#assist) is built from the station's own route for
  recording a voice memo and not yet confirmed on a `3.0.6` station.

On a `3.0.6` station, Ring Call, the camera at its factory size, the door and
activations ran with earlier releases, and the display pages loaded at start.
The rest is not yet tested on a device.

**Next: [2. Use](2-use.md)**
