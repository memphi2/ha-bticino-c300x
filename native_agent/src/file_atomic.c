#include "file_atomic.h"

#include <sys/stat.h>
#include <unistd.h>

FILE *c300x_atomic_open(const char *path, char *temp, size_t temp_len)
{
    if (path == NULL || path[0] == '\0' || temp == NULL
        || snprintf(temp, temp_len, "%s.tmp", path) >= (int)temp_len) {
        return NULL;
    }
    return fopen(temp, "w");
}

int c300x_atomic_close(FILE *file, const char *temp, const char *path, int ok, int mode)
{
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
    return 1;
}

int c300x_write_atomic(const char *path, const void *data, size_t len, int mode)
{
    char temp[C300X_ATOMIC_TEMP_LEN];
    FILE *file = c300x_atomic_open(path, temp, sizeof(temp));

    if (file == NULL) {
        return 0;
    }
    return c300x_atomic_close(file, temp, path, fwrite(data, 1, len, file) == len, mode);
}
