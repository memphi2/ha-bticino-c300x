#ifndef C300X_DISPLAY_TOUCH_H
#define C300X_DISPLAY_TOUCH_H

/* The swipe threshold of the Qt 4 display (firmware 1.7.x and 2.0.x): 4 pixels
 * as shipped, so a tap with a finger that moves a little becomes a swipe and is
 * lost. The start script of the Display patch (qml_patch.sh) preloads the
 * library preload/swipe_threshold.c into the display program, which sets it
 * to 16 pixels. It belongs to the Display patch and comes and goes with it.
 *
 * "library PATH": writes the library the agent carries to PATH when PATH
 * holds anything else; prints one JSON line. */
int c300x_display_touch_cli(int argc, char **argv);

#endif
