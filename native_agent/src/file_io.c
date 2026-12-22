#include "file_io.h"
#include "c300x_agent.h"
#include "file_atomic.h"
#include "sha256.h"
#include "string_util.h"
#include <dirent.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static int file_size_matches(const char *path, long expected_size);

int path_is_directory(const char *path)
{
    DIR *directory;
    if (path == NULL || path[0] == '\0') {
        return 0;
    }
    directory = opendir(path);
    if (directory == NULL) {
        return 0;
    }
    closedir(directory);
    return 1;
}

int path_exists(const char *path)
{
    if (path == NULL || path[0] == '\0') {
        return 0;
    }
    return access(path, F_OK) == 0;
}

int path_is_symlink(const char *path, int *is_symlink)
{
    char target;
    ssize_t read_len;

    if (is_symlink != NULL) {
        *is_symlink = 0;
    }
    if (path == NULL || path[0] == '\0') {
        errno = EINVAL;
        return 0;
    }
    read_len = readlink(path, &target, sizeof(target));
    if (read_len >= 0) {
        if (is_symlink != NULL) {
            *is_symlink = 1;
        }
        return 1;
    }
    if (errno == EINVAL) {
        return 1;
    }
    return 0;
}

int read_bounded_text_file(
    const char *path,
    char *out,
    size_t out_len,
    int *truncated
)
{
    FILE *file;
    size_t read_len;

    if (truncated != NULL) {
        *truncated = 0;
    }
    if (out_len == 0) {
        return 0;
    }
    out[0] = '\0';
    if (path == NULL || path[0] == '\0') {
        return 0;
    }
    file = fopen(path, "rb");
    if (file == NULL) {
        return 0;
    }
    read_len = fread(out, 1, out_len - 1, file);
    out[read_len] = '\0';
    if (truncated != NULL && read_len == out_len - 1 && fgetc(file) != EOF) {
        *truncated = 1;
    }
    fclose(file);
    while (read_len > 0 && (out[read_len - 1] == '\n' || out[read_len - 1] == '\r')) {
        out[--read_len] = '\0';
    }
    return read_len > 0;
}

int path_parent_inplace(char *path)
{
    size_t len;
    char *slash;

    if (path == NULL || path[0] == '\0') {
        return 0;
    }
    len = strlen(path);
    while (len > 1 && path[len - 1] == '/') {
        path[len - 1] = '\0';
        len--;
    }
    slash = strrchr(path, '/');
    if (slash == NULL) {
        return 0;
    }
    if (slash == path) {
        path[1] = '\0';
        return 1;
    }
    *slash = '\0';
    return 1;
}

int mkdir_p(const char *path, mode_t mode)
{
    char buffer[C300X_MAX_PATH_LEN];
    size_t len;

    if (path == NULL || path[0] != '/') {
        return 0;
    }
    if (snprintf(buffer, sizeof(buffer), "%s", path) >= (int)sizeof(buffer)) {
        return 0;
    }
    len = strlen(buffer);
    while (len > 1 && buffer[len - 1] == '/') {
        buffer[--len] = '\0';
    }
    for (char *ptr = buffer + 1; *ptr != '\0'; ptr++) {
        if (*ptr != '/') {
            continue;
        }
        *ptr = '\0';
        if (mkdir(buffer, mode) != 0 && errno != EEXIST) {
            *ptr = '/';
            return 0;
        }
        *ptr = '/';
    }
    return mkdir(buffer, mode) == 0 || errno == EEXIST;
}

int mkdir_parent(const char *path, mode_t mode)
{
    char parent[C300X_MAX_PATH_LEN];

    if (snprintf(parent, sizeof(parent), "%s", path) >= (int)sizeof(parent)) {
        return 0;
    }
    if (!path_parent_inplace(parent)) {
        return 0;
    }
    return mkdir_p(parent, mode);
}

int remove_tree(const char *path)
{
    DIR *directory;
    struct dirent *entry;

    directory = opendir(path);
    if (directory == NULL) {
        return errno == ENOENT;
    }
    while ((entry = readdir(directory)) != NULL) {
        char child[C300X_MAX_PATH_LEN];

        if (strcmp(entry->d_name, ".") == 0 || strcmp(entry->d_name, "..") == 0) {
            continue;
        }
        if (!c300x_join_path(child, sizeof(child), path, entry->d_name)) {
            closedir(directory);
            return 0;
        }
        /* Never descend into a link to a stock directory. Linux reports
         * EISDIR for an actual directory, but unlinks the link itself. */
        if (unlink(child) != 0 && (errno != EISDIR || !remove_tree(child))) {
            closedir(directory);
            return 0;
        }
    }
    closedir(directory);
    return rmdir(path) == 0 || errno == ENOENT;
}

int write_binary_chunk(
    const char *path,
    const unsigned char *data,
    size_t data_len,
    long offset,
    mode_t mode
)
{
    FILE *file;
    int fd;

    if (path == NULL || path[0] == '\0' || offset < 0) {
        return 0;
    }
    if (!mkdir_parent(path, 0755)) {
        return 0;
    }
    if (offset == 0) {
        file = fopen(path, "wb");
    } else {
        if (!file_size_matches(path, offset)) {
            return 0;
        }
        file = fopen(path, "ab");
    }
    if (file == NULL) {
        return 0;
    }
    if (data_len > 0 && fwrite(data, 1, data_len, file) != data_len) {
        (void)fclose(file);
        return 0;
    }
    fd = fileno(file);
    if (fd >= 0) {
        (void)fchmod(fd, mode);
    }
    /* No sync here: this is one small chunk of an upload that is staged, and
     * the staged bundle is checked against its hashes before anything is
     * installed (the install itself syncs, see copy_binary_file). A sync per
     * chunk would block the single poll loop hundreds of times per binary. */
    if (fclose(file) != 0) {
        return 0;
    }
    return 1;
}

int copy_binary_file(const char *source, const char *target, mode_t mode)
{
    char temporary_path[C300X_ATOMIC_TEMP_LEN];
    unsigned char buffer[4096];
    /* The data partition is mounted sync: each write is a journal commit.
     * glibc takes no size from setvbuf without a buffer of the caller's. */
    unsigned char *out_buffer;
    FILE *in;
    FILE *out;
    size_t read_len;
    int ok;

    if (!mkdir_parent(target, 0755)) {
        return 0;
    }
    in = fopen(source, "rbe");
    if (in == NULL) {
        return 0;
    }
    out_buffer = malloc(1 << 16);
    out = out_buffer != NULL ? c300x_atomic_open(target, temporary_path, sizeof(temporary_path)) : NULL;
    if (out == NULL) {
        free(out_buffer);
        fclose(in);
        return 0;
    }
    ok = setvbuf(out, (char *)out_buffer, _IOFBF, 1 << 16) == 0;
    while (ok && (read_len = fread(buffer, 1, sizeof(buffer), in)) > 0) {
        ok = fwrite(buffer, 1, read_len, out) == read_len;
    }
    ok = ok && !ferror(in);
    ok = fclose(in) == 0 && ok;
    ok = c300x_atomic_close(out, temporary_path, target, ok, (int)mode, 0);
    free(out_buffer);
    return ok;
}

int file_content_matches(const char *source, const char *target)
{
    char source_sha[65];
    char target_sha[65];

    if (
        !c300x_sha256_file_hex(source, source_sha, sizeof(source_sha))
        || !c300x_sha256_file_hex(target, target_sha, sizeof(target_sha))
    ) {
        return 0;
    }
    return constant_time_equal(source_sha, strlen(source_sha), target_sha);
}

int copy_binary_file_if_changed(
    const char *source,
    const char *target,
    mode_t mode,
    int *changed
)
{
    if (changed != NULL) {
        *changed = 0;
    }
    if (file_content_matches(source, target)) {
        return 1;
    }
    if (!copy_binary_file(source, target, mode)) {
        return 0;
    }
    if (changed != NULL) {
        *changed = 1;
    }
    return 1;
}

int sha256_hex_matches(const char *path, const char *expected)
{
    char actual[65];

    if (expected == NULL || strlen(expected) != 64) {
        return 0;
    }
    if (!c300x_sha256_file_hex(path, actual, sizeof(actual))) {
        return 0;
    }
    return constant_time_equal(actual, strlen(actual), expected);
}

static int file_size_matches(const char *path, long expected_size)
{
    FILE *file;
    long size;

    file = fopen(path, "rb");
    if (file == NULL) {
        return 0;
    }
    if (fseek(file, 0, SEEK_END) != 0) {
        fclose(file);
        return 0;
    }
    size = ftell(file);
    fclose(file);
    if (size < 0) {
        return 0;
    }
    return size == expected_size;
}
