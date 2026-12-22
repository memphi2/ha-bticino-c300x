#ifdef __arm__
#ifndef _LARGEFILE64_SOURCE
#define _LARGEFILE64_SOURCE 1
#endif
#endif

#include "overlay.h"

#include "device_file.h"
#include "file_atomic.h"
#include "file_io.h"
#include "file_stat.h"
#include "overlay_adopt.h"
#include "overlay_takeover.h"
#include "overlay_image.h"
#include "overlay_mount.h"
#include "overlay_store.h"
#include "overlay_trial.h"
#include "sha256.h"

#include <dirent.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define BOOT_SECONDS 30

static void set_error(char *error, size_t error_len, const char *message)
{
    if (error != NULL && error_len > 0) {
        snprintf(error, error_len, "%s", message);
    }
}

int c300x_overlay_held(void)
{
    char path[C300X_OVERLAY_PATH];
    return c300x_overlay_store_path("held", path, sizeof(path)) && access(path, F_OK) == 0;
}

/* Back to what is kept for this target, or to the original. */
static void recover(const char *target)
{
    char path[C300X_OVERLAY_PATH];
    struct c300x_overlay_image image;

    if (c300x_overlay_image_path(target, path, sizeof(path)) && c300x_overlay_image_load(path, &image, 1)) {
        if (!c300x_overlay_mount_matches(&image) || !c300x_overlay_image_built(&image)
            || !c300x_overlay_mount_cover(&image)) {
            (void)c300x_overlay_mount_uncover(target);
        }
        c300x_overlay_image_free(&image);
        return;
    }
    (void)c300x_overlay_mount_uncover(target);
}

/* Held patches stay off. Before an earlier agent's patches are taken over the
 * root is not the original yet: nothing is built on it. */
static int writable(char *error, size_t error_len)
{
    if (c300x_overlay_held()) {
        set_error(error, error_len, "overlay_held");
        return 0;
    }
    if (c300x_overlay_takeover_pending()) {
        set_error(error, error_len, "overlay_takeover_pending");
        return 0;
    }
    return 1;
}

static int drop_locked(const char *target, char *error, size_t error_len)
{
    char path[C300X_OVERLAY_PATH];

    if (!c300x_overlay_image_path(target, path, sizeof(path))) {
        set_error(error, error_len, "overlay_path_invalid");
        return 0;
    }
    if (access(path, F_OK) == 0 && (unlink(path) != 0 || !c300x_device_file_sync_parents(path))) {
        set_error(error, error_len, "overlay_store_failed");
        return 0;
    }
    if (!c300x_overlay_mount_uncover(target)) {
        set_error(error, error_len, "overlay_unmount_failed");
        return 0;
    }
    return 1;
}

/* Saved first under another name, so a patch that cannot be laid over never
 * waits for the next boot. */
static int commit(const struct c300x_overlay_image *image, char *error, size_t error_len)
{
    char path[C300X_OVERLAY_PATH], fresh[C300X_OVERLAY_PATH + 8];

    if (!c300x_overlay_image_path(image->target, path, sizeof(path)) || !mkdir_parent(path, 0755)) {
        set_error(error, error_len, "overlay_store_failed");
        return 0;
    }
    snprintf(fresh, sizeof(fresh), "%s.new", path);
    if (!c300x_overlay_image_save(fresh, image)) {
        set_error(error, error_len, "overlay_store_failed");
        return 0;
    }
    if (!c300x_overlay_mount_cover(image)) {
        (void)unlink(fresh);
        recover(image->target);
        set_error(error, error_len, "overlay_mount_failed");
        return 0;
    }
    if (rename(fresh, path) != 0 || !c300x_device_file_sync_parents(path)) {
        (void)unlink(fresh);
        recover(image->target);
        set_error(error, error_len, "overlay_store_failed");
        return 0;
    }
    return 1;
}

static int put_locked(const char *target, const void *data, size_t len, char *error, size_t error_len)
{
    char stock[C300X_OVERLAY_PATH];
    struct c300x_overlay_image image;
    struct c300x_overlay_record *record;
    c300x_file_stat st;
    int ok = 0;

    if (!writable(error, error_len)) {
        return 0;
    }
    c300x_overlay_image_init(&image, target, 0);
    record = c300x_overlay_image_add(&image);
    if (record == NULL || !c300x_overlay_mount_stock(target, stock, sizeof(stock))
        || c300x_path_stat(stock, &st) != 0 || !S_ISREG(st.st_mode)
        || !c300x_sha256_file_hex(stock, record->stock, sizeof(record->stock))
        || !c300x_sha256_bytes_hex(data, len, record->sha, sizeof(record->sha))) {
        set_error(error, error_len, "overlay_original_unreadable");
    } else if (strcmp(record->stock, record->sha) == 0) {
        ok = drop_locked(target, error, error_len);
    } else {
        snprintf(record->name, sizeof(record->name), ".");
        record->mode = st.st_mode & 07777;
        record->data = data;
        record->len = len;
        ok = commit(&image, error, error_len);
    }
    c300x_overlay_image_free(&image);
    return ok;
}

int c300x_overlay_put(const char *target, const void *data, size_t len, char *error, size_t error_len)
{
    int lock = c300x_overlay_lock();
    int ok;

    if (lock < 0) {
        set_error(error, error_len, "overlay_lock_failed");
        return 0;
    }
    ok = put_locked(target, data, len, error, error_len);
    close(lock);
    return ok;
}

int c300x_overlay_drop(const char *target, char *error, size_t error_len)
{
    int lock = c300x_overlay_lock();
    int ok;

    if (lock < 0) {
        set_error(error, error_len, "overlay_lock_failed");
        return 0;
    }
    ok = drop_locked(target, error, error_len);
    close(lock);
    return ok;
}

int c300x_overlay_stock_path(const char *target, char *out, size_t out_len)
{
    return c300x_overlay_mount_stock(target, out, out_len);
}

int c300x_overlay_original_path(const char *target, char *out, size_t out_len)
{
    return c300x_overlay_mount_original(target, out, out_len);
}

int c300x_overlay_covered(const char *target)
{
    return c300x_overlay_mount_covered(target);
}

int c300x_overlay_kept(const char *target)
{
    char path[C300X_OVERLAY_PATH];
    return c300x_overlay_image_path(target, path, sizeof(path)) && access(path, F_OK) == 0;
}

/* Adds every file of the folder that is not the original's, read from source. */
static int collect(struct c300x_overlay_image *image, const char *source, const char *stock, const char *below)
{
    char base[C300X_OVERLAY_PATH];
    struct dirent *entry;
    DIR *directory;
    int ok = 1;

    if (snprintf(base, sizeof(base), "%s%s%s", source, below[0] != '\0' ? "/" : "", below) >= (int)sizeof(base)
        || (directory = opendir(base)) == NULL) {
        return 0;
    }
    while (ok && (entry = readdir(directory)) != NULL) {
        char name[C300X_OVERLAY_NAME], patched[C300X_OVERLAY_PATH], original[C300X_OVERLAY_PATH];
        char sha[65], stock_sha[65] = "-";
        struct c300x_overlay_record *record;
        c300x_file_stat st;

        if (strcmp(entry->d_name, ".") == 0 || strcmp(entry->d_name, "..") == 0) {
            continue;
        }
        ok = snprintf(name, sizeof(name), "%s%s%s", below, below[0] != '\0' ? "/" : "", entry->d_name)
                < (int)sizeof(name)
            && snprintf(patched, sizeof(patched), "%s/%s", source, name) < (int)sizeof(patched)
            && snprintf(original, sizeof(original), "%s/%s", stock, name) < (int)sizeof(original)
            && c300x_link_stat(patched, &st) == 0;
        if (ok && S_ISDIR(st.st_mode)) {
            ok = collect(image, source, stock, name);
            continue;
        }
        ok = ok && S_ISREG(st.st_mode) && c300x_sha256_file_hex(patched, sha, sizeof(sha))
            && (access(original, F_OK) != 0 || c300x_sha256_file_hex(original, stock_sha, sizeof(stock_sha)));
        if (!ok || strcmp(sha, stock_sha) == 0) {
            continue;
        }
        ok = (record = c300x_overlay_image_add(image)) != NULL
            && c300x_overlay_read(patched, &record->owned, &record->len);
        if (ok) {
            snprintf(record->name, sizeof(record->name), "%s", name);
            snprintf(record->stock, sizeof(record->stock), "%s", stock_sha);
            snprintf(record->sha, sizeof(record->sha), "%s", sha);
            record->mode = c300x_path_stat(original, &st) == 0 ? st.st_mode & 07777 : 0644;
            record->data = record->owned;
        }
    }
    closedir(directory);
    return ok;
}

static int put_tree_locked(const char *directory, const char *source, int next_boot, char *error, size_t error_len)
{
    char stock[C300X_OVERLAY_PATH];
    struct c300x_overlay_image image;
    int ok;

    if (!writable(error, error_len)) {
        return 0;
    }
    c300x_overlay_image_init(&image, directory, 1);
    ok = c300x_overlay_mount_stock(directory, stock, sizeof(stock)) && collect(&image, source, stock, "");
    if (!ok) {
        set_error(error, error_len, "overlay_read_failed");
    } else if (next_boot) {
        ok = c300x_overlay_trial_begin(directory, error, error_len);
        if (ok && !(ok = c300x_overlay_store_save(&image))) {
            set_error(error, error_len, "overlay_store_failed");
        }
    } else if (image.count == 0) {
        ok = drop_locked(directory, error, error_len);
    } else {
        ok = commit(&image, error, error_len);
    }
    c300x_overlay_image_free(&image);
    return ok;
}

static int put_tree(const char *directory, const char *source, int next_boot, char *error, size_t error_len)
{
    int lock = c300x_overlay_lock();
    int ok;

    if (lock < 0) {
        set_error(error, error_len, "overlay_lock_failed");
        return 0;
    }
    ok = put_tree_locked(directory, source, next_boot, error, error_len);
    close(lock);
    return ok;
}

int c300x_overlay_put_tree(const char *directory, const char *source, char *error, size_t error_len)
{
    return put_tree(directory, source, 0, error, error_len);
}

/* Every kept patch; apply lays those over that are not yet. */
static int each_image(int apply, int *kept, int *active)
{
    char folder[C300X_OVERLAY_PATH], path[C300X_OVERLAY_PATH];
    struct dirent *entry;
    DIR *directory;
    int ok = 1;

    *kept = 0;
    *active = 0;
    if (!c300x_overlay_store_path(".", folder, sizeof(folder)) || (directory = opendir(folder)) == NULL) {
        return 1;
    }
    while ((entry = readdir(directory)) != NULL) {
        const char *suffix = strstr(entry->d_name, C300X_OVERLAY_SUFFIX);
        struct c300x_overlay_image image;
        int there, waits;

        if (suffix == NULL || strcmp(suffix, C300X_OVERLAY_SUFFIX) != 0) {
            continue;
        }
        (*kept)++;
        if (!c300x_overlay_store_path(entry->d_name, path, sizeof(path))
            || !c300x_overlay_image_load(path, &image, 0)) {
            fprintf(stderr, "overlay: %s is damaged and stays off\n", entry->d_name);
            ok = 0;
            continue;
        }
        there = c300x_overlay_mount_covered(image.target);
        waits = !there && c300x_overlay_trial_waits(image.target);
        if (!there && apply && !waits) {
            /* Only now built from the originals: reading them costs time. */
            c300x_overlay_image_free(&image);
            if (!c300x_overlay_image_load(path, &image, 1)) {
                fprintf(stderr, "overlay: %s is damaged and stays off\n", entry->d_name);
                ok = 0;
                continue;
            }
            if (!c300x_overlay_mount_matches(&image) || !c300x_overlay_image_built(&image)) {
                fprintf(stderr, "overlay: %s stays off, the station has another original or the agent another page\n",
                    image.target);
            } else if (!(there = c300x_overlay_mount_cover(&image))) {
                (void)c300x_overlay_mount_uncover(image.target);
                fprintf(stderr, "overlay: %s could not be laid over\n", image.target);
            }
        }
        *active += there;
        ok = ok && (there || waits);
        c300x_overlay_image_free(&image);
    }
    closedir(directory);
    return ok;
}

void c300x_overlay_count(int *kept, int *active)
{
    (void)each_image(0, kept, active);
}

static int read_attempts(const char *path)
{
    FILE *file = fopen(path, "re");
    int attempts = 0;

    if (file == NULL) {
        return 0;
    }
    if (fscanf(file, "%d", &attempts) != 1 || attempts < 0) {
        attempts = 0;
    }
    fclose(file);
    return attempts;
}

/* The boot count decides whether the patches stay off: a power loss leaves
 * the old count or the new one, never an empty file. */
static int write_text(const char *path, int value)
{
    char text[16];
    int len = snprintf(text, sizeof(text), "%d\n", value);

    return len > 0 && (size_t)len < sizeof(text)
        && c300x_write_atomic(path, text, (size_t)len, C300X_ATOMIC_KEEP_MODE, C300X_ATOMIC_SYNC_DIR);
}

int c300x_overlay_boot(void)
{
    char attempts_path[C300X_OVERLAY_PATH], held_path[C300X_OVERLAY_PATH], booted[C300X_OVERLAY_PATH];
    int lock, kept, active, attempts, ok, adopted = 1;

    if (snprintf(booted, sizeof(booted), "%s/booted", c300x_overlay_run_dir()) >= (int)sizeof(booted)
        || !c300x_overlay_store_path("boot-attempts", attempts_path, sizeof(attempts_path))
        || !c300x_overlay_store_path("held", held_path, sizeof(held_path)) || (lock = c300x_overlay_lock()) < 0) {
        return 0;
    }
    if (!c300x_overlay_station_running()) {
        adopted = c300x_overlay_adopt();
    }
    c300x_overlay_trial_boot();
    (void)each_image(0, &kept, &active);
    if (kept == 0 || c300x_overlay_held()) {
        close(lock);
        return kept == 0 && adopted;
    }
    /* The agent started again, not the station. */
    if (access(booted, F_OK) == 0) {
        ok = each_image(1, &kept, &active);
        close(lock);
        return ok && adopted;
    }
    (void)write_text(booted, 1);
    attempts = read_attempts(attempts_path);
    if (attempts >= C300X_OVERLAY_BOOT_LIMIT) {
        fprintf(stderr, "overlay: %d starts never got ready, the patches stay off\n", attempts);
        (void)write_text(held_path, attempts);
        (void)unlink(attempts_path);
        close(lock);
        return 0;
    }
    /* Not counted, not guarded: then the patches stay off as well. */
    ok = write_text(attempts_path, attempts + 1) && each_image(1, &kept, &active);
    close(lock);
    return ok && adopted;
}

void c300x_overlay_confirm(void)
{
    char path[C300X_OVERLAY_PATH];

    if (c300x_overlay_store_path("boot-attempts", path, sizeof(path))) {
        (void)unlink(path);
    }
}

int c300x_overlay_release(void)
{
    char path[C300X_OVERLAY_PATH];

    c300x_overlay_confirm();
    if (!c300x_overlay_store_path("held", path, sizeof(path))) {
        return 0;
    }
    if (unlink(path) != 0) {
        return errno == ENOENT;
    }
    return c300x_device_file_sync_parents(path);
}

static int put_file(const char *target, const char *source, char *error, size_t error_len)
{
    unsigned char *data;
    size_t len;
    int ok;

    if (!c300x_overlay_read(source, &data, &len)) {
        set_error(error, error_len, "overlay_read_failed");
        return 0;
    }
    ok = c300x_overlay_put(target, data, len, error, error_len);
    free(data);
    return ok;
}

/* A file of a kept patch, also before the boot that lays it over. */
static int print_kept(const char *target, const char *name)
{
    char path[C300X_OVERLAY_PATH];
    struct c300x_overlay_image image;

    if (!c300x_overlay_image_path(target, path, sizeof(path)) || !c300x_overlay_image_load(path, &image, 1)) {
        return 0;
    }
    for (size_t i = 0; i < image.count; i++) {
        if (strcmp(image.records[i].name, name) == 0) {
            (void)fwrite(image.records[i].data, 1, image.records[i].len, stdout);
        }
    }
    c300x_overlay_image_free(&image);
    return 1;
}

int c300x_overlay_cli(int argc, char **argv)
{
    char error[64] = "", path[C300X_OVERLAY_PATH];
    const char *action = argc > 0 ? argv[0] : "";
    int kept, active, ok;

    if (argc == 1 && strcmp(action, "boot") == 0) {
        /* The station's start waits for this step: it never hangs there. */
        (void)alarm(BOOT_SECONDS);
        return c300x_overlay_boot() ? 0 : 1;
    }
    if (argc == 1 && strcmp(action, "status") == 0) {
        c300x_overlay_count(&kept, &active);
        printf("{\"ok\":true,\"kept\":%d,\"active\":%d,\"held\":%s}\n", kept, active,
            c300x_overlay_held() ? "true" : "false");
        return 0;
    }
    if (argc == 2 && strcmp(action, "stock") == 0) {
        if (!c300x_overlay_stock_path(argv[1], path, sizeof(path))) {
            return 1;
        }
        puts(path);
        return 0;
    }
    if (argc >= 1 && strncmp(action, "trial", 5) == 0) {
        ok = c300x_overlay_trial_cli(argc, argv, error, sizeof(error));
    } else if (argc == 3 && strcmp(action, "read") == 0) {
        ok = print_kept(argv[1], argv[2]);
    } else if (argc == 3 && strcmp(action, "next-tree") == 0) {
        ok = put_tree(argv[1], argv[2], 1, error, sizeof(error));
    } else if (argc == 1 && strcmp(action, "release") == 0) {
        ok = c300x_overlay_release();
    } else if (argc == 2 && strcmp(action, "drop") == 0) {
        ok = c300x_overlay_drop(argv[1], error, sizeof(error));
    } else if (argc == 3 && strcmp(action, "put") == 0) {
        ok = put_file(argv[1], argv[2], error, sizeof(error));
    } else if (argc == 3 && strcmp(action, "put-tree") == 0) {
        ok = c300x_overlay_put_tree(argv[1], argv[2], error, sizeof(error));
    } else {
        fprintf(stderr, "fatal: invalid_arguments: --overlay boot|status|release|"
                        "drop PATH|put PATH SOURCE|put-tree DIR SOURCE|stock PATH|"
                        "read DIR NAME|next-tree DIR SOURCE|trial|trial-confirm|trial-withdraw|trial-forget DIR\n");
        return 2;
    }
    if (!ok) {
        fprintf(stderr, "overlay: %s\n", error);
    }
    return ok ? 0 : 1;
}
