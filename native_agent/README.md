# C300X Native Agent

Native C runtime for the BTicino C300X. This directory holds the agent source
(`src/`), device scripts (`scripts/`), the local test harness (`test/`), the
Makefile and `config.example.json`.

## Build and Run

The build needs a C compiler, `pkg-config` and the libcurl development headers.
`make -C native_agent` builds the host binary under `build/host/`,
`make -C native_agent check` builds it and validates `config.example.json` with
`--check-config`, and the `armhf` targets build and check the device binary.
Run native tests with `.venv/bin/python -m pytest tests/test_native_*`.

Keep real configs and tokens untracked.

## Documentation

- HTTP endpoint contract and compatibility rules: [API.md](API.md)
- Display QML files and safety rules:
  [device_qml/README.md](../device_qml/README.md)

`API.md` is the single source for the HTTP contract; do not copy endpoint lists
here.
