#ifdef __arm__
#ifndef _LARGEFILE64_SOURCE
#define _LARGEFILE64_SOURCE 1
#endif
#endif

#include "overlay_mount.h"

#include "file_io.h"
#include "file_stat.h"
#include "sha256.h"

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/statvfs.h>
#include <unistd.h>

#define STACKED_MAX 8

static int emulated(void)
{
    const char *value = getenv("C300X_OVERLAY_EMULATE");
    return value != NULL && strcmp(value, "1") == 0;
}

const char *c300x_overlay_run_dir(void)
{
    const char *path = getenv("C300X_OVERLAY_RUN");
    return path != NULL && path[0] != '\0' ? path : "/var/volatile/c300x-overlay";
}

int c300x_overlay_key(const char *target, char *out, size_t out_len)
{
    const char *name = strrchr(target, '/');
    char sha[65];
    int written;

    if (target[0] != '/' || name[1] == '\0' || strlen(target) >= C300X_OVERLAY_NAME
        || !c300x_sha256_bytes_hex((const unsigned char *)target, strlen(target), sha, sizeof(sha))) {
        return 0;
    }
    written = snprintf(out, out_len, "%.60s-%.16s", name + 1, sha);
    return written > 0 && (size_t)written < out_len;
}

static int run_path(const char *part, const char *key, char *out, size_t out_len)
{
    int written = snprintf(out, out_len, "%s/%s%s%s", c300x_overlay_run_dir(), part, key[0] != '\0' ? "/" : "", key);
    return written > 0 && (size_t)written < out_len;
}

static long long tree_bytes(const char *path)
{
    c300x_file_stat status;
    DIR *directory;
    struct dirent *entry;
    long long total = 0;

    if (c300x_link_stat(path, &status) != 0) {
        return -1;
    }
    if (!S_ISDIR(status.st_mode)) {
        return S_ISREG(status.st_mode) ? (long long)status.st_blocks * 512 : 0;
    }
    if ((directory = opendir(path)) == NULL) {
        return -1;
    }
    while (total >= 0 && (entry = readdir(directory)) != NULL) {
        char child[C300X_OVERLAY_PATH];
        long long bytes;

        if (strcmp(entry->d_name, ".") == 0 || strcmp(entry->d_name, "..") == 0) {
            continue;
        }
        bytes = snprintf(child, sizeof(child), "%s/%s", path, entry->d_name) < (int)sizeof(child)
            ? tree_bytes(child) : -1;
        total = bytes < 0 ? -1 : total + bytes;
    }
    closedir(directory);
    return total;
}

long long c300x_overlay_ram_bytes(void)
{
    char live[C300X_OVERLAY_PATH];

    return run_path("live", "", live, sizeof(live)) ? tree_bytes(live) : -1;
}

/* Field 5 of a mountinfo line is the mount point. */
static int is_mount_point(const char *path)
{
    char line[1024];
    FILE *file = fopen("/proc/self/mountinfo", "re");
    int found = 0;

    if (file == NULL) {
        return 0;
    }
    while (!found && fgets(line, sizeof(line), file) != NULL) {
        char point[C300X_OVERLAY_PATH];
        found = sscanf(line, "%*s %*s %*s %*s %599s", point) == 1 && strcmp(point, path) == 0;
    }
    fclose(file);
    return found;
}

/* The data partition is a mount of its own, so the stock view of / does not
   show its files; it gets a bind of its own there, again without the covers. */
static int stock_data_partition(void)
{
    const char *data = getenv("C300X_OVERLAY_DATA");
    char stock[C300X_OVERLAY_PATH];

    data = data != NULL && data[0] == '/' ? data : "/home/bticino/cfg/extra";
    if (!is_mount_point(data)) {
        return 1;
    }
    return run_path("stock", data + 1, stock, sizeof(stock))
        && (is_mount_point(stock) || mount(data, stock, NULL, MS_BIND, NULL) == 0);
}

int c300x_overlay_mount_prepare(void)
{
    char live[C300X_OVERLAY_PATH], stock[C300X_OVERLAY_PATH];

    if (!run_path("live", "", live, sizeof(live)) || !run_path("stock", "", stock, sizeof(stock))
        || !mkdir_p(live, 0755) || !mkdir_p(stock, 0755)) {
        return 0;
    }
    if (emulated()) {
        return 1;
    }
    return (is_mount_point(stock) || mount("/", stock, NULL, MS_BIND, NULL) == 0) && stock_data_partition();
}

static int exists(const char *path)
{
    c300x_file_stat st;
    return c300x_link_stat(path, &st) == 0;
}

int c300x_overlay_mount_covered(const char *target)
{
    char key[96], kept[C300X_OVERLAY_PATH];

    if (!emulated()) {
        return is_mount_point(target);
    }
    return c300x_overlay_key(target, key, sizeof(key)) && run_path("stock", key, kept, sizeof(kept)) && exists(kept);
}

int c300x_overlay_mount_original(const char *target, char *out, size_t out_len)
{
    char key[96];

    if (!c300x_overlay_mount_prepare() || !c300x_overlay_key(target, key, sizeof(key))) {
        return 0;
    }
    return emulated() ? run_path("stock", key, out, out_len) : run_path("stock", target + 1, out, out_len);
}

int c300x_overlay_mount_stock(const char *target, char *out, size_t out_len)
{
    char key[96];

    if (!c300x_overlay_mount_prepare() || !c300x_overlay_key(target, key, sizeof(key))) {
        return 0;
    }
    if (!emulated()) {
        return run_path("stock", target + 1, out, out_len);
    }
    return c300x_overlay_mount_covered(target) ? run_path("stock", key, out, out_len)
        : snprintf(out, out_len, "%s", target) < (int)out_len;
}

static int join(const char *base, const char *name, char *out, size_t out_len)
{
    return (strcmp(name, ".") == 0 ? snprintf(out, out_len, "%s", base)
        : snprintf(out, out_len, "%s/%s", base, name)) < (int)out_len;
}

int c300x_overlay_mount_matches(const struct c300x_overlay_image *image)
{
    char base[C300X_OVERLAY_PATH], path[C300X_OVERLAY_PATH], sha[65];
    c300x_file_stat st;

    if (!c300x_overlay_mount_stock(image->target, base, sizeof(base)) || c300x_path_stat(base, &st) != 0
        || (image->tree ? !S_ISDIR(st.st_mode) : !S_ISREG(st.st_mode))) {
        return 0;
    }
    for (size_t i = 0; i < image->count; i++) {
        const struct c300x_overlay_record *record = &image->records[i];
        if (!join(base, record->name, path, sizeof(path))) {
            return 0;
        }
        if (strcmp(record->stock, "-") == 0 ? exists(path)
            : !c300x_sha256_file_hex(path, sha, sizeof(sha)) || strcmp(sha, record->stock) != 0) {
            return 0;
        }
    }
    return 1;
}

static int write_content(const char *path, const void *data, size_t len, unsigned mode, uid_t uid, gid_t gid)
{
    FILE *file = fopen(path, "wbe");
    int ok;

    if (file == NULL) {
        return 0;
    }
    ok = len == 0 || fwrite(data, 1, len, file) == len;
    ok = fflush(file) == 0 && ok;
    ok = (fchown(fileno(file), uid, gid) == 0 || errno == EPERM) && fchmod(fileno(file), (mode_t)mode) == 0 && ok;
    return fclose(file) == 0 && ok;
}

/* The folder as the original has it, in RAM only as folders and links: each
 * file is an absolute link to the original, which stays readable under
 * `original` (the bind of / or, emulated, the original moved aside) while the
 * patch lies over it. Folders are real ones, so that a page finds the pages
 * and images it names relative to itself beside it. build() then puts the
 * changed files in place of their links. */
static int link_tree(const char *source, const char *original, const char *dest)
{
    c300x_file_stat st;
    struct dirent *entry;
    DIR *directory;
    int ok = 1;

    if (c300x_path_stat(source, &st) != 0 || (mkdir(dest, 0755) != 0 && errno != EEXIST)
        || (directory = opendir(source)) == NULL) {
        return 0;
    }
    while (ok && (entry = readdir(directory)) != NULL) {
        char from[C300X_OVERLAY_PATH], to[C300X_OVERLAY_PATH], link[C300X_OVERLAY_PATH];
        c300x_file_stat item;

        if (strcmp(entry->d_name, ".") == 0 || strcmp(entry->d_name, "..") == 0) {
            continue;
        }
        ok = join(source, entry->d_name, from, sizeof(from)) && join(dest, entry->d_name, to, sizeof(to))
            && join(original, entry->d_name, link, sizeof(link)) && c300x_link_stat(from, &item) == 0;
        if (ok && S_ISDIR(item.st_mode)) {
            ok = link_tree(from, link, to);
        } else if (ok) {
            ok = S_ISREG(item.st_mode) && symlink(link, to) == 0;
        }
    }
    closedir(directory);
    if (!ok) return 0;
    int fd = open(dest, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return 0;
    ok = (fchown(fd, st.st_uid, st.st_gid) == 0 || errno == EPERM)
        && fchmod(fd, st.st_mode & 07777) == 0;
    return close(fd) == 0 && ok;
}

static int remove_any(const char *path)
{
    c300x_file_stat st;

    if (c300x_link_stat(path, &st) != 0) {
        return errno == ENOENT;
    }
    return S_ISDIR(st.st_mode) ? remove_tree(path) : unlink(path) == 0;
}

/* The background picker enumerates regular files, not links. Share the
 * validated folder as a whole only after all patch writes have finished. */
static int share_backgrounds(const struct c300x_overlay_image *image, const char *path, const char *original)
{
    static const char name[] = "images/background";
    char folder[C300X_OVERLAY_PATH], stock[C300X_OVERLAY_PATH];
    c300x_file_stat st;

    if (!join(path, name, folder, sizeof(folder))) return 0;
    if (c300x_link_stat(folder, &st) != 0) return errno == ENOENT;
    if (!S_ISDIR(st.st_mode)) return 1;
    for (size_t i = 0; i < image->count; i++) {
        const char *file = image->records[i].name;
        if (strncmp(file, name, sizeof(name) - 1) == 0 && file[sizeof(name) - 1] == '/') return 1;
    }
    return join(original, name, stock, sizeof(stock)) && remove_tree(folder) && symlink(stock, folder) == 0;
}

/* The patched file or folder, built next to where it will be used. */
static int build(const struct c300x_overlay_image *image, const char *path)
{
    char base[C300X_OVERLAY_PATH], original[C300X_OVERLAY_PATH];
    c300x_file_stat st;

    if (!remove_any(path) || !c300x_overlay_mount_stock(image->target, base, sizeof(base))
        || c300x_path_stat(base, &st) != 0
        || (image->tree && (!c300x_overlay_mount_original(image->target, original, sizeof(original))
            || !link_tree(base, original, path)))) {
        return 0;
    }
    for (size_t i = 0; i < image->count; i++) {
        const struct c300x_overlay_record *record = &image->records[i];
        char file[C300X_OVERLAY_PATH];
        if (!join(path, record->name, file, sizeof(file))) {
            return 0;
        }
        /* A changed file takes the place of its link: never written through it. */
        if (strcmp(record->sha, "-") == 0 ? unlink(file) != 0
            : (image->tree && (!mkdir_parent(file, 0755) || (unlink(file) != 0 && errno != ENOENT)))
                || !write_content(file, record->data, record->len, record->mode, st.st_uid, st.st_gid)) {
            return 0;
        }
    }
    return !image->tree || share_backgrounds(image, path, original);
}

static int emulate_cover(const char *target, const char *key, const char *built)
{
    char kept[C300X_OVERLAY_PATH];

    if (!run_path("stock", key, kept, sizeof(kept))) {
        return 0;
    }
    if (exists(kept)) {
        return remove_any(target) && rename(built, target) == 0;
    }
    if (rename(target, kept) != 0) {
        return 0;
    }
    if (rename(built, target) == 0) {
        return 1;
    }
    (void)rename(kept, target);
    return 0;
}

/* What lies over a file on the read-only root is read-only too: the agent's
 * own check of the station's display programs reads it. */
static int bind(const char *live, const char *target)
{
    struct statvfs fs;
    int readonly = statvfs(target, &fs) == 0 && (fs.f_flag & ST_RDONLY);

    if (mount(live, target, NULL, MS_BIND, NULL) != 0) {
        return 0;
    }
    if (readonly && mount(NULL, target, NULL, MS_BIND | MS_REMOUNT | MS_RDONLY, NULL) != 0) {
        (void)umount2(target, MNT_DETACH);
        return 0;
    }
    return 1;
}

int c300x_overlay_mount_cover(const struct c300x_overlay_image *image)
{
    char key[96], live[C300X_OVERLAY_PATH], built[C300X_OVERLAY_PATH + 8];

    if (!c300x_overlay_mount_prepare() || !c300x_overlay_key(image->target, key, sizeof(key))
        || !run_path("live", key, live, sizeof(live))) {
        return 0;
    }
    snprintf(built, sizeof(built), "%s.new", live);
    if (!build(image, built)) {
        (void)remove_any(built);
        return 0;
    }
    if (emulated()) {
        return emulate_cover(image->target, key, built);
    }
    /* A program that has the old content open keeps it: a lazy unmount, and
     * the new content is another file. */
    return c300x_overlay_mount_uncover(image->target) && rename(built, live) == 0
        && bind(live, image->target);
}

int c300x_overlay_mount_uncover(const char *target)
{
    char key[96], path[C300X_OVERLAY_PATH];

    if (!c300x_overlay_key(target, key, sizeof(key))) {
        return 0;
    }
    if (emulated()) {
        return !c300x_overlay_mount_covered(target)
            || (run_path("stock", key, path, sizeof(path)) && remove_any(target) && rename(path, target) == 0);
    }
    for (int i = 0; i < STACKED_MAX && is_mount_point(target); i++) {
        if (umount2(target, MNT_DETACH) != 0) {
            return 0;
        }
    }
    return !is_mount_point(target) && run_path("live", key, path, sizeof(path)) && remove_any(path);
}
