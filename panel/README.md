# Smart-home panel

The native LVGL panel that HA opens on the station screen. It shows pages,
tiles, details, controls, design mode, alarm and access views, energy charts,
agenda, forecast, visitors and cameras, and speaks a line protocol with HA on
its standard input and output.

On the station the agent starts `./panel --live` or `./panel --live-local` with the HA session socket
on fd 0 and fd 1. The panel lays out 1024 x 600 pixels, scales every changed
area bilinearly to the 800 x 480 video plane (`/dev/fb0`) and hides the GUI
plane (`/dev/fb1`) once its first frame is on screen. Touch comes from
the input device grabbed for the session. The local-alpha mode uses the
station's calibrated touch input and restores per-pixel opacity. On every exit, also by signal,
it shows the GUI plane again, blanks the video plane and releases the touch
screen.

Exit codes:

| Code | Meaning |
| ---: | --- |
| 0 | back: the user left the panel |
| 1 | start failure, e.g. out of memory |
| 2 | usage: invalid start mode |
| 5 | idle timeout |
| 6 | invalid line from HA |
| 7 | heartbeat timeout |
| 8 | I/O failure on the session |
| 9 | display or touch screen not ready |
| 16 | station video busy: the station shows its own video (`/var/tmp/lcdsink` reads 1) |
| 128 + signal | ended by a signal, e.g. 142 when the 12 s snapshot watchdog (`SIGALRM`) fires, 143 for `SIGTERM` |

Live camera pictures are decoded by `gst-launch-1.0` (VPU for H.264,
`jpegdec` for MJPEG, IPU for scaling and conversion). H.265 is not
supported by the station's decoder and reports `CAMERA_ERROR start`.

## Build

LVGL 9.6.1 and all build output stay outside the checkout.

```sh
make -C panel lvgl                      # clones LVGL v9.6.1 into ~/.cache/c300x-panel/lvgl once
make -C panel test                      # host self-test of the panel code
make -C panel armhf-check
```

`C300X_DEVICE_SYSROOT` names the ARMHF library sysroot;
`CACHE=` and `LVGL=` select other directories. The station executable is
`$CACHE/build/9.6.1/armhf/c300x-panel`. It is linked against the C library
in `$C300X_DEVICE_SYSROOT` with its own start file, like the agent,
and `armhf-check` fails if it needs a C library newer than 2.17 or any
library besides libc, libm, libdl and the dynamic loader.

The host executable `$CACHE/build/9.6.1/host/c300x-panel-dev` holds the
demo, the screenshots and the self-tests:

```sh
dev=~/.cache/c300x-panel/build/9.6.1/host/c300x-panel-dev
"$dev" 0 > favorites.ppm                # demo page at the layout size
"$dev" --scaled 0 > favorites-800.ppm   # as the station screen shows it
"$dev" --scaled --preview < rows.txt > page.ppm
```

## Scrolling lists

The visitor overview moves one strip of photos locally. HA keeps four
visits in view and one row of thumbnails on each side. While the strip
moves, the panel sends `W <offset>` to move this window; only one request
is outstanding, and the next one uses the latest position, skipping
intermediate rows. HA answers with `VISIT_ROW`, the eight visit rows and
`+`. This updates the window without replacing the page or its header.
A touch stops the glide. Opening a detail or leaving the page clears the
window.

## Light controls

Light sliders, the white temperature and the colour wheel send while the
finger moves, at most once per 100 ms, plus the final value on release.
HA keeps only the latest pending value for a busy light control and
drops intermediate ones. Other sliders and dials send on release.

## Energy views

The energy row `$<flows and today>` is followed by `$V<mask>\t<mode>`: the
enabled views as a bit mask (overview, profile, flow, balance) and the
current one. Profile data arrives as `$P<series>\t<first>\t<48 values>`,
balance gauges as `$B<five values>`, the live flow by area as
`$F<area>\t<title>\t<total>` followed by up to five
`<area>\t<watts>\t<name>` triples, and `$C` clears loaded profile and
balance data. The panel asks for another view or area with `E <mode> <area>`.

## Maps

For a map card HA sends `MAP <page>\t<title>` instead of `BOARD <page>`;
the title is empty on a page and names the person or tracker in a detail.
While a map is dragged, the panel moves the current pixels with the
finger and sends `M <serial> 0 460 212 <dx> <dy>` for the displayed frame,
at most one move at a time. HA moves the map and renders the next frame
with a new serial, which accepts the move; the panel keeps the rest of the
finger's motion and sends it next. A frame with the same serial only adds
tiles to the same view. The zoom buttons in the frame change the level
within the frame's limits; the panel scales the current pixels until the
new frame arrives.
