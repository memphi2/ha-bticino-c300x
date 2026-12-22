#include "file_atomic.h"

#include <fcntl.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

FILE *c300x_atomic_open(const char *path, char *temp, size_t temp_len)
{
    if (path == NULL || path[0] == '\0' || temp == NULL
        || snprintf(temp, temp_len, "%s.tmp", path) >= (int)temp_len) {
        return NULL;
    }
    return fopen(temp, "we");
}

int c300x_atomic_close(FILE *file, const char *temp, const char *path, int ok, int mode, int flags)
{
    char dir[C300X_ATOMIC_TEMP_LEN];
    const char *slash;
    int fd;

    if (file == NULL) {
        return 0;
    }
    ok = fflush(file) == 0 && ok;
    if (mode != C300X_ATOMIC_KEEP_MODE) {
        ok = fchmod(fileno(file), (mode_t)mode) == 0 && ok;
    }
    ok = fsync(fileno(file)) == 0 && ok;
    ok = fclose(file) == 0 && ok;
    if (!ok || rename(temp, path) != 0) {
        (void)unlink(temp);
        return 0;
    }
    if (!(flags & C300X_ATOMIC_SYNC_DIR)) {
        return 1;
    }
    slash = strrchr(path, '/');
    snprintf(dir, sizeof(dir), "%.*s", slash == NULL || slash == path ? 1 : (int)(slash - path),
        slash == NULL ? "." : path);
    fd = open(dir, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    ok = fd >= 0 && fsync(fd) == 0;
    return (fd < 0 || close(fd) == 0) && ok;
}

int c300x_write_atomic(const char *path, const void *data, size_t len, int mode, int flags)
{
    char temp[C300X_ATOMIC_TEMP_LEN];
    FILE *file = c300x_atomic_open(path, temp, sizeof(temp));

    return file && c300x_atomic_close(file, temp, path, fwrite(data, 1, len, file) == len, mode, flags);
}
