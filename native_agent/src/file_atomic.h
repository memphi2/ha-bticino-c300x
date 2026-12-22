#ifndef C300X_FILE_ATOMIC_H
#define C300X_FILE_ATOMIC_H

/* A file that is either the old one or the complete new one.
 *
 * The content goes to "<path>.tmp" in the same directory, is flushed and
 * synced, and takes the place of path with rename(). On any failure the
 * temporary file is removed and path is untouched. The directory is not
 * created; it is synced only with C300X_ATOMIC_SYNC_DIR. */

#include <stddef.h>
#include <stdio.h>

#define C300X_ATOMIC_TEMP_LEN 1040
#define C300X_ATOMIC_KEEP_MODE (-1)
/* flags: also sync the directory, so that the new name survives a power loss. */
#define C300X_ATOMIC_SYNC_DIR 1

/* Opens "<path>.tmp" for writing, closed on exec, and puts its name into
 * temp. NULL when path is empty, the name does not fit or the file cannot be
 * created. */
FILE *c300x_atomic_open(const char *path, char *temp, size_t temp_len);

/* The same for content that nobody else may read or redirect: the temporary
 * file gets a name of its own, "<path>.tmp.XXXXXX", and mode 0600 from the
 * start, so neither a planted name nor a stale one is followed. */
FILE *c300x_atomic_open_private(const char *path, char *temp, size_t temp_len);

/* Flags of the private writer: the new file takes the owner of the one it
 * replaces (none when there is none yet), and a file that already holds the
 * content is left alone. */
#define C300X_ATOMIC_KEEP_OWNER 2
#define C300X_ATOMIC_IF_CHANGED 4

/* Ends what c300x_atomic_open_private began, as c300x_atomic_close does,
 * without syncing the directory; flags is a combination of the two above.
 * Returns 1 when path holds the new content, 2 when it already held it
 * (C300X_ATOMIC_IF_CHANGED), and 0 with "<step>: <reason>" in error when
 * path is untouched: open, write, owner, mode, sync, close or rename, and the
 * system's text for errno. A NULL file is a failed open. */
int c300x_atomic_close_private(
    FILE *file, const char *temp, const char *path, int ok, int mode, int flags, char *error, size_t error_len);

/* Both steps for private content that is already in memory. */
int c300x_write_private(
    const char *path, const void *data, size_t len, int mode, int flags, char *error, size_t error_len);

/* Ends what c300x_atomic_open began. ok is the caller's result of writing;
 * mode is the file's permission bits, or C300X_ATOMIC_KEEP_MODE for what the
 * process's umask gave it; flags is 0 or C300X_ATOMIC_SYNC_DIR. Returns 1 when
 * path holds the new content. */
int c300x_atomic_close(FILE *file, const char *temp, const char *path, int ok, int mode, int flags);

/* Both steps for content that is already in memory. */
int c300x_write_atomic(const char *path, const void *data, size_t len, int mode, int flags);

#endif
