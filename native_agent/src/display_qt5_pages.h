#ifndef C300X_DISPLAY_QT5_PAGES_H
#define C300X_DISPLAY_QT5_PAGES_H

/* The display pages of firmware 3.0.x as the agent keeps them on the data
 * partition: of a file of the display program only the changes to it, of a
 * page of the agent nothing (overlay_image.h). The resource file the display
 * loads lies in RAM, built from them at every start of the station.
 *
 * "keep VENDOR TREE OUT REL...": writes the files TREE/REL as the resource
 * file OUT and keeps them; VENDOR holds the display program's own files
 * (--display-qt5 extract). Without REL nothing is kept and OUT goes.
 * "kept VENDOR DIR": writes the kept pages into DIR. "start": see below.
 * Prints one JSON line; the Display patch script calls it. */
int c300x_display_qt5_pages_cli(int argc, char **argv);

/* "start", run by the start script after the overlay's boot step, before the
 * display: the resource file in RAM from the kept pages, if it is not there
 * yet and the patches are not held. 1 also when none are kept. */
int c300x_display_qt5_pages_start(void);

#endif
