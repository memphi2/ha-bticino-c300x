# Legal and Asset Hygiene

This repository is an independent community project for local Home Assistant
use with compatible BTicino Classe 300X / C300X and Classe 100X / C100X
devices.

## License

The project code and project documentation are released under the Apache
License, Version 2.0. See [../LICENSE](../LICENSE) and [../NOTICE](../NOTICE).

The Apache License, Version 2.0 applies only to files that are part of this
repository. It does not grant rights to BTicino/Legrand firmware, assets,
applications, protocols, trademarks, or third-party projects.

## Trademark notice

BTicino, Classe 300X, Legrand, Home Assistant, HACS, Nabu Casa, OpenAI, Codex,
Anthropic, Claude and other referenced names are trademarks or names of their
respective owners.
They are used only for compatibility, attribution, and descriptive reference.

This project is not affiliated with, endorsed by, sponsored by, or certified by
BTicino, Legrand, Home Assistant, Nabu Casa, HACS, OpenAI, or the referenced
community projects.

## Project-owned assets

The integration brand images under
`custom_components/bticino_c300x/brand/` are project-owned generic artwork. They
use a simple house, display, and network-node motif to describe the integration
concept. They are not BTicino, Legrand, Home Assistant, HACS, Nabu Casa, or
third-party logos, and they are not copied from firmware, APKs, product images,
or controller repositories.

`icon.png` is a 256x256 PNG and also serves as the logo; there is no separate
`logo.png`. Its SHA-256 hash is:

```text
cd64c8c333ae2cfde2f32a8681054c1a5755a2edafadec1183501cd774088834
```

## No firmware or APK payloads

Documentation illustrations under `docs/images/readme/` show pages of this
integration, rendered on a PC from the integration's own page files with
example data, on a plain background of our own, or browser captures of the
maintainer's Home Assistant test instance. They contain no firmware artwork,
and no firmware file is part of this repository. The values shown are
examples; the two camera pictures are AI-generated views of an entrance and a
garden, supplied by the maintainer.

- The `display-*-en` images show only the integration's own pages, no
  station pages. The pages run on the station's Qt 4.8 libraries in an
  emulator on a PC, in English, 800 x 480 pixels. For the render, the
  station's wallpaper and every station graphic the pages use (button
  backgrounds, switches, arrows, icons) are replaced by a gradient and
  similar shapes drawn for the render; the text is set in the free fonts
  Ubuntu Light (Ubuntu Font Licence 1.0) and DejaVu Sans. The Integration tab
  picture shows the tab's content without the surrounding Settings page.
- The `c100x-display-*-en` images are renders of the integration's own pages
  for the Classe 100X, not captures from a station and not station pages. The
  pages run in Qt 5 on a PC, in English, 800 x 480 pixels, with free fonts of
  that PC. The background is a plain blue gradient drawn for these pictures;
  the station's wallpaper and its other artwork are not in them, and the two
  pictures the pages take from the station (a key symbol and the EXIT symbol)
  were replaced by drawings of our own for the render. No firmware file was
  read for them.
- The `ha-*-en` images are browser captures of the Home Assistant test
  instance from 2026-11-23, in English and dark mode. The picture in the
  doorbell card is an earlier visitor image from the maintainer's own station,
  the camera thumbnail in the sensor list was replaced by an icon, and the
  connection-path field in the video and audio settings shows its default.

Depicted product interfaces and names do not imply vendor affiliation.

The repository must not contain:

- BTicino/Legrand firmware images or extracted firmware trees.
- Android APKs or extracted mobile-application payloads.
- Local device backups.
- Runtime artifacts, network traces, logs with private data, or local secrets.
- Generated native build artifacts except the explicit release-bundle agent
  payload under `custom_components/bticino_c300x/device_agent/`.

The root/firmware-patching topic is intentionally external. Users with stock
devices need a separate legal rooting or SSH-enablement workflow before this
integration can install the native agent.

## No vendored third-party controller code

The project acknowledges and builds on public community research, especially
SlyOldFox's `c300x-controller`, but it must not vendor or copy third-party
controller source trees into this repository.

Thanks to SlyOldFox for the public C300X groundwork and original community
controller work.

Third-party project references belong in documentation, tests, or issue
discussion. Runtime code should stay project-owned and should not embed copied
controller implementation files.

## Media codecs and patents

The C300X media path transports device-provided media through the user's local
Home Assistant runtime/browser media stack. The project does not ship codec
binaries, FFmpeg binaries, OpenH264/x264 binaries, or copied codec
implementation source code.

The Apache-2.0 license for this repository does not grant any third-party codec
patent licenses. Users and distributors are responsible for codec availability
and any jurisdiction-specific patent or licensing requirements.

## Native agent build inputs

The executable `device_agent/armhf/c300x-agent-native` is linked dynamically
against the station's own C library, which is not shipped. No glibc start-up
file and no static glibc code is in it; the entry point is the project's own
`native_agent/src/arm_start.S`. The only foreign code in the executable is a
few routines of GCC's libgcc under the GCC Runtime Library Exception 3.1. The
complete list is in [../NOTICE](../NOTICE), which is part of the installation
package.

## Repository gate

`scripts/check_repo.py` is the local and CI gate for this policy. It rejects
common firmware/archive payloads, foreign runtime directories, tracked stock QML
pages, private values, and third-party reference markers in runtime code.

The current local provenance evidence is retained under
[docs/compliance/audits/current-legal-provenance.md](compliance/audits/current-legal-provenance.md).
That file is a technical audit snapshot, not a live legal opinion.
