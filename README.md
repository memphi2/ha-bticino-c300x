# BTicino Classe 300X and Classe 100X for Home Assistant (Unofficial)

[![Validate](https://img.shields.io/badge/checks-local%20%2B%20CI-2ea44f?style=flat-square)](.github/workflows/validate.yml)
[![Quality](https://img.shields.io/badge/HA%20Quality%20Scale-Self%20assessment-0366d6?style=flat-square)](docs/dev/quality-scale.md)
[![Release](https://img.shields.io/badge/release-v3.5.0-0366d6?style=flat-square)](CHANGELOG.md)
[![Marketplace](https://img.shields.io/badge/Home_Assistant-Marketplace-41BDF5?style=flat-square)](https://contributors.home-assistant.io/marketplace/)
[![License Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)

Answer your door from Home Assistant, open the caller's door and use Home
Assistant controls on the station display. The integration talks to a small
agent on the station over your local network; it does not need a cloud
service. Optional services you choose, such as cloud text-to-speech, have
their own [data flows](PRIVACY.md#video-and-audio). You can also keep the
manufacturer's smartphone forwarding and [ring Home Assistant alongside
it](docs/classe-300x/2-use.md#ring-both-destinations); the manufacturer's
service remains part of that smartphone path.

<p align="center">
  <img src="docs/images/readme/ha-doorbell-card-en.webp" alt="BTicino Doorbell Call Card in Home Assistant with a saved visitor image, play, call, door and light buttons" width="420">
  <img src="docs/images/readme/ha-garden-gate-card-en.webp" alt="Idle Garden gate card with a saved image, play button and gate release" width="318">
</p>

**Illustrative views:** Station card with a saved visitor image; pinned **Garden gate**
card with a generated sample still while idle.

## Which Device Do I Have?

| Model | Firmware | Status |
| --- | --- | --- |
| Classe 300X (C300X, `344642` or `344643`) | `1.7.x`, `2.0.2`, `3.0.6` | Supported. Every release is tested on `1.7.19`; on `2.0.2` and `3.0.6` most of it is checked offline only. |
| Classe 100X (C100X) | `1.5.8` | In testing: setup and the doorbell card run on Classe 100X stations; testing continues in [issue #51](https://github.com/memphi2/ha-bticino-c300x/issues/51). |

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

The guide has five steps per model:

| Step | Classe 300X | Classe 100X |
| --- | --- | --- |
| 1 | **[Setup](docs/classe-300x/1-setup.md)** | **[Setup](docs/classe-100x/1-setup.md)** |
| 2 | [Use](docs/classe-300x/2-use.md) | [Use](docs/classe-100x/2-use.md) |
| 3 | [Station display](docs/classe-300x/3-display.md) | [Station display](docs/classe-100x/3-display.md) |
| 4 | [Troubleshooting](docs/classe-300x/4-troubleshooting.md) | [Troubleshooting](docs/classe-100x/4-troubleshooting.md) |
| 5 | [Update and removal](docs/classe-300x/5-update-and-removal.md) | [Update and removal](docs/classe-100x/5-update-and-removal.md) |

Updating from 3.0.x? Make a Home Assistant backup first and follow the
[3.1 migration guide](docs/migrate-to-3.1.md): automations made from the
ring blueprints need their **Doorbell** input selected again.

## Features

- **Door calls:** the station card follows the current call. See who rang,
  talk to them and open the identified caller's door.
- **Multiple entrances:** keep one station card for calls. Add a
  [card for an individual entrance](docs/classe-300x/2-use.md#pinned-entrances)
  when you want to watch or talk to it directly. Video starts on request,
  not when you open the dashboard.
- **Outdoor units and station devices:** every outdoor unit is its own
  device with its ring event, door button, call sensor and camera;
  configured cameras and intercoms appear below the station. Events for the
  station ring, the floor bell, the doors and the stair light.
- **Assist at the station (Classe 300X):** press **Talk to Assist** or tap
  the house symbol on the display, speak, and Home Assistant's assistant
  answers over the station's speaker
  ([Assist](docs/classe-300x/2-use.md#assist)). No wake word.
- **Locks and lights:** use the station's stair light and the named locks or
  actuators configured for the installation.
- **Visitor history:** when **Save images** is on and a picture is available,
  Home Assistant saves it in its media directory. Recording video clips is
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
- Blueprints for phone alerts, ring recordings, visitor announcements and
  calendar reminders.

What each model can do: [Models and features](docs/reference.md#models-and-features).

### On the Station Display

<p align="center">
  <img src="docs/images/readme/display-energy-flow-en.webp" alt="Classe 300X display, Energy page: power flow between grid, solar, battery and home" width="260">
  <img src="docs/images/readme/display-alarmo-en.webp" alt="Classe 300X display, Alarm page: Alarmo with Away and Night modes and a PIN keypad" width="260">
  <img src="docs/images/readme/display-lights-en.webp" alt="Classe 300X display, Lights page: eight lights with on/off switches and brightness" width="260">
</p>

All display pages: [Classe 300X](docs/classe-300x/3-display.md) |
[Classe 100X](docs/classe-100x/3-display.md).

On the Classe 300X, [Page 0](docs/classe-300x/3-display.md#home-assistant-dashboard-page-0)
can show a live Home Assistant dashboard instead of the built-in tile pages.
It uses the separate [C300X Dashboard Renderer](https://github.com/memphi2/ha-c300x-dashboard).

<p align="center">
  <img src="docs/images/readme/ha-dashboard-tiles-en.webp" alt="The alternative display, Page 0: a Home Assistant dashboard in dark mode at 800×480 with tiles for device temperature and CPU, stair light, forwarding, video messages, ringer volume and mute, door unlock, text memos and answering machine" width="640">
</p>

**Illustrative view:** the alternative display. Page 0 shows a dashboard you
choose at 800×480, the size of the Classe 300X display; here a small test
dashboard in dark mode. Turn Page 0 off to return to the built-in pages.

[![Add the C300X Dashboard Renderer app repository](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fmemphi2%2Fha-c300x-dashboard)

## More

[Reference](docs/reference.md) | [Support](SUPPORT.md) |
[Security](SECURITY.md) | [Privacy](PRIVACY.md) | [Legal](docs/legal.md) |
[What's new in 3.5.0](CHANGELOG.md) | [Developer docs](docs/dev/architecture.md)

## Status and Legal

Independent community project, not affiliated with, endorsed or certified by
BTicino, Legrand, Home Assistant, Nabu Casa or HACS. It ships no firmware,
APKs or vendor files and does not root a station. Use it at your own risk and
without warranty. License: Apache-2.0. Developed with AI assistance, including
Codex and Claude. Quality scale: a
[self-assessment](docs/dev/quality-scale.md), not an awarded tier.

### Support the Test Device

Every release is tested on one Classe 300X with firmware `1.7.19`. A
contribution towards a second unit, or a used or defective Classe 300X
(`344642` or `344643`), is welcome in a
[discussion](https://github.com/memphi2/ha-bticino-c300x/discussions/new?category=general).
It is voluntary; support and features stay open to everyone.
