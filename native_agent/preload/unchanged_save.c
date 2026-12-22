/*
 * Loaded with LD_PRELOAD into the station's portal program (portal_saves.h),
 * whose files are written again every few minutes, also when nothing in them
 * changed. On the data partition, mounted with sync and a data journal, each
 * such save writes the whole file twice. A save whose content the file
 * already has is left out; every other one goes to GLib as before.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <string.h>
#include <sys/types.h>
#include <unistd.h>

#define SAVE_SYMBOL "g_file_set_contents"

/* gboolean g_file_set_contents(const gchar *, const gchar *, gssize, GError **) */
typedef int (*save_fn)(const char *, const char *, ssize_t, void **);
_Static_assert(sizeof(void *) == sizeof(save_fn), "dlsym result must fit a function pointer");

static ssize_t read_some(int fd, char *buffer, size_t len)
{
    ssize_t got;

    do {
        got = read(fd, buffer, len);
    } while (got < 0 && errno == EINTR);
    return got;
}

/* The file holds exactly len bytes, and they are data. */
static int already_saved(const char *path, const char *data, size_t len)
{
    char buffer[4096];
    size_t done = 0;
    ssize_t got = 1;
    int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    int same = fd >= 0;

    while (same && got > 0) {
        got = read_some(fd, buffer, sizeof(buffer));
        if (got < 0 || (size_t)got > len - done || memcmp(buffer, data + done, (size_t)got) != 0) {
            same = 0;
        } else {
            done += (size_t)got;
        }
    }
    if (fd >= 0) {
        close(fd);
    }
    return same && done == len;
}

int g_file_set_contents(const char *filename, const char *contents, ssize_t length, void **error)
{
    int saved_errno = errno;
    save_fn save;
    void *symbol;

    if (filename != NULL && contents != NULL
        && already_saved(filename, contents, length < 0 ? strlen(contents) : (size_t)length)) {
        errno = saved_errno;
        return 1;
    }
    errno = saved_errno;
    symbol = dlsym(RTLD_NEXT, SAVE_SYMBOL);
    memcpy(&save, &symbol, sizeof(save));
    return save != NULL ? save(filename, contents, length, error) : 0;
}
