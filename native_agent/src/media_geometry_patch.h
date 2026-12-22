#ifndef C300X_MEDIA_GEOMETRY_PATCH_H
#define C300X_MEDIA_GEOMETRY_PATCH_H

#include <sys/types.h>
#include <stddef.h>

enum c300x_media_geometry_state {
    C300X_MEDIA_GEOMETRY_UNKNOWN = -1,
    C300X_MEDIA_GEOMETRY_STOCK = 0,
    C300X_MEDIA_GEOMETRY_PATCHED = 1,
    C300X_MEDIA_GEOMETRY_LCD = 2
};

/* Reconstruct the single expected vendor process name; no discovery or globbing. */
int c300x_media_geometry_process_name(char *buf, size_t len);

/* NULL uses C300X_MEDIA_GEOMETRY_TARGET or the exact vendor media path.
 * A regular file only, no symlink. */
enum c300x_media_geometry_state c300x_media_geometry_state(const char *path);

/* Lays the executable over with the geometry of mode, made from the verified
 * original: 0 (stock, takes the patch off), 1 (960x576) or 2 (800x480). Each
 * allowlisted firmware variant is known by its exact hash, before and after.
 * 2.0.2 is not yet tested on a device. Errors are static
 * strings. The caller serializes it with the configuration files. */
int c300x_media_geometry_apply(int mode, const char **error);

/* The executable the process runs, not the one now at its path.
 * Caller supplies the verified vendor media PID. Missing/unreadable -> UNKNOWN. */
enum c300x_media_geometry_state c300x_media_geometry_running_state(pid_t pid);

#endif
