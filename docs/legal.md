# License and Third-Party Rights

This repository is an independent community project for local Home Assistant
use with compatible BTicino Classe 300X / C300X and Classe 100X / C100X
devices.

## License

The integration and agent use the Apache License, Version 2.0.
See [LICENSE](../LICENSE) and [NOTICE](../NOTICE).

The optional [Wi-Fi filter](../wlan_filter/README.md) is a separate Linux
module under [GPL-2.0-only](../wlan_filter/COPYING). The package includes
the corresponding source, build script, instructions and checksums in
`wlan_filter/`. Keep them with the modules when redistributing the package.

The Smart Home panel executable `device_agent/c300x-panel` contains, besides
the project's own code from `panel/`, LVGL 9.6.1 (MIT, LVGL Kft), LVGL's
built-in Montserrat fonts with Montserrat and Font Awesome 5 Free glyphs
(SIL Open Font License 1.1), LVGL's TJpgDec JPEG decoder (ChaN's licence),
the cubic Bezier easing of LVGL's `src/misc/lv_math.c` (MIT, Gaëtan
Renaudeau) and a few libgcc routines (GPL 3 or later with the GCC Runtime
Library Exception 3.1). The package carries the licence texts of the first
five and the terms of the libgcc routines in `device_agent/PANEL_NOTICES`; keep that file with the panel when
redistributing the package. The panel and its integration modules are ported
from the sister project ha-bticino-c3x2 (Apache-2.0, same author); see
[NOTICE](../NOTICE).

If you redistribute the project, include the license, retain applicable
notices and mark modified files. See [section 4 of Apache-2.0](https://www.apache.org/licenses/LICENSE-2.0#redistribution)
for the full terms. This license does not grant rights to BTicino/Legrand
firmware, assets, applications, protocols, trademarks or third-party projects.

## Trademark notice

BTicino, Classe 300X, Classe 100X, Legrand, Home Assistant, HACS, Nabu Casa,
OpenAI, Codex, Anthropic, Claude, Ko-fi and other referenced names are trademarks or names of their
respective owners.
They are used only for compatibility, attribution, and descriptive reference.

This project is not affiliated with, endorsed by, sponsored by, or certified by
BTicino, Legrand, Home Assistant, Nabu Casa, HACS, OpenAI, Anthropic, or the referenced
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
examples. The camera pictures of `ha-garden-gate-card-en` and
`ha-doorbell-card-en` are AI-generated views supplied by the maintainer.

- The `display-*-en` images show only the integration's own pages, no
  station pages. `scripts/render_display_pictures.py` makes them: the pages run
  in Qt 5 on a PC, in English, 800 x 480 pixels. What a page takes from the
  station (page frame, buttons, switches, arrow, key symbol, background) is a
  stand-in drawn in that script; no firmware file is read. The text is set in
  the free fonts Ubuntu Light (Ubuntu Font Licence 1.0) and DejaVu Sans. The
  Integration tab picture shows the tab's content without the surrounding
  Settings page.
- The `c100x-display-*-en` images are renders of the integration's own pages
  for the Classe 100X, not captures from a station and not station pages. The
  pages run in Qt 5 on a PC, in English, 800 x 480 pixels, with free fonts of
  that PC. The background is a plain blue gradient drawn for these pictures;
  the station's wallpaper and its other artwork are not in them, and the two
  pictures the pages take from the station (a key symbol and the EXIT symbol)
  were replaced by drawings of our own for the render. No firmware file was
  read for them.
- The `panel-*-en` images show the Smart Home panel built from `panel/` for
  the PC and run with example entities, 800 x 480 pixels. The text is set in
  Montserrat and the symbols come from Font Awesome 5 Free (both SIL OFL-1.1),
  as built into LVGL; no station page and no firmware file is in them.
- `support-ko-fi.svg` is a drawn link badge for the maintainer's Ko-fi page;
  it uses no Ko-fi artwork.
- The `ha-*-en` images are browser captures of the Home Assistant test
  instance from 2026-11-23, in English and dark mode. The camera pictures in
  them are AI-generated.

Depicted product interfaces and names do not imply vendor affiliation.

The repository must not contain:

- BTicino/Legrand firmware images or extracted firmware trees.
- Android APKs or extracted mobile-application payloads.
- Local device backups.
- Runtime artifacts, network traces, logs with private data, or local secrets.
- Generated native build artifacts except the explicit release payloads under
  `custom_components/bticino_c300x/device_agent/`: the agent bundle and the
  Smart Home panel executable `c300x-panel` with its `PANEL_NOTICES`. Both
  are built for the release and ignored by git; the repository itself holds
  neither.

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
implementation source code. The one exception is the JPEG decoder TJpgDec,
which LVGL includes and the Smart Home panel uses for still pictures. The
panel's live video is decoded by the station's own GStreamer and video
processing unit, and its touch input is calibrated by the station's own tslib;
these are part of the station and are not shipped.

The Apache-2.0 license for this repository does not grant any third-party codec
patent licenses. Users and distributors are responsible for codec availability
and any jurisdiction-specific patent or licensing requirements.

## Native agent build inputs

The executable `device_agent/armhf/c300x-agent-native` is linked dynamically
against the station's own C library, which is not shipped. The agent's own
program is linked without glibc start-up files and without static glibc code;
its entry point is the project's own `native_agent/src/arm_start.S`. The
executable also carries three preload libraries of this project
(`native_agent/qt5/qrc_overlay.c`, `native_agent/preload/unchanged_save.c`,
`native_agent/preload/swipe_threshold.c`) as data. They are linked as ordinary
shared libraries and so contain the start-up stubs `crti.o` and `crtn.o` of
the GNU C Library, whose license exception allows linking them into any
program, and GCC's `crtbeginS.o` and `crtendS.o` under the GCC Runtime Library
Exception 3.1. The only other foreign code is a few routines of GCC's libgcc
under the same exception. The complete list is in [../NOTICE](../NOTICE),
which is part of the installation package.

The ARM agent links against the baseline ARMHF libraries in the external
toolchain sysroot named by `C300X_DEVICE_SYSROOT`. For additional ABI
checks, `C300X_ABI_SYSROOTS` accepts space-separated library sysroots. A release build stops when `C300X_DEVICE_SYSROOT` is not
set. It also rebuilds the optional WLAN modules with `wlan_filter/build.sh`:
`C300X_WLAN_KBUILDS` names one prepared kernel build directory per firmware
as `PROFILE=DIRECTORY` pairs, separated by spaces, and the build stops when
one is missing. No executable or module is kept in the repository; every one
is built from source for each release. The tests use synthetic inputs.

## Smart Home panel build inputs

The executable `device_agent/c300x-panel` is built from `panel/` and LVGL
9.6.1, which `panel/Makefile` pins by tag and commit and fetches outside the
repository (`make -C panel lvgl`). It is linked dynamically against the
station's own `libc.so.6`, `libm.so.6`, `libdl.so.2` and `ld-linux-armhf.so.3`, which
are not shipped, without start-up files: its entry point is the project's own
`panel/arm_start.S`. Like the agent, the ARM build needs
`C300X_DEVICE_SYSROOT`, the baseline ARMHF library sysroot;
there is no default path.

`panel/build-lock.json` records the LVGL tag and commit, the cross compiler
and linker, a digest of the `panel/` sources and the SHA-256 and size of the
executable. The agent accepts only the panel with this digest, and the
release package ships only that executable. The same sources and toolchain
give the same bytes. After a change to `panel/`, from the repository root:

```sh
make -C panel clean
make -C panel lvgl
C300X_DEVICE_SYSROOT=/path/to/sysroot make -C panel armhf-check
python scripts/panel_build_lock.py --generate ~/.cache/c300x-panel/build/9.6.1/armhf/c300x-panel
python scripts/panel_build_lock.py --check ~/.cache/c300x-panel/build/9.6.1/armhf/c300x-panel
```

`C300X_PANEL_CACHE` and `C300X_PANEL_LVGL` select another build cache or
LVGL checkout. `scripts/build_hacs_release.py` builds the panel with the
agent, or takes it with `--panel-binary` or from a draft of the same
release, and stops when the executable differs from the lock or a licence
text is missing. `device_agent/PANEL_NOTICES` is generated from the pinned
LVGL tree by `scripts/panel_package.py`.

## Map tiles

The repository and the release package contain no map tiles. Panel maps
show a location grid, tiles that the user places in Home Assistant's
configuration folder, or, only with the **Online street maps** option that
is off by default, tiles that Home Assistant loads from OpenStreetMap.

- Map data © OpenStreetMap contributors, available under the
  [Open Database License (ODbL)](https://www.openstreetmap.org/copyright).
  Whenever online tiles are shown, the map picture carries the credit
  "© OpenStreetMap contributors · openstreetmap.org/copyright".
- The tiles come from `tile.openstreetmap.org`, run by the OpenStreetMap
  Foundation under its
  [tile usage policy](https://operations.osmfoundation.org/policies/tiles/).
  The service has no guarantee of availability and can block access at any
  time without notice; the map then shows its grid.
- The integration does not use the service offline or for bulk download:
  it requests only the tiles of the map being shown, two at a time, with a
  user agent naming the integration and its version, honours the server's
  cache lifetime (seven days when none is given), revalidates expired tiles
  and pauses after a refusal. Tiles that did not load are requested again
  at most twice for the same view, never during such a pause. Tiles stay
  in memory and are not stored or passed on. Local tiles must come from a source that permits offline
  storage; the standard OpenStreetMap tile service does not.

Errors in the map data itself are corrected in OpenStreetMap:
[report a map issue](https://www.openstreetmap.org/fixthemap).

What a tile request discloses is described in
[PRIVACY.md](../PRIVACY.md#online-street-maps).

## Repository gate

`scripts/check_repo.py` is the local and CI gate for this policy. It rejects
common firmware/archive payloads, foreign runtime directories, tracked stock QML
pages, private values, and third-party reference markers in runtime code.
It also checks every commit not yet on `main`, including lines a later commit
removed again, for the names of the test stations, their doors and locks and
the home router. Tests and examples use made-up names. The same check runs
before each local commit after `git config core.hooksPath scripts/hooks`.

The current local provenance evidence is retained under
[docs/compliance/audits/current-legal-provenance.md](compliance/audits/current-legal-provenance.md).
That file is a technical audit snapshot, not a live legal opinion.
