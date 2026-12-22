/*
 * Loaded with LD_PRELOAD into the Qt 4 display program of firmware 1.7.x and
 * 2.0.x by the start script of the Display patch (qml_patch.sh). Qt takes a
 * touch that moves 4 pixels for the start of a swipe, so a tap with a finger
 * that moves a little is lost. This sets that distance to 16 pixels as the
 * program loads, through Qt's public QApplication::setStartDragDistance; Qt
 * keeps the value for the life of the program. In a program without Qt's
 * QApplication, such as one the display program starts, it does nothing.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <string.h>

#define SWIPE_THRESHOLD_PIXELS 16

/* static void QApplication::setStartDragDistance(int) */
#define SET_SYMBOL "_ZN12QApplication20setStartDragDistanceEi"

typedef void (*set_fn)(int);
_Static_assert(sizeof(void *) == sizeof(set_fn), "dlsym result must fit a function pointer");

__attribute__((constructor)) static void c300x_swipe_threshold(void)
{
    void *symbol = dlsym(RTLD_DEFAULT, SET_SYMBOL);
    set_fn set;

    if (symbol == NULL) {
        /* No message is left behind for the program's own dlerror(). */
        (void)dlerror();
        return;
    }
    memcpy(&set, &symbol, sizeof(set));
    set(SWIPE_THRESHOLD_PIXELS);
}
