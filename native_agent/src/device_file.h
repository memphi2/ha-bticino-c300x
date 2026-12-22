#ifndef C300X_DEVICE_FILE_H
#define C300X_DEVICE_FILE_H

#include <stddef.h>
#include <sys/types.h>

/* Files of the station: read them whole, replace them atomically. All
 * functions return nonzero on success. */

#define C300X_DEVICE_FILE_MAX 262144
int c300x_device_file_sync_parents(const char *path);

/* The whole file, NUL-terminated, in memory the caller frees. */
int c300x_device_file_read(const char *path, char **data, size_t *len, mode_t *mode);
/* Temp file, fsync, rename: the target is the old or the new content, never
 * a part of it. An existing target keeps its owner and mode, a new one gets
 * 0600. */
int c300x_device_file_write(const char *path, const char *data, size_t len);
int c300x_device_file_mkdir_p(const char *path);

#endif
