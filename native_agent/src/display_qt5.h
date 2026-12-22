#ifndef C300X_DISPLAY_QT5_H
#define C300X_DISPLAY_QT5_H

#include <stddef.h>

/* Firmware 3.0.x keeps its display files as Qt resources inside the BtClass
 * program. "extract DIR REL..." writes the named files of the display program into
 * DIR; "pack ROOT OUT REL..." writes the files ROOT/REL as a Qt resource file
 * under skins/default, which qrc_overlay.so registers ahead of the program's
 * own; "overlay PATH" writes that preload library, carried in the agent, to
 * PATH; "keep", "kept" and "start" are the kept pages (display_qt5_pages.h). Prints one
 * JSON line; the Display patch script calls it. */
int c300x_display_qt5_cli(int argc, char **argv);

/* The named display files of the program into DIR. NULL, or the error. */
const char *c300x_display_qt5_extract(const char *dir, char *const *rels, int count, unsigned *written);
/* rels[i] as a resource file at OUT, with data[i] of lens[i] bytes, or with
 * data NULL read below root; "import QtQuick 1.1" lines become 2.7 again.
 * NULL, or the error. */
const char *c300x_display_qt5_pack(const char *root, const char *out, char *const *rels,
    const unsigned char *const *data, const size_t *lens, int count, unsigned *files);

#endif
