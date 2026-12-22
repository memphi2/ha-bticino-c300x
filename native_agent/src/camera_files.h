#ifndef C300X_CAMERA_FILES_H
#define C300X_CAMERA_FILES_H

#include "camera_settings.h"

/*
 * Camera values in the device's files, laid over the originals (overlay.h).
 * The settings file changes with one of its four values, the cut file (high
 * stream) with the cut; everything else in them stays, also what the audio
 * codec switch has in the cut file.
 */
/* The whole text of a file, in memory the caller frees; NULL when it cannot
 * be read or holds a NUL. */
char *c300x_camera_file_text(const char *path);
const char *c300x_camera_settings_path(void);
const char *c300x_camera_crop_path(void);
/* The values of the settings file and, for the high stream, the cut. */
int c300x_camera_files_read(int low, const char *settings_path, const char *crop_path,
    struct c300x_camera_values *values);
int c300x_camera_files_write(int low, const struct c300x_camera_values *now,
    const struct c300x_camera_values *target, const char *settings_path, const char *crop_path,
    const char **error);
int c300x_camera_file_put(const char *path, const char *text, const char **error);

#endif
