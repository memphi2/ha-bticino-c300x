#ifndef C300X_FILE_ATOMIC_H
#define C300X_FILE_ATOMIC_H

/* A file that is either the old one or the complete new one.
 *
 * The content goes to "<path>.tmp" in the same directory, is flushed and
 * synced, and takes the place of path with rename(). On any failure the
 * temporary file is removed and path is untouched. The directory is not
 * synced and is not created. */

#include <stddef.h>
#include <stdio.h>

#define C300X_ATOMIC_TEMP_LEN 1040
#define C300X_ATOMIC_KEEP_MODE (-1)

/* Opens "<path>.tmp" for writing and puts its name into temp. NULL when path
 * is empty, the name does not fit or the file cannot be created. */
FILE *c300x_atomic_open(const char *path, char *temp, size_t temp_len);

/* Ends what c300x_atomic_open began. ok is the caller's result of writing;
 * mode is the file's permission bits, or C300X_ATOMIC_KEEP_MODE for what the
 * process's umask gave it. Returns 1 when path holds the new content. */
int c300x_atomic_close(FILE *file, const char *temp, const char *path, int ok, int mode);

/* Both steps for content that is already in memory. */
int c300x_write_atomic(const char *path, const void *data, size_t len, int mode);

#endif
