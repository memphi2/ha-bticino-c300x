# Per-camera picture persistence

The agent's V4L2 write verifies a live decoder setting. That readback does
not establish what the station will restore for the same camera on its next
view. Do not turn a successful live write into a persistent OpenWebNet write
unless the receiver can bind it to the intended camera.

## What selects the camera

The stock answering-machine process handles picture status for dimensions
5, 6 and 7 (brightness, contrast and saturation), and the combined bundle
in dimension 20. It obtains the dimension and values from the incoming
message, but selects the unit from its own current call/view state. The
settings writer uses that unit for the `TVCC <unit>` section of
`tvcc_settings.ini` and updates its in-memory camera record.

Offline review anchors in `bt_answering_machine`, as ELF virtual addresses
(`objdump -d`; before relocation for the position-independent executable):

| Station | Firmware | Picture status handler | Settings writer |
| --- | --- | ---: | ---: |
| C300X | 1.7.19 | `0x33da4` | `0x1d548` |
| C300X | 2.0.2 | `0x33dac` | `0x1d54c` |
| C300X | 3.0.6 | `0x22874` | `0x9d18` |
| C100X | 1.5.8 | `0x33290` | `0x1c818` |

In each status handler, follow the unit argument back from the writer:
the daemon's mode selects one of two call records. The argument is not
the picture message's WHERE. The existence of an addressed call setup or
of named INI sections is not evidence of an addressed picture command.

The alternate viewing-cycle handler reaches the same writer. Its
brightness calls are at `0x1acac`, `0x1acb0`, `0xb998` and `0x19e10`,
respectively, in the table's order. It takes the camera from the daemon's
cycle index, not the incoming request. The GUI setter updates its own
cached value; reading that value cannot confirm the destination either.
The stock writer saves the whole INI. An external per-section edit can
therefore lose another camera's concurrent update.

## What the captures show

- Stock TVCC: startup brightness was 40. The menu wrote 50; the next
  startup bundle contained 50. A later change to 60 and back to 50 also
  produced matching status messages. The slider writes, reports and
  startup bundles all had an empty WHERE.
- On-demand: addressed call setup preceded an empty-WHERE startup bundle
  with brightness 40. There was no addressed picture write or camera-bound
  acknowledgment. These are separate recordings, not a controlled
  multi-camera or reboot test.

## Decision

An agent-side session generation can reject stale local work. It cannot
prevent the vendor daemon switching from camera A to B between the local
check and processing a picture status. Even a matching value on the monitor
cannot establish which unit was saved. Writing the INI directly also lacks
a demonstrated way to coordinate with the daemon's in-memory settings and
file updates.

Keep the live V4L2 path. Before adding persistence, establish either a
receiver-side operation taking a camera identity or a reservation that the
vendor receiver enforces through the save. A regression for either mechanism
must change A, switch to B before completion, and verify B remains unchanged
and A restores the accepted value when reopened.
