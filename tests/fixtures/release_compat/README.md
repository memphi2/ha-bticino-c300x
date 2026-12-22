# Update compatibility fixtures

These are test inputs from this Apache-2.0 project, not station firmware.
They are not included in the integration ZIP.

- `blueprints/`: distinct blueprint versions shipped before the file manifest.
  The installer tests hash their bytes, including whitespace.
- `updaters/`: the three source files needed to compile each previous update
  reader against the host test harness. The legacy and compact cases exercise
  different file-set and manifest requirements; `v2.8.1` is the reader shipped
  with 2.7.0 and 2.8.1, and `v3.7.0` is the last reader that writes the
  station's files instead of the overlay.
