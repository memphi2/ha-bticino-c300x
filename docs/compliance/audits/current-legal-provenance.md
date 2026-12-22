# Current Legal and Provenance Audit Snapshot

Source-policy review, 2026-12-22: **4.0.0 development worktree**.
This is not a review of a published 4.0.0 package. The earlier 3.7.0
review covered commit `9c69fb4d`. Historical package checks below are
identified by release.

The station settings panel and ring-call controls use the existing Qt runtime
on the device. The package includes the project's QML, JavaScript, patch script
and native agent, not the vendor settings page or the vendor GUI executable.
The envelope indicator uses the station's Linux LED interface. None of these
features requires shipping firmware libraries or station backups.

This is a technical provenance and packaging review, not a legal opinion,
authorship proof, patent clearance, or a current vulnerability assessment.

## Verified Scope

The local `scripts/check_legal_audit.py` source-policy gate checks forbidden
payloads and directories, required license/privacy/security
documents, runtime dependency declarations, reference markers, and the expected
project artwork hash. It also checks for known patterns of proprietary
content. This is not a source-similarity detector.

The repository contains its Apache-2.0 `LICENSE`, project `NOTICE`, trademark
and non-affiliation notices, and a privacy notice. No tracked firmware images,
APKs, packet captures, device backups, or native library binaries were found by
the gate. Builds and device-specific inputs remain outside tracked source.

The agent applies device-specific changes locally on supported stations.
The repository supplies project code rather than replacement firmware.
Tests requiring device files use external inputs.

The source-policy checks passed for 2,264 tracked files, including the
Smart Home panel (`panel/`), whose LVGL and font licence texts are generated
into `PANEL_NOTICES` from the pinned LVGL release. The panel code and the
integration modules taken over from the sister project ha-bticino-c3x2
(same author, Apache-2.0) are named in `NOTICE` with that project's
copyright notice, and a test keeps that list complete. The repository
contains no map tiles. By default the integration reads only tiles the user
places in Home Assistant's configuration folder. The optional **Online
street maps**, off by default, load the visible tiles from OpenStreetMap
into memory only; one module (`panel_map_tiles`) makes these requests and
a test refuses network imports in every other panel module. The map then
shows the OpenStreetMap credit, and the documentation points to the
OpenStreetMap attribution and tile usage policies. Repository checks also
refuse analysis narrative in tracked files and in commit messages, lab
paths and the names of the test stations and home router, which are
stored only as SHA-256 hashes. The current public
history starts with the 3.6.0 snapshot. It does not establish authorship of
individual contributions made before that snapshot.

Separately, the published [3.6.0 release](https://github.com/memphi2/ha-bticino-c300x/releases/tag/v3.6.0)
ZIP, build metadata and SPDX document matched their published SHA-256 checksums.
The ZIP's `LICENSE` and `NOTICE` matched the files in the reviewed source.
These checks do not cover a 3.7.0 release package.

## Dependencies and Distribution

The integration manifest has no mandatory Python requirements. This does not
mean every optional workflow is dependency-free: the SSH installer explicitly
requests `asyncssh==2.24.1` through Home Assistant on demand;
Paramiko has been removed from project imports and validation pins. AsyncSSH is
an external dependency under its own license, not bundled or relicensed by this
project. Normal agent operation and supported self-updates do not use SSH.

PyAV and the Home Assistant media stack provide media processing; sounds for
the device's speaker are converted by the `ffmpeg` program of the Home
Assistant installation, and speech is made by the text-to-speech engine the
user selects there. The native agent uses system libraries supplied by its
runtime, including optional device libraries loaded at runtime, and runs the
device's own sound programs and audio chip configuration in place. These dependencies are not copied into the source
repository and are not relicensed by the repository's Apache-2.0 declaration.

On firmware 3.0.6 the display files are Qt resources inside the vendor display
program. The agent reads the few files it changes from that program on the
device, applies the project's edits there and builds the result in the
station's memory at each start; it stores only its own changes. The release
package carries only the project's own pages, its edit scripts and
a small library of its own that loads them. No vendor display file is tracked
or packaged.

The development requirement files contain direct version pins, not complete
transitive lockfiles. An installed development environment is not authoritative
evidence of the dependencies on a user's Home Assistant or C300X.

Release SBOMs must distinguish packaged files from external runtime dependencies.
Unknown device-library versions must remain unknown rather than borrowing the
version installed on the build machine. A source/artifact attestation identifies
build provenance; it does not certify legal ownership or absence of vulnerabilities.

## Privacy and Accepted Risks

The legacy SSH installer and plaintext local transports have explicitly
documented limitations in `SECURITY.md`. They are not general security approval
for externally reachable deployments. The 2026-11-07 installer follow-up records
the remaining device-protocol exception as `LEGACY-SSH-001`; changing the client
does not eliminate the legacy cryptography or host-identity limitation.

`PRIVACY.md` describes recording permissions, local data flow, bounded RAM-only media cache, Recorder
exclusions for new memo text entries, and the independent retention of old
history, exports, recordings, and backups.

Visitor images are enabled by default and stored in HA's configured media
directory. The agent reads an active framebuffer without creating device files.
The opt-in monitor page uses signed visitor image links, not a Home
Assistant login. Links are checked against the enabled page and the
current visit. HA's standard local
media browser applies its own access rules. Camera restrictions alone do not
protect that archive. Retention and storage limits are documented separately
from backup retention.

Agenda reads only explicitly selected HA calendars into bounded HA RAM caches.
Leave home exposes explicitly selected contacts, lights and actions. Notify
messages are retained in the existing HA notice store; the device keeps the
active alert in RAM, with no queue for a disconnected display. Wake, sound
and speech are supplementary notifications, not certified life-safety alarm
functions. The text of a spoken notification goes to the selected
text-to-speech engine, which may be a cloud service.
The retired Distribution source is removed on update; the package-only inert
bootstrap file preserves compatibility with the previous updater and is not
part of the new active GUI.

The documentation pictures under `docs/images/readme/` show pages of this
integration, rendered on a PC from the integration's own page files with
example data, on a plain background of our own, or browser captures of the
maintainer's Home Assistant test instance. The `display-*-en` renders are
made by `scripts/render_display_pictures.py`, which runs the pages in Qt 5 on
a PC and draws a stand-in for everything a page takes from the station; it
reads no firmware file. The text uses the free fonts Ubuntu Light and DejaVu
Sans. No vendor page, firmware artwork or firmware file is part of the
pictures or the repository. Values are
examples. The camera pictures of `ha-garden-gate-card-en` and
`ha-doorbell-card-en` are AI-generated views supplied by the maintainer.

The seven `c100x-display-*-en` pictures are renders of the integration's own
Classe 100X pages (`device_qml/c100x/` and the pages generated from the shared
ones) in Qt 5 on a PC, with example data. The background is a gradient drawn
for the pictures, the key and EXIT symbols are drawings of our own, the fonts
are DejaVu Sans and Noto Sans of the PC. A file-access trace of the renders
shows no firmware file: the only pictures opened are the adapter's own three
SVG files and the three stand-ins.

## Not Verified Here

- No new internet source-similarity, trademark, patent, or advisory search.
- No legal clearance for third-party codecs, libraries, or trademarks.
- No device installation, firmware modification, or live load measurement in
  this review. Earlier device tests do not validate this release candidate.
- No 3.7.0 or 4.0.0 release ZIP, signatures or remote attestations checked.

## Repeatable Checks

Run `scripts/check_legal_audit.py` and `scripts/check_repo.py` from the repository
Python environment after source changes. For an actual release, rebuild and
validate the archive, checksums, SPDX document, and attestations for that exact
commit. Do not promote this source snapshot to release evidence without those
checks.
