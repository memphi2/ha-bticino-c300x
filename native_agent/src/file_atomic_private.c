#ifdef __arm__
#ifndef _LARGEFILE64_SOURCE
#define _LARGEFILE64_SOURCE 1
#endif
#endif

#include "file_atomic.h"
#include "file_stat.h"

#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

FILE *c300x_atomic_open_private(const char *path, char *temp, size_t temp_len)
{
    FILE *file = NULL;
    int fd = -1;

    if (path == NULL || path[0] == '\0' || temp == NULL) {
        errno = EINVAL;
    } else if (snprintf(temp, temp_len, "%s.tmp.XXXXXX", path) >= (int)temp_len) {
        errno = ENAMETOOLONG;
    } else {
        fd = mkstemp(temp);
    }
    if (fd >= 0 && (fcntl(fd, F_SETFD, FD_CLOEXEC) != 0 || (file = fdopen(fd, "w")) == NULL)) {
        int saved = errno;

        (void)close(fd);
        (void)unlink(temp);
        errno = saved;
    }
    return file;
}

/* Whether both files hold the same bytes; unreadable counts as different. */
static int same_content(const char *left_path, const char *right_path)
{
    FILE *left = fopen(left_path, "rbe");
    FILE *right = left != NULL ? fopen(right_path, "rbe") : NULL;
    unsigned char left_buffer[2048];
    unsigned char right_buffer[2048];
    int equal = right != NULL;

    while (equal) {
        size_t left_read = fread(left_buffer, 1, sizeof(left_buffer), left);
        size_t right_read = fread(right_buffer, 1, sizeof(right_buffer), right);

        equal = left_read == right_read && memcmp(left_buffer, right_buffer, left_read) == 0;
        if (equal && left_read < sizeof(left_buffer)) {
            equal = !ferror(left) && !ferror(right);
            break;
        }
    }
    if (right != NULL) {
        (void)fclose(right);
    }
    if (left != NULL) {
        (void)fclose(left);
    }
    return equal;
}

/* Gives the new file the owner of the one at path; a first file has none. */
static int keep_owner(int fd, const char *path)
{
    c300x_file_stat old;

    if (c300x_path_stat(path, &old) != 0) {
        return errno == ENOENT;
    }
    return fchown(fd, old.st_uid, old.st_gid) == 0;
}

static int failed(const char *step, char *error, size_t error_len)
{
    int code = errno != 0 ? errno : EIO;

    if (error != NULL && error_len > 0) {
        snprintf(error, error_len, "%s: %s", step, strerror(code));
    }
    return 0;
}

int c300x_atomic_close_private(
    FILE *file, const char *temp, const char *path, int ok, int mode, int flags, char *error, size_t error_len)
{
    const char *step = NULL;
    int unchanged = 0;
    int fd;

    if (file == NULL) {
        return failed("open", error, error_len);
    }
    fd = fileno(file);
    if (!ok || fflush(file) != 0) {
        step = "write";
    } else if ((flags & C300X_ATOMIC_IF_CHANGED) && same_content(temp, path)) {
        /* Compare flushed bytes before syncing a file we will discard. */
        unchanged = 1;
    } else if ((flags & C300X_ATOMIC_KEEP_OWNER) && !keep_owner(fd, path)) {
        step = "owner";
    } else if (mode != C300X_ATOMIC_KEEP_MODE && fchmod(fd, (mode_t)mode) != 0) {
        step = "mode";
    } else if (fsync(fd) != 0) {
        step = "sync";
    }
    if (step != NULL) {
        int saved = errno;

        (void)fclose(file);
        (void)unlink(temp);
        errno = saved;
        return failed(step, error, error_len);
    }
    if (fclose(file) != 0) {
        step = "close";
    } else if (unchanged) {
        (void)unlink(temp);
        return 2;
    } else if (rename(temp, path) != 0) {
        step = "rename";
    }
    if (step != NULL) {
        int saved = errno;

        (void)unlink(temp);
        errno = saved;
        return failed(step, error, error_len);
    }
    return 1;
}

int c300x_write_private(
    const char *path, const void *data, size_t len, int mode, int flags, char *error, size_t error_len)
{
    char temp[C300X_ATOMIC_TEMP_LEN];
    FILE *file = c300x_atomic_open_private(path, temp, sizeof(temp));

    return c300x_atomic_close_private(file, temp, path, file == NULL || fwrite(data, 1, len, file) == len, mode,
        flags, error, error_len);
}
