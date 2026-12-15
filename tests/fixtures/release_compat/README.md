# Update compatibility fixtures

These are test inputs from this Apache-2.0 project, not station firmware.
They are not included in the integration ZIP.

- `blueprints/`: distinct blueprint versions shipped before the file manifest.
  The installer tests hash their bytes, including whitespace.
- `updaters/`: the three source files needed to compile each previous update
  reader against the host test harness. The legacy, display and compact cases
  exercise different file-set and manifest requirements.
- `display/`: the project QML and apply script paired with the display reader.
- `stable/`: a bundle staged by the 2.8.2 packager for the downgrade test.
  The agent payload is plain test text; it is never executed.
