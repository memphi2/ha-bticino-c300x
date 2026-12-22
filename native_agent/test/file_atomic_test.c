/* The atomic write helper: the new content or the old file, never a part,
 * and no temporary file left behind. */
#include "../src/file_atomic.h"

#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static void expect(const char *path, const char *content)
{
    char data[64] = "";
    FILE *file = fopen(path, "r");
    assert(file != NULL);
    size_t size = fread(data, 1, sizeof(data) - 1, file);
    fclose(file);
    data[size] = '\0';
    assert(strcmp(data, content) == 0);
}

static int missing(const char *path)
{
    struct stat info;
    return lstat(path, &info) != 0 && errno == ENOENT;
}

int main(void)
{
    char temp[C300X_ATOMIC_TEMP_LEN], small[8], longer[C300X_ATOMIC_TEMP_LEN + 8];
    struct stat info;
    FILE *file;

    umask(022);
    /* Lines, with the mode the umask gives. */
    file = c300x_atomic_open("lines", temp, sizeof(temp));
    assert(file != NULL && strcmp(temp, "lines.tmp") == 0 && missing("lines"));
    /* A command the agent starts meanwhile does not inherit it. */
    assert(fcntl(fileno(file), F_GETFD) & FD_CLOEXEC);
    assert(fprintf(file, "one\n") > 0);
    assert(c300x_atomic_close(file, temp, "lines", 1, C300X_ATOMIC_KEEP_MODE, 0) == 1);
    expect("lines", "one\n");
    assert(missing("lines.tmp") && stat("lines", &info) == 0 && (info.st_mode & 0777) == 0644);

    /* A failed write keeps the old file and removes the temporary one. */
    file = c300x_atomic_open("lines", temp, sizeof(temp));
    assert(file != NULL && fprintf(file, "half") > 0);
    assert(c300x_atomic_close(file, temp, "lines", 0, C300X_ATOMIC_KEEP_MODE, 0) == 0);
    expect("lines", "one\n");
    assert(missing("lines.tmp"));

    /* So does a refused rename: the target is a directory. */
    assert(mkdir("taken", 0755) == 0);
    assert(c300x_write_atomic("taken", "x", 1, 0600, 0) == 0);
    assert(missing("taken.tmp") && stat("taken", &info) == 0 && S_ISDIR(info.st_mode));

    /* Content from memory, with a mode of its own; empty content too. */
    assert(c300x_write_atomic("whole", "data", 4, 0600, 0) == 1);
    expect("whole", "data");
    assert(stat("whole", &info) == 0 && (info.st_mode & 0777) == 0600 && missing("whole.tmp"));
    assert(c300x_write_atomic("whole", "", 0, 0644, 0) == 1);
    expect("whole", "");
    assert(stat("whole", &info) == 0 && (info.st_mode & 0777) == 0644);

    /* With its directory synced, by a name in the working directory or a full one. */
    char full[PATH_MAX];
    assert(c300x_write_atomic("whole", "synced", 6, C300X_ATOMIC_KEEP_MODE, C300X_ATOMIC_SYNC_DIR) == 1);
    expect("whole", "synced");
    assert(realpath("whole", full) != NULL);
    assert(c300x_write_atomic(full, "full", 4, 0644, C300X_ATOMIC_SYNC_DIR) == 1);
    expect("whole", "full");
    assert(missing("whole.tmp"));

    /* Nothing is created without a name, a directory or room for the name. */
    assert(c300x_atomic_open(NULL, temp, sizeof(temp)) == NULL);
    assert(c300x_atomic_open("", temp, sizeof(temp)) == NULL);
    assert(c300x_atomic_open("lines", small, sizeof(small)) == NULL);
    assert(c300x_atomic_open("absent/file", temp, sizeof(temp)) == NULL && missing("absent"));
    memset(longer, 'a', sizeof(longer) - 1);
    longer[sizeof(longer) - 1] = '\0';
    assert(c300x_write_atomic(longer, "x", 1, 0644, 0) == 0);
    assert(c300x_atomic_close(NULL, temp, "lines", 1, C300X_ATOMIC_KEEP_MODE, 0) == 0);
    expect("lines", "one\n");
    puts("ok");
    return 0;
}
