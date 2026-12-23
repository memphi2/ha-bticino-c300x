# Support Policy

## Supported Models

- **Classe 300X (C300X):** firmware `1.7.19`, `2.0.2` and `3.0.6`.
  Most of `2.0.2` and `3.0.6` is not yet tested on a device. See the
  [feature comparison](docs/reference.md#models-and-features).
- **Classe 100X (C100X), firmware 1.5.8:** supported. See
  [Models and features](docs/reference.md#models-and-features); setup:
  [Classe 100X](docs/classe-100x/1-setup.md).

## Supported Release Line

- `4.0.x`: current stable (4.0.1). See [what changes in 4.0.0](CHANGELOG.md).
- Earlier versions, including `3.7.x`: upgrade to 4.0.x for maintenance fixes.
- `2.6.0`: withdrawn because the energy page did not load on the display
- `2.2.0`: withdrawn because its display update can cause repeated device restarts

## Compatibility Baseline

- Minimum Home Assistant: `2026.10.0`
- Home Assistant validation baseline: `2026.10.x` and `2026.11.x`
- CI tests the fixed minimum and resolves the latest stable Home Assistant on every run.
- Python: `3.14`
- C300X firmware: `1.7.19, 2.0.2 or 3.0.6`
- C100X firmware: `1.5.8`

## Maintenance Scope

Security and compatibility fixes target the current minor release line only,
unless a release note states otherwise.

## Native Agent Rebuilds

A native-agent rebuild is required when any of these paths change:

- `native_agent/src`
- `native_agent/scripts`
- `native_agent/qt5`
- `native_agent/preload`
- `native_agent/VERSION`
- `native_agent/Makefile`
- `native_agent/config.example.json`
- `device_qml`
- `custom_components/bticino_c300x/device_agent/init`
- `scripts/stage_device_agent_bundle.py`
- `scripts/device_file_strip.py`
- `scripts/c100x_bundle_builder.py`
- `scripts/c100x_qml_builder.py`
