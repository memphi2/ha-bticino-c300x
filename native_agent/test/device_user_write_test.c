/* The private writer behind the flexisip files and the agent config. Linked
 * with --wrap=fsync,--wrap=fchmod, which reach the writer in the archive. */
#include "../src/device_user.c"
#include <assert.h>

int __real_fsync(int fd);
int __real_fchmod(int fd, mode_t mode);

static long expected_len;
static int synced;
static int fail_sync;

int __wrap_fsync(int fd)
{
    struct stat status;
    assert(fstat(fd, &status) == 0);
    /* Everything is on the file, not left in the stdio buffer. */
    assert(status.st_size == expected_len);
    synced++;
    if (fail_sync) {
        errno = EIO;
        return -1;
    }
    return __real_fsync(fd);
}

int __wrap_fchmod(int fd, mode_t mode)
{
    struct stat status;
    assert(fstat(fd, &status) == 0);
    /* Never readable by others before the final mode is set. */
    assert((status.st_mode & 0077) == 0);
    return __real_fchmod(fd, mode);
}

static void expect_content(const char *path, const char *want)
{
    char buffer[64] = "";
    FILE *fp = fopen(path, "r");

    assert(fp && fgets(buffer, sizeof(buffer), fp) && fclose(fp) == 0);
    assert(strcmp(buffer, want) == 0);
}

/* Nothing but the file itself is left in the directory. */
static void expect_alone(const char *dir)
{
    char listing[512];
    FILE *ls;
    int entries = 0;

    snprintf(listing, sizeof(listing), "ls -A '%s'", dir);
    ls = popen(listing, "r");
    assert(ls != NULL);
    while (fgets(listing, sizeof(listing), ls) != NULL) {
        entries++;
    }
    assert(pclose(ls) == 0 && entries == 1);
}

int main(int argc, char **argv)
{
    char path[C300X_MAX_PATH_LEN], temp[C300X_ATOMIC_TEMP_LEN], error[96] = "";
    struct stat status, before;
    FILE *fp;

    assert(argc == 2);
    snprintf(path, sizeof(path), "%s/accounts.txt", argv[1]);
    umask(0);

    expected_len = 12;
    assert(write_file_atomic(path, "Alice|alice\n", 12, 0644, error, sizeof(error)));
    assert(synced == 1);
    assert(stat(path, &status) == 0 && (status.st_mode & 0777) == 0644);
    expect_content(path, "Alice|alice\n");
    expect_alone(argv[1]);

    assert(write_file_atomic(path, "Alice|alice\n", 12, 0600, error, sizeof(error)));
    assert(stat(path, &status) == 0 && (status.st_mode & 0777) == 0600);

    /* A failing sync is a failed write: the old file stays, no temporary
     * file, and the error names the step and the reason. */
    fail_sync = 1;
    expected_len = 8;
    assert(!write_file_atomic(path, "Bob|bob\n", 8, 0600, error, sizeof(error)));
    assert(strcmp(error, "sync: Input/output error") == 0);
    expect_content(path, "Alice|alice\n");
    expect_alone(argv[1]);
    fail_sync = 0;

    /* The same content is left alone when asked, keeping the file itself. */
    synced = 0;
    expected_len = 12;
    assert(stat(path, &before) == 0);
    fp = c300x_atomic_open_private(path, temp, sizeof(temp));
    assert(fp && fputs("Alice|alice\n", fp) >= 0);
    assert(c300x_atomic_close_private(fp, temp, path, 1, 0600, C300X_ATOMIC_KEEP_OWNER | C300X_ATOMIC_IF_CHANGED,
        error, sizeof(error)) == 2);
    assert(stat(path, &status) == 0 && status.st_ino == before.st_ino);
    assert(synced == 0);
    expect_alone(argv[1]);

    /* New content replaces it under the owner the old file had. */
    expected_len = 8;
    fp = c300x_atomic_open_private(path, temp, sizeof(temp));
    assert(fp && fputs("Bob|bob\n", fp) >= 0);
    assert(c300x_atomic_close_private(fp, temp, path, 1, 0600, C300X_ATOMIC_KEEP_OWNER | C300X_ATOMIC_IF_CHANGED,
        error, sizeof(error)) == 1);
    assert(stat(path, &status) == 0 && status.st_ino != before.st_ino);
    assert(synced == 1);
    assert(status.st_uid == before.st_uid && status.st_gid == before.st_gid);
    expect_content(path, "Bob|bob\n");
    expect_alone(argv[1]);

    /* A failed write by the caller and a failed open say so. */
    fp = c300x_atomic_open_private(path, temp, sizeof(temp));
    errno = ENOSPC;
    assert(c300x_atomic_close_private(fp, temp, path, 0, 0600, 0, error, sizeof(error)) == 0);
    assert(strcmp(error, "write: No space left on device") == 0);
    expect_alone(argv[1]);
    snprintf(temp, sizeof(temp), "%s/missing/accounts.txt", argv[1]);
    assert(!c300x_write_private(temp, "x", 1, 0600, 0, error, sizeof(error)));
    assert(strcmp(error, "open: No such file or directory") == 0);
    expect_content(path, "Bob|bob\n");
    return 0;
}
