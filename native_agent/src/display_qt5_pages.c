#include "display_qt5_pages.h"

#include "device_file.h"
#include "device_patch_io.h"
#include "display_qt5.h"
#include "file_atomic.h"
#include "file_io.h"
#include "overlay.h"
#include "overlay_image.h"
#include "overlay_mount.h"
#include "overlay_store.h"
#include "sha256.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define PAGES_NAME "display-qt5.pages"
/* The program whose files the pages replace. */
#define PAGES_TARGET "/home/bticino/bin/gui/BtClass"

static int print_result(const char *error, unsigned files)
{
    if (error == NULL) {
        printf("{\"ok\":true,\"files\":%u}\n", files);
        return 0;
    }
    printf("{\"ok\":false,\"error\":\"%s\"}\n", error);
    return 1;
}

static int join(char *out, size_t out_len, const char *folder, const char *name)
{
    int written = snprintf(out, out_len, "%s/%s", folder, name);
    return written > 0 && (size_t)written < out_len;
}

static int gone(const char *path)
{
    return unlink(path) == 0 || errno == ENOENT;
}

/* One record of TREE/rel; its original is VENDOR/rel, or none for a page of the agent. */
static const char *add_page(struct c300x_overlay_image *image, const char *vendor, const char *tree, const char *rel)
{
    struct c300x_overlay_record *record = c300x_overlay_image_add(image);
    char path[C300X_OVERLAY_PATH];
    unsigned char *content;
    size_t len;

    if (record == NULL) {
        return "out_of_memory";
    }
    if (strlen(rel) >= sizeof(record->name) || !join(path, sizeof(path), tree, rel)
        || !c300x_overlay_read(path, &content, &len)) {
        return "display_file_missing";
    }
    snprintf(record->name, sizeof(record->name), "%s", rel);
    record->owned = content;
    record->data = content;
    record->len = len;
    record->mode = 0644;
    if (!c300x_sha256_bytes_hex(content, len, record->sha, sizeof(record->sha))) {
        return "display_file_unreadable";
    }
    if (!join(path, sizeof(path), vendor, rel) || access(path, F_OK) != 0) {
        snprintf(record->stock, sizeof(record->stock), "-");
    } else if (!c300x_sha256_file_hex(path, record->stock, sizeof(record->stock))) {
        return "display_resource_unreadable";
    }
    return NULL;
}

/* The resource file from the records' content. */
static const char *pack_image(const struct c300x_overlay_image *image, const char *out, unsigned *files)
{
    char **rels = calloc(image->count + 1, sizeof(*rels));
    const unsigned char **data = calloc(image->count + 1, sizeof(*data));
    size_t *lens = calloc(image->count + 1, sizeof(*lens));
    const char *error = rels == NULL || data == NULL || lens == NULL ? "out_of_memory" : NULL;

    for (size_t i = 0; error == NULL && i < image->count; i++) {
        rels[i] = (char *)image->records[i].name;
        data[i] = image->records[i].data;
        lens[i] = image->records[i].len;
    }
    if (error == NULL) {
        error = c300x_display_qt5_pack(NULL, out, rels, data, lens, (int)image->count, files);
    }
    free(rels);
    free(data);
    free(lens);
    return error;
}

static const char *keep(const char *vendor, const char *tree, const char *out, char *const *rels, int count,
    unsigned *files)
{
    char path[C300X_OVERLAY_PATH];
    struct c300x_overlay_image image;
    const char *error = NULL;
    int lock;

    *files = 0;
    if (!c300x_overlay_store_path(PAGES_NAME, path, sizeof(path))) {
        return "write_failed";
    }
    if (count == 0) {
        return gone(out) && (access(path, F_OK) != 0 || (unlink(path) == 0 && c300x_device_file_sync_parents(path)))
            ? NULL : "write_failed";
    }
    c300x_overlay_image_init(&image, PAGES_TARGET, 1);
    image.originals = vendor;
    for (int i = 0; i < count && error == NULL; i++) {
        error = add_page(&image, vendor, tree, rels[i]);
    }
    if (error == NULL) {
        error = pack_image(&image, out, files);
    }
    if (error == NULL && (lock = c300x_overlay_lock()) >= 0) {
        if (!mkdir_parent(path, 0755) || !c300x_overlay_image_save(path, &image)
            || !c300x_device_file_sync_parents(path)) {
            error = "display_pages_not_kept";
        }
        close(lock);
    } else if (error == NULL) {
        error = "write_failed";
    }
    if (error != NULL) {
        *files = 0;
        (void)gone(out);
    }
    c300x_overlay_image_free(&image);
    return error;
}

/* The kept pages, built from the display program's files in VENDOR and the
 * agent's pages. 0: none kept. */
static const char *load_kept(const char *vendor, struct c300x_overlay_image *image, int *kept)
{
    char path[C300X_OVERLAY_PATH];

    *kept = 0;
    if (!c300x_overlay_store_path(PAGES_NAME, path, sizeof(path))) {
        return "display_pages_damaged";
    }
    if (access(path, F_OK) != 0) {
        return NULL;
    }
    if (!c300x_overlay_image_load_from(path, vendor, image, 1)) {
        return "display_pages_damaged";
    }
    if (!c300x_overlay_image_built(image)) {
        c300x_overlay_image_free(image);
        return "display_pages_other";
    }
    *kept = 1;
    return NULL;
}

static const char *kept_into(const char *vendor, const char *dir, unsigned *files)
{
    char path[C300X_OVERLAY_PATH];
    struct c300x_overlay_image image;
    const char *error;
    int kept;

    *files = 0;
    if ((error = load_kept(vendor, &image, &kept)) != NULL || !kept) {
        return error;
    }
    for (size_t i = 0; error == NULL && i < image.count; i++) {
        const struct c300x_overlay_record *record = &image.records[i];
        if (!join(path, sizeof(path), dir, record->name) || !c300x_patch_ensure_parent_dir(path)
            || !c300x_write_atomic(path, record->data, record->len, 0644, 0)) {
            error = "write_failed";
        } else {
            (*files)++;
        }
    }
    c300x_overlay_image_free(&image);
    return error;
}

int c300x_display_qt5_pages_cli(int argc, char **argv)
{
    unsigned files = 0;

    if (argc >= 4 && strcmp(argv[0], "keep") == 0) {
        return print_result(keep(argv[1], argv[2], argv[3], argv + 4, argc - 4, &files), files);
    }
    if (argc == 3 && strcmp(argv[0], "kept") == 0) {
        return print_result(kept_into(argv[1], argv[2], &files), files);
    }
    if (argc == 1 && strcmp(argv[0], "start") == 0) {
        return c300x_display_qt5_pages_start() ? 0 : 1;
    }
    return print_result("invalid_arguments", 0);
}

/* The names of the records that change a file of the display program. */
static const char *read_out(const char *vendor, const char *path)
{
    struct c300x_overlay_image image;
    char **rels;
    unsigned written = 0;
    int count = 0;
    const char *error = NULL;

    if (!c300x_overlay_image_load(path, &image, 0)) {
        return "display_pages_damaged";
    }
    if ((rels = calloc(image.count + 1, sizeof(*rels))) == NULL) {
        c300x_overlay_image_free(&image);
        return "out_of_memory";
    }
    for (size_t i = 0; i < image.count; i++) {
        if (strcmp(image.records[i].stock, "-") != 0) {
            rels[count++] = image.records[i].name;
        }
    }
    if (count > 0) {
        error = c300x_display_qt5_extract(vendor, rels, count, &written);
    }
    free(rels);
    c300x_overlay_image_free(&image);
    return error;
}

int c300x_display_qt5_pages_start(void)
{
    char path[C300X_OVERLAY_PATH], vendor[C300X_OVERLAY_PATH], out[C300X_OVERLAY_PATH];
    struct c300x_overlay_image image;
    const char *error;
    unsigned files = 0;
    int kept = 0;

    if (!c300x_overlay_store_path(PAGES_NAME, path, sizeof(path)) || access(path, F_OK) != 0
        || c300x_overlay_held()) {
        return 1;
    }
    if (snprintf(vendor, sizeof(vendor), "%s/display-qt5/vendor", c300x_overlay_run_dir()) >= (int)sizeof(vendor)
        || snprintf(out, sizeof(out), "%s/display-qt5/pages.rcc", c300x_overlay_run_dir()) >= (int)sizeof(out)) {
        return 0;
    }
    if (access(out, F_OK) == 0) {
        return 1;
    }
    error = read_out(vendor, path);
    if (error == NULL && (error = load_kept(vendor, &image, &kept)) == NULL && kept) {
        error = pack_image(&image, out, &files);
        c300x_overlay_image_free(&image);
    }
    if (error != NULL) {
        fprintf(stderr, "overlay: the display pages stay off: %s\n", error);
        return 0;
    }
    return 1;
}
