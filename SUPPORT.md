# Support Policy

## Supported Models

- **Classe 300X (C300X):** the release lines below.
- **Classe 100X (C100X), firmware 1.5.8:** in testing: setup and the doorbell card run on
  Classe 100X stations; testing continues in
  [issue #51](https://github.com/memphi2/ha-bticino-c300x/issues/51). Setup
  asks for a confirmation first. Features per model:
  [Models and features](docs/reference.md#models-and-features); setup:
  [Classe 100X](docs/classe-100x/1-setup.md).

## Supported Release Line

- `3.7.x`: preview channel (3.7.0b1); opt in through HACS to test. Include the exact version when reporting a problem.
- `3.6.x`: current stable (3.6.0): optional local door unlock and stair light event filters. Includes 3.5.x ([version history](CHANGELOG.md)).
- `3.5.x`: previous stable; upgrade to 3.6.x for maintenance fixes. The 3.5.0 features were tested on a Classe 300X with firmware 1.7.19; other firmware and the Classe 100X were checked offline only for that release.
- `3.4.x`: no longer maintained; upgrade to 3.6.x
- `3.3.x`: no longer maintained; upgrade to 3.6.x
- `3.2.x`: no longer maintained; upgrade to 3.6.x
- `3.1.x`: no longer maintained; upgrade to 3.6.x
- `3.0.x`: no longer maintained; upgrade to 3.6.x
- `2.10.x`: no longer maintained; upgrade to 3.6.x
- `2.9.x`: no longer maintained; upgrade to 3.6.x
- `2.8.x`: no longer maintained; upgrade to 3.6.x
- `2.7.x`: no longer maintained; upgrade to 3.6.x
- `2.6.0`: withdrawn because the energy page did not load on the display
- `2.2.0`: withdrawn because its display update can cause repeated device restarts

## Compatibility Baseline

- Minimum Home Assistant: `2026.10.0`
- Home Assistant validation baseline: `2026.10.x` and `2026.11.x`
- CI tests the fixed minimum and resolves the latest stable Home Assistant on every run.
- Python: `3.14`
- C300X firmware: `1.7.x, 2.0.2 or 3.0.6`
- C100X firmware: `1.5.8` (in test, issue #51)

## Maintenance Scope

Security and compatibility fixes target the current minor release line only,
unless a release note states otherwise.

## Native Agent Rebuilds

A native-agent rebuild is required when any of these paths change:

- `native_agent/src`
- `native_agent/scripts`
- `native_agent/qt5`
- `native_agent/VERSION`
- `native_agent/Makefile`
- `native_agent/config.example.json`
- `device_qml`
- `custom_components/bticino_c300x/device_agent/init`
- `scripts/stage_device_agent_bundle.py`
- `scripts/device_file_strip.py`
- `scripts/c100x_bundle_builder.py`
- `scripts/c100x_qml_builder.py`
