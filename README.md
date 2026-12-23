# BTicino Classe 300X and Classe 100X for Home Assistant (Unofficial)

[![Validate](https://img.shields.io/badge/checks-local%20%2B%20CI-2ea44f?style=flat-square)](.github/workflows/validate.yml)
[![Quality](https://img.shields.io/badge/HA%20Quality%20Scale-Self%20assessment-0366d6?style=flat-square)](docs/compliance/quality-scale.md)
[![Development](https://img.shields.io/badge/development-v4.0.1-0366d6?style=flat-square)](CHANGELOG.md)
[![Marketplace](https://img.shields.io/badge/Home_Assistant-Marketplace-41BDF5?style=flat-square)](https://contributors.home-assistant.io/marketplace/)
[![License Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)

Answer calls, open the caller's door and control Home Assistant from the
station display. The integration works over your local network without a
cloud service. To keep calls on your smartphone too, [ring both
destinations](docs/classe-300x/2-use.md#ring-both-destinations). Smartphone
forwarding still uses the manufacturer's service. See [privacy](PRIVACY.md#video-and-audio)
for optional services such as cloud text-to-speech.

<p align="center">
  <img src="docs/images/readme/ha-doorbell-card-en.webp" alt="BTicino Doorbell Call Card in Home Assistant with a saved visitor image, play, call, door and light buttons" width="420">
  <img src="docs/images/readme/ha-garden-gate-card-en.webp" alt="Idle Garden gate card with a saved image, play button and gate release" width="318">
</p>

**Illustrative views:** Station card with a saved visitor image; pinned **Garden gate**
card with a generated sample still while idle.

## Which Device Do I Have?

| Model | Firmware | Status |
| --- | --- | --- |
| Classe 300X (C300X, `344642` or `344643`) | `1.7.19`, `2.0.2`, `3.0.6` | Supported. Every release is tested on `1.7.19`. On `2.0.2` the Smart Home panel is tested on a device, most of the rest not yet; on `3.0.6` most of it is not yet tested on a device. |
| Classe 100X (C100X) | `1.5.8` | Supported. |
| Classe 300X2 (C3X2) | | Not covered here: use the sister project [ha-bticino-c3x2](https://github.com/memphi2/ha-bticino-c3x2). |

You need:

- Home Assistant `2026.10.0` or newer.
- Home Assistant and the station in a trusted local network.
- SSH access on the station
  ([Classe 300X](docs/classe-300x/1-setup.md#enable-ssh-on-the-station),
  [Classe 100X](docs/classe-100x/1-setup.md#enable-ssh-on-the-station)).

## Start Here

For Home Assistant 2026.11 or newer, open the Marketplace listing below.
On 2026.10, install **BTicino C300X/C100X** from HACS. Then follow **Setup**
for your model to connect the station and add the card.

[![Open your Home Assistant instance and open this repository in the Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=memphi2&repository=ha-bticino-c300x&category=integration)

The guide has five steps per model. Test a call before configuring the
display. For an existing installation,
go straight to **Use**, **Troubleshooting** or **Update and removal**.

| Step | Classe 300X | Classe 100X |
| --- | --- | --- |
| 1 | **[Setup](docs/classe-300x/1-setup.md)** | **[Setup](docs/classe-100x/1-setup.md)** |
| 2 | [Use](docs/classe-300x/2-use.md) | [Use](docs/classe-100x/2-use.md) |
| 3 | [Station display](docs/classe-300x/3-display.md) | [Station display](docs/classe-100x/3-display.md) |
| 4 | [Troubleshooting](docs/classe-300x/4-troubleshooting.md) | [Troubleshooting](docs/classe-100x/4-troubleshooting.md) |
| 5 | [Update and removal](docs/classe-300x/5-update-and-removal.md) | [Update and removal](docs/classe-100x/5-update-and-removal.md) |

Updating from 3.0.x? Make a Home Assistant backup first and follow the
[3.1 migration guide](docs/migrate-to-3.1.md). In the current
[ring blueprints](docs/classe-300x/2-use.md#blueprints), select the
**Monitor** in each existing automation; **Entrance** is optional.

## Features

- **Station controls:** use the [Classe 300X star key](docs/classe-300x/2-use.md#star-key)
  in an automation. If waking one monitor blocks video on another, see
  [shared video on the Classe 300X](docs/classe-300x/3-display.md#shared-video-channel)
  or [Classe 100X](docs/classe-100x/3-display.md#shared-video-channel).

- **Door calls:** the station card follows the current call. See who rang,
  talk to them and open the identified caller's door.
- **Multiple entrances:** keep one station card for calls. Add a
  [card for an individual entrance](docs/classe-300x/2-use.md#pinned-entrances)
  when you want to watch or talk to it directly. Video starts on request,
  not when you open the dashboard.
- **Devices and automations:** choose the monitor and optionally an entrance.
  Each entrance has its own ring event. An audio-only entrance can take calls
  without a video preview. Use **Session diagnostics** to check the current
  call and the last session.
- **Assist at the station (Classe 300X):** press **Talk to Assist** or tap
  the house symbol on the display, speak, and Home Assistant's assistant
  answers over the station's speaker
  ([Assist](docs/classe-300x/2-use.md#assist)). No wake word.
- **Locks and lights:** use the station's stair light and the named locks or
  actuators configured for the installation.
- **Visitor history:** when **Save images** is on and a picture is available,
  Home Assistant saves it in its media directory. Saving is on by default.
  Showing visits on the monitor is a separate choice, off by default.
  Recording video clips is
  [a separate action](docs/reference.md#recording-clips).
- Home Assistant pages on the station's own display: lights, covers, climate,
  energy, calendars, Alarmo and more.
- Notices on the station display; on the Classe 300X also spoken by the
  station, which is a speaker for `tts.speak` too.
- **Quick replies:** one tap answers the ring, says your sentence to the
  visitor and hangs up (PCMU audio codec).
- **Visitor description and transcription:** an AI Task entity describes the
  visitor image, a speech-to-text entity writes down what was said. Both are
  off until you choose an entity.
- Blueprints for phone alerts, automatic replies, ring recordings, visitor announcements and
  calendar reminders.

What each model can do: [Models and features](docs/reference.md#models-and-features).

### On the Station Display

On the Classe 300X the recommended display mode is the
[Smart Home panel](docs/classe-300x/panel-entities.md): a fast full-screen
panel with favourites, lights, climate, shades, alarm, cameras and visitor
history, which you can change directly on the monitor. How to use and set
it up, step by step: [Smart Home panel guide](docs/classe-300x/smart-home-panel.md).

<p align="center">
  <img src="docs/images/readme/panel-favorites-en.webp" alt="Classe 300X Smart Home panel, Favourites page: light, blinds, thermostat, lock, speaker, power and alarm tiles with the weather and the page bar" width="400">
  <img src="docs/images/readme/panel-light-detail-en.webp" alt="Classe 300X Smart Home panel, light detail with colour wheel, brightness slider and colour presets" width="400">
</p>

All display modes and pages: [Classe 300X](docs/classe-300x/3-display.md) |
[Classe 100X](docs/classe-100x/3-display.md).

On the Classe 300X, [Renderer mode](docs/classe-300x/3-display.md#home-assistant-dashboard)
can show a live Home Assistant dashboard instead of the Smart Home panel.
It uses the separate [C300X Dashboard Renderer](https://github.com/memphi2/ha-c300x-dashboard).

<p align="center">
  <img src="docs/images/readme/ha-dashboard-tiles-en.webp" alt="Renderer mode: a Home Assistant dashboard in dark mode at 800×480 with tiles for device temperature and CPU, stair light, forwarding, video messages, ringer volume and mute, door unlock, text memos and answering machine" width="640">
</p>

**Example:** a dashboard in dark mode at 800×480. To use the recommended
[Smart Home panel](docs/classe-300x/panel-entities.md) or the built-in pages, change **Display mode**.

[![Add the C300X Dashboard Renderer app repository](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fmemphi2%2Fha-c300x-dashboard)

## More

[Reference](docs/reference.md) | [Support](SUPPORT.md) |
[Security](SECURITY.md) | [Privacy](PRIVACY.md) | [Legal](docs/legal.md) |
[What's new in 4.0.0](CHANGELOG.md)

## Status and Legal

Independent community project, not affiliated with, endorsed or certified by
BTicino, Legrand, Home Assistant, Nabu Casa, HACS, OpenAI or Anthropic. It ships no firmware,
APKs or vendor files and does not root a station. Use it at your own risk and
without warranty. License: Apache-2.0 for the integration and agent;
[GPL-2.0-only](wlan_filter/COPYING) for the separate optional Wi-Fi filter;
the Smart Home panel's third-party parts (MIT, SIL OFL-1.1 and others) are
listed with their licence texts in its `PANEL_NOTICES`.
Developed with AI assistance, including
Codex and Claude. Quality scale: a
[self-assessment](docs/compliance/quality-scale.md), not an awarded tier.

### Support Testing

You can help test more installations by offering a power supply, distributor,
outdoor unit or bus camera in
[Discussions](https://github.com/memphi2/ha-bticino-c300x/discussions/new?category=general).
You can also support development on Ko-fi. Contributions are optional.
All features and support remain free.

<p align="center">
  <a href="https://ko-fi.com/oliver7557"><img src="docs/images/readme/support-ko-fi.svg" alt="Support development on Ko-fi" width="260"></a>
</p>
