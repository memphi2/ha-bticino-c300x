#include "file_atomic.h"
#include "display_qt5.h"
#include "display_qt5_pages.h"

#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "device_patch_io.h"
#include "sha256.h"

#define QT5_GUI_BINARY "/home/bticino/bin/gui/BtClass"
#define QT5_PREFIX "skins/default/"
#define QT5_ENTRY_LEN 22u
#define QT5_HEADER_LEN 20u
#define QT5_MAX_FILE_LEN (4u * 1024u * 1024u)
#define QT5_MAX_PACK_LEN (16u * 1024u * 1024u)
#define QT5_MAX_NODES 256
#define QT5_MAX_NAME_LEN 96
#define QT5_MAX_PATH_LEN 512

/* Where the resource tables of the display program lie, all in format
 * version 2. They are found by searching the program (image_search). */
struct qt5_layout {
    size_t tree;
    size_t names;
    size_t data;
};

/* qt5/qrc_overlay_blob.S; weak, so a build without it reports it missing. */
extern const unsigned char c300x_qrc_overlay_so[] __attribute__((weak));
extern const unsigned char c300x_qrc_overlay_so_end[] __attribute__((weak));

struct qt5_image {
    const unsigned char *bytes;
    size_t len;
    const struct qt5_layout *layout;
};

#define QT5_MAX_SCAN_FILES 4096

struct qt5_node {
    char name[QT5_MAX_NAME_LEN + 1];
    uint32_t hash;
    int parent;
    int dir;
    const char *rel;
    uint32_t index;
    uint32_t child_count;
    uint32_t first_child;
    uint32_t name_offset;
    uint32_t data_offset;
    unsigned char *data;
    size_t data_len;
};

static uint32_t be16(const unsigned char *p)
{
    return ((uint32_t)p[0] << 8) | p[1];
}

static uint32_t be32(const unsigned char *p)
{
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3];
}

static void put16(unsigned char *p, uint32_t value)
{
    p[0] = (unsigned char)(value >> 8);
    p[1] = (unsigned char)value;
}

static void put32(unsigned char *p, uint32_t value)
{
    p[0] = (unsigned char)(value >> 24);
    p[1] = (unsigned char)(value >> 16);
    p[2] = (unsigned char)(value >> 8);
    p[3] = (unsigned char)value;
}

static int print_result(int ok, const char *error, unsigned count)
{
    if (ok) {
        printf("{\"ok\":true,\"files\":%u}\n", count);
        return 0;
    }
    printf("{\"ok\":false,\"error\":\"%s\"}\n", error);
    return 1;
}

/* Plain names only: the paths come from the patch script and end up in the
 * resource tree and on disk. */
static int valid_rel(const char *rel)
{
    size_t segment = 0;

    if (rel[0] == '\0' || strlen(rel) > QT5_MAX_PATH_LEN - sizeof(QT5_PREFIX)) {
        return 0;
    }
    for (const char *p = rel;; p++) {
        if (*p == '/' || *p == '\0') {
            if (segment == 0 || segment > QT5_MAX_NAME_LEN
                || (segment == 1 && p[-1] == '.')
                || (segment == 2 && p[-1] == '.' && p[-2] == '.')) {
                return 0;
            }
            if (*p == '\0') {
                return 1;
            }
            segment = 0;
            continue;
        }
        if (!((*p >= 'a' && *p <= 'z') || (*p >= 'A' && *p <= 'Z') || (*p >= '0' && *p <= '9')
              || *p == '.' || *p == '_' || *p == '-')) {
            return 0;
        }
        segment++;
    }
}

static int image_entry(const struct qt5_image *image, uint32_t index, const unsigned char **entry)
{
    size_t offset;

    if (index >= image->len / QT5_ENTRY_LEN || image->layout->tree > image->len) {
        return 0;
    }
    offset = image->layout->tree + (size_t)index * QT5_ENTRY_LEN;
    if (offset < image->layout->tree || offset > image->len || image->len - offset < QT5_ENTRY_LEN) {
        return 0;
    }
    *entry = image->bytes + offset;
    return 1;
}

static int image_name_is(const struct qt5_image *image, uint32_t name_offset, const char *name, size_t len)
{
    size_t offset;
    uint32_t count;

    if (image->layout->names > image->len || name_offset > image->len - image->layout->names) {
        return 0;
    }
    offset = image->layout->names + name_offset;
    if (image->len - offset < 6) {
        return 0;
    }
    count = be16(image->bytes + offset);
    if (count != len || (image->len - offset - 6) / 2 < count) {
        return 0;
    }
    for (size_t i = 0; i < len; i++) {
        if (image->bytes[offset + 6 + 2 * i] != 0
            || image->bytes[offset + 7 + 2 * i] != (unsigned char)name[i]) {
            return 0;
        }
    }
    return 1;
}

static int image_find(const struct qt5_image *image, const char *path, const unsigned char **found)
{
    const unsigned char *current;
    const char *segment = path;

    if (!image_entry(image, 0, &current)) {
        return 0;
    }
    while (*segment != '\0') {
        const char *end = strchr(segment, '/');
        size_t len = end != NULL ? (size_t)(end - segment) : strlen(segment);
        uint32_t count;
        uint32_t first;
        const unsigned char *match = NULL;

        if (!(be16(current + 4) & 2u)) {
            return 0;
        }
        count = be32(current + 6);
        first = be32(current + 10);
        for (uint32_t i = 0; i < count && i < 4096u; i++) {
            const unsigned char *child;
            if (first + i < first || !image_entry(image, first + i, &child)) {
                return 0;
            }
            if (image_name_is(image, be32(child), segment, len)) {
                match = child;
                break;
            }
        }
        if (match == NULL) {
            return 0;
        }
        current = match;
        segment += len + (end != NULL ? 1 : 0);
    }
    if (be16(current + 4) & 2u) {
        return 0;
    }
    *found = current;
    return 1;
}

typedef int (*qt5_uncompress_fn)(unsigned char *, unsigned long *, const unsigned char *, unsigned long);

/* The device has zlib, the agent does not link it: loaded for this only. */
static int inflate_resource(const unsigned char *source, size_t source_len, unsigned char *out, size_t out_len)
{
    void *library = dlopen("libz.so.1", RTLD_NOW | RTLD_LOCAL);
    void *symbol;
    qt5_uncompress_fn uncompress_data;
    unsigned long written = (unsigned long)out_len;
    int ok;

    if (library == NULL) {
        return 0;
    }
    symbol = dlsym(library, "uncompress");
    if (symbol == NULL || sizeof(symbol) != sizeof(uncompress_data)) {
        dlclose(library);
        return 0;
    }
    memcpy(&uncompress_data, &symbol, sizeof(uncompress_data));
    ok = uncompress_data(out, &written, source, (unsigned long)source_len) == 0 && written == out_len;
    dlclose(library);
    return ok;
}

static uint32_t qt_hash(const char *name);

/* The offsets of every file below the root, sorted; 0 when the tree is broken. */
static size_t image_file_offsets(const struct qt5_image *image, uint32_t *offsets, size_t max)
{
    size_t stack_max = max * 2;
    uint32_t *stack = malloc(stack_max * sizeof(*stack));
    size_t depth = 0;
    size_t count = 0;
    size_t visited = 0;

    if (stack == NULL) {
        return 0;
    }
    stack[depth++] = 0;
    while (depth > 0) {
        const unsigned char *entry;
        uint32_t index = stack[--depth];

        if (++visited > stack_max || !image_entry(image, index, &entry)) {
            free(stack);
            return 0;
        }
        if (be16(entry + 4) & 2u) {
            uint32_t children = be32(entry + 6);
            uint32_t first = be32(entry + 10);
            if (children > max || first + children < first) {
                free(stack);
                return 0;
            }
            for (uint32_t i = 0; i < children; i++) {
                if (depth >= stack_max) {
                    free(stack);
                    return 0;
                }
                stack[depth++] = first + i;
            }
        } else {
            uint32_t offset = be32(entry + 10);
            size_t slot = count;
            if (count >= max) {
                free(stack);
                return 0;
            }
            while (slot > 0 && offsets[slot - 1] > offset) {
                offsets[slot] = offsets[slot - 1];
                slot--;
            }
            offsets[slot] = offset;
            count++;
        }
    }
    free(stack);
    return count;
}

/* rcc writes the files of a resource one after the other, each as its length
 * and its bytes, from offset 0: the one place where that chain fits is the
 * start of the data. */
static int image_find_data(struct qt5_image *image, struct qt5_layout *layout)
{
    uint32_t *offsets = malloc(QT5_MAX_SCAN_FILES * sizeof(*offsets));
    size_t count;
    size_t found = 0;
    size_t data = 0;

    if (offsets == NULL) {
        return 0;
    }
    count = image_file_offsets(image, offsets, QT5_MAX_SCAN_FILES);
    if (count < 2 || offsets[0] != 0) {
        free(offsets);
        return 0;
    }
    for (size_t base = 0; base + 4 <= image->len && found < 2; base++) {
        size_t i;
        for (i = 0; i + 1 < count; i++) {
            size_t at = base + offsets[i];
            if (at > image->len - 4 || offsets[i + 1] - offsets[i] < 4
                || be32(image->bytes + at) != offsets[i + 1] - offsets[i] - 4) {
                break;
            }
        }
        if (i + 1 == count && base + offsets[count - 1] <= image->len - 4
            && be32(image->bytes + base + offsets[count - 1]) <= image->len - 4 - base - offsets[count - 1]) {
            data = base;
            found++;
        }
    }
    free(offsets);
    if (found != 1) {
        return 0;
    }
    layout->data = data;
    return 1;
}

static const char *const main_page[] = {"MainApp.qml"};

/* The resource with the display files
 * starts its names with "skins", so its tree has a root and a first entry
 * that both name offset 0 and are folders. Taken only when exactly one
 * tree in the program fits and holds every file asked for. */
static int image_search(struct qt5_image *image, struct qt5_layout *layout, char **rels, int count)
{
    unsigned char skins[16];
    int matches = 0;
    struct qt5_layout candidate = {0, 0, 0};
    const char *name = "skins";

    put16(skins, 5);
    put32(skins + 2, qt_hash(name));
    for (int i = 0; i < 5; i++) {
        skins[6 + 2 * i] = 0;
        skins[7 + 2 * i] = (unsigned char)name[i];
    }
    for (size_t names = 0; names + sizeof(skins) <= image->len; names++) {
        if (memcmp(image->bytes + names, skins, sizeof(skins)) != 0) {
            continue;
        }
        for (size_t tree = 0; tree + 2 * QT5_ENTRY_LEN <= image->len; tree++) {
            const unsigned char *p = image->bytes + tree;
            struct qt5_image trial;
            int all = 1;

            if (be32(p) != 0 || be16(p + 4) != 2u || be32(p + 10) != 1u
                || be32(p + 22) != 0 || be16(p + 26) != 2u) {
                continue;
            }
            candidate.tree = tree;
            candidate.names = names;
            trial = *image;
            trial.layout = &candidate;
            for (int i = 0; i < count && all; i++) {
                char path[QT5_MAX_PATH_LEN];
                const unsigned char *entry;
                if (!valid_rel(rels[i])) {
                    all = 0;
                    break;
                }
                snprintf(path, sizeof(path), "%s%s", QT5_PREFIX, rels[i]);
                all = image_find(&trial, path, &entry);
            }
            if (all && image_find_data(&trial, &candidate)) {
                *layout = candidate;
                if (++matches > 1) {
                    return 0;
                }
            }
        }
    }
    return matches == 1;
}

static const char *image_read(const struct qt5_image *image, const unsigned char *entry,
    unsigned char **out, size_t *out_len)
{
    uint32_t flags = be16(entry + 4);
    uint32_t data_offset = be32(entry + 10);
    size_t offset;
    uint32_t size;
    const unsigned char *blob;

    if (image->layout->data > image->len || data_offset > image->len - image->layout->data) {
        return "display_resource_damaged";
    }
    offset = image->layout->data + data_offset;
    if (image->len - offset < 4) {
        return "display_resource_damaged";
    }
    size = be32(image->bytes + offset);
    if (size > image->len - offset - 4 || size > QT5_MAX_FILE_LEN) {
        return "display_resource_damaged";
    }
    blob = image->bytes + offset + 4;
    if (flags & ~1u) {
        return "display_resource_compression_unsupported";
    }
    if (!(flags & 1u)) {
        *out = malloc(size + 1u);
        if (*out == NULL) {
            return "out_of_memory";
        }
        memcpy(*out, blob, size);
        *out_len = size;
        return NULL;
    }
    /* Compressed as qCompress does it: the plain length, then a zlib stream. */
    if (size < 4 || be32(blob) > QT5_MAX_FILE_LEN) {
        return "display_resource_damaged";
    }
    *out_len = be32(blob);
    *out = malloc(*out_len + 1u);
    if (*out == NULL) {
        return "out_of_memory";
    }
    if (!inflate_resource(blob + 4, size - 4u, *out, *out_len)) {
        free(*out);
        *out = NULL;
        return "display_resource_inflate_failed";
    }
    return NULL;
}

static int write_whole_file(const char *path, const unsigned char *data, size_t len)
{
    /* The bound of the temporary name this function had on its own stack. */
    if (strlen(path) + sizeof(".tmp") > QT5_MAX_PATH_LEN + 16 || !c300x_patch_ensure_parent_dir(path)) {
        return 0;
    }
    return c300x_write_atomic(path, data, len, 0644, 0);
}

const char *c300x_display_qt5_extract(const char *dir, char *const *rels, int count, unsigned *written)
{
    const char *binary = getenv("C300X_QT5_GUI_BINARY");
    unsigned char *bytes = NULL;
    size_t len = 0;
    struct qt5_image image = {0};
    const char *error = NULL;
    struct qt5_layout found = {0, 0, 0};

    *written = 0;
    if (binary == NULL || binary[0] == '\0') {
        binary = QT5_GUI_BINARY;
    }
    if (!c300x_patch_read_file(binary, &bytes, &len)) {
        return "display_program_unreadable";
    }
    image.bytes = bytes;
    image.len = len;
    for (int i = 0; i < count; i++) {
        if (!valid_rel(rels[i])) {
            free(bytes);
            return "invalid_arguments";
        }
    }
    /* The display's main page is in every build; it finds the tables when
     * a requested file is missing, so that file can be named. */
    if (!image_search(&image, &found, (char **)rels, count)
        && !image_search(&image, &found, (char **)main_page, 1)) {
        free(bytes);
        return "display_program_unknown";
    }
    image.layout = &found;
    for (int i = 0; i < count && error == NULL; i++) {
        char path[QT5_MAX_PATH_LEN];
        char target[QT5_MAX_PATH_LEN * 2];
        const unsigned char *entry;
        unsigned char *data = NULL;
        size_t data_len = 0;

        if (!valid_rel(rels[i])) {
            error = "invalid_arguments";
            break;
        }
        snprintf(path, sizeof(path), "%s%s", QT5_PREFIX, rels[i]);
        if (!image_find(&image, path, &entry)) {
            error = "display_resource_missing";
            break;
        }
        error = image_read(&image, entry, &data, &data_len);
        if (error != NULL) {
            break;
        }
        if (snprintf(target, sizeof(target), "%s/%s", dir, rels[i]) >= (int)sizeof(target)
            || !write_whole_file(target, data, data_len)) {
            error = "write_failed";
        } else {
            (*written)++;
        }
        free(data);
    }
    free(bytes);
    return error;
}

static int extract(int argc, char **argv)
{
    unsigned written = 0;
    const char *error;

    if (argc < 2) {
        return print_result(0, "invalid_arguments", 0);
    }
    error = c300x_display_qt5_extract(argv[0], argv + 1, argc - 1, &written);
    return print_result(error == NULL, error, written);
}

static uint32_t qt_hash(const char *name)
{
    uint32_t hash = 0;

    for (const unsigned char *p = (const unsigned char *)name; *p != '\0'; p++) {
        hash = (hash << 4) + *p;
        hash ^= (hash & 0xf0000000u) >> 23;
        hash &= 0x0fffffffu;
    }
    return hash;
}

static int pack_child(struct qt5_node *nodes, int *count, int parent, const char *name, size_t len, int dir)
{
    for (int i = 1; i < *count; i++) {
        if (nodes[i].parent == parent && strlen(nodes[i].name) == len && memcmp(nodes[i].name, name, len) == 0) {
            return nodes[i].dir && dir ? i : -1;
        }
    }
    if (*count >= QT5_MAX_NODES) {
        return -1;
    }
    memset(&nodes[*count], 0, sizeof(nodes[*count]));
    memcpy(nodes[*count].name, name, len);
    nodes[*count].name[len] = '\0';
    nodes[*count].hash = qt_hash(nodes[*count].name);
    nodes[*count].parent = parent;
    nodes[*count].dir = dir;
    return (*count)++;
}

static int pack_add(struct qt5_node *nodes, int *count, const char *path, const char *rel)
{
    int parent = 0;
    const char *segment = path;

    for (;;) {
        const char *end = strchr(segment, '/');
        size_t len = end != NULL ? (size_t)(end - segment) : strlen(segment);
        int node = pack_child(nodes, count, parent, segment, len, end != NULL);

        if (node < 0) {
            return 0;
        }
        if (end == NULL) {
            nodes[node].rel = rel;
            return 1;
        }
        parent = node;
        segment = end + 1;
    }
}

static int node_before(const struct qt5_node *a, const struct qt5_node *b)
{
    return a->hash != b->hash ? a->hash < b->hash : strcmp(a->name, b->name) < 0;
}

/* Qt finds a name by a binary search over the hashes of a folder's entries, so
 * the entries of each folder lie together, ordered by hash. */
static int pack_order(struct qt5_node *nodes, int count, int *order)
{
    int ordered = 1;

    order[0] = 0;
    nodes[0].index = 0;
    for (int at = 0; at < ordered; at++) {
        struct qt5_node *dir = &nodes[order[at]];
        int first = ordered;

        if (!dir->dir) {
            continue;
        }
        for (int i = 1; i < count; i++) {
            if (nodes[i].parent == order[at]) {
                int slot = ordered++;
                while (slot > first && node_before(&nodes[i], &nodes[order[slot - 1]])) {
                    order[slot] = order[slot - 1];
                    slot--;
                }
                order[slot] = i;
            }
        }
        dir->first_child = (uint32_t)first;
        dir->child_count = (uint32_t)(ordered - first);
        for (int slot = first; slot < ordered; slot++) {
            nodes[order[slot]].index = (uint32_t)slot;
        }
    }
    return ordered == count;
}

/* Opened without following a link; the old device glibc has no stat calls. */
static const char *pack_read(struct qt5_node *node, const char *root)
{
    char path[QT5_MAX_PATH_LEN * 2];
    unsigned char *data;
    size_t len = 0;
    int fd;

    if (snprintf(path, sizeof(path), "%s/%s", root, node->rel) >= (int)sizeof(path)) {
        return "display_file_missing";
    }
    fd = open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) {
        return "display_file_missing";
    }
    data = malloc(QT5_MAX_FILE_LEN + 1u);
    if (data == NULL) {
        close(fd);
        return "out_of_memory";
    }
    for (;;) {
        ssize_t got = read(fd, data + len, QT5_MAX_FILE_LEN + 1u - len);
        if (got < 0) {
            len = QT5_MAX_FILE_LEN + 1u;
            break;
        }
        if (got == 0 || (len += (size_t)got) > QT5_MAX_FILE_LEN) {
            break;
        }
    }
    close(fd);
    if (len > QT5_MAX_FILE_LEN) {
        free(data);
        return "display_file_unreadable";
    }
    node->data = data;
    node->data_len = len;
    return NULL;
}

static const char *pack_write(struct qt5_node *nodes, int count, const int *order, const char *out)
{
    size_t names_len = 0;
    size_t data_len = 0;
    size_t tree_len = (size_t)count * QT5_ENTRY_LEN;
    size_t total;
    unsigned char *file;
    unsigned char *p;
    const char *error = NULL;

    for (int slot = 1; slot < count; slot++) {
        struct qt5_node *node = &nodes[order[slot]];
        node->name_offset = (uint32_t)names_len;
        names_len += 6 + 2 * strlen(node->name);
        if (!node->dir) {
            node->data_offset = (uint32_t)data_len;
            data_len += 4 + node->data_len;
        }
    }
    total = QT5_HEADER_LEN + tree_len + names_len + data_len;
    if (total > QT5_MAX_PACK_LEN) {
        return "display_files_too_large";
    }
    file = calloc(1, total);
    if (file == NULL) {
        return "out_of_memory";
    }
    memcpy(file, "qres", 4);
    put32(file + 4, 2);
    put32(file + 8, QT5_HEADER_LEN);
    put32(file + 12, (uint32_t)(QT5_HEADER_LEN + tree_len + names_len));
    put32(file + 16, (uint32_t)(QT5_HEADER_LEN + tree_len));
    for (int slot = 0; slot < count; slot++) {
        struct qt5_node *node = &nodes[order[slot]];
        unsigned char *entry = file + QT5_HEADER_LEN + (size_t)slot * QT5_ENTRY_LEN;
        put32(entry, node->name_offset);
        if (node->dir) {
            put16(entry + 4, 2);
            put32(entry + 6, node->child_count);
            put32(entry + 10, node->first_child);
        } else {
            put16(entry + 4, 0);
            /* No country, the C locale: the file every locale gets. */
            put16(entry + 6, 0);
            put16(entry + 8, 1);
            put32(entry + 10, node->data_offset);
        }
        /* Zero timestamps make identical content comparable during repair.
         * The display wrapper disables the QML disk cache for this overlay. */
        if (slot > 0) {
            p = file + QT5_HEADER_LEN + tree_len + node->name_offset;
            put16(p, (uint32_t)strlen(node->name));
            put32(p + 2, node->hash);
            for (size_t i = 0; node->name[i] != '\0'; i++) {
                p[6 + 2 * i] = 0;
                p[7 + 2 * i] = (unsigned char)node->name[i];
            }
        }
        if (!node->dir) {
            p = file + QT5_HEADER_LEN + tree_len + names_len + node->data_offset;
            put32(p, (uint32_t)node->data_len);
            memcpy(p + 4, node->data, node->data_len);
        }
    }
    if (!write_whole_file(out, file, total)) {
        error = "write_failed";
    }
    free(file);
    return error;
}

/* The pages are kept in the form the patch reads; the display gets them back
 * in Qt 5 form. */
static void qt5_import_lines(unsigned char *data, size_t len)
{
    static const char old_line[] = "import QtQuick 1.1";
    const size_t line_len = sizeof(old_line) - 1;

    for (size_t at = 0; at < len;) {
        unsigned char *end = memchr(data + at, '\n', len - at);
        size_t this_len = end != NULL ? (size_t)(end - (data + at)) : len - at;

        if (this_len == line_len && memcmp(data + at, old_line, line_len) == 0) {
            memcpy(data + at + line_len - 3, "2.7", 3);
        }
        at += this_len + 1;
    }
}

/* The data of a node from the caller's rels[k], the same pointer it was added with. */
static const char *pack_take(struct qt5_node *node, char *const *rels, const unsigned char *const *data,
    const size_t *lens)
{
    int k = 0;

    while (rels[k] != node->rel) {
        k++;
    }
    if (lens[k] > QT5_MAX_FILE_LEN) {
        return "display_file_unreadable";
    }
    if ((node->data = malloc(lens[k] + 1u)) == NULL) {
        return "out_of_memory";
    }
    memcpy(node->data, data[k], lens[k]);
    node->data_len = lens[k];
    return NULL;
}

const char *c300x_display_qt5_pack(const char *root, const char *out, char *const *rels,
    const unsigned char *const *data, const size_t *lens, int count, unsigned *files)
{
    struct qt5_node *nodes;
    int order[QT5_MAX_NODES];
    int nodes_count = 1;
    const char *error = NULL;

    *files = 0;
    nodes = calloc(QT5_MAX_NODES, sizeof(*nodes));
    if (nodes == NULL) {
        return "out_of_memory";
    }
    nodes[0].dir = 1;
    nodes[0].parent = -1;
    for (int i = 0; i < count && error == NULL; i++) {
        char path[QT5_MAX_PATH_LEN];
        if (!valid_rel(rels[i])) {
            error = "invalid_arguments";
        } else {
            snprintf(path, sizeof(path), "%s%s", QT5_PREFIX, rels[i]);
            if (!pack_add(nodes, &nodes_count, path, rels[i])) {
                error = "invalid_arguments";
            }
        }
    }
    for (int i = 1; i < nodes_count && error == NULL; i++) {
        if (!nodes[i].dir) {
            error = data == NULL ? pack_read(&nodes[i], root) : pack_take(&nodes[i], rels, data, lens);
            if (error == NULL) {
                qt5_import_lines(nodes[i].data, nodes[i].data_len);
                (*files)++;
            }
        }
    }
    if (error == NULL && !pack_order(nodes, nodes_count, order)) {
        error = "invalid_arguments";
    }
    if (error == NULL) {
        error = pack_write(nodes, nodes_count, order, out);
    }
    for (int i = 0; i < nodes_count; i++) {
        free(nodes[i].data);
    }
    free(nodes);
    if (error != NULL) {
        *files = 0;
    }
    return error;
}

static int pack(int argc, char **argv)
{
    unsigned files = 0;
    const char *error;

    if (argc < 3) {
        return print_result(0, "invalid_arguments", 0);
    }
    error = c300x_display_qt5_pack(argv[0], argv[1], argv + 2, NULL, NULL, argc - 2, &files);
    return print_result(error == NULL, error, files);
}

/* Rewritten only when it differs: the running display keeps the old file. */
static int overlay(int argc, char **argv)
{
    unsigned char *current = NULL;
    size_t current_len = 0;
    size_t len;
    int same;

    if (argc != 1) {
        return print_result(0, "invalid_arguments", 0);
    }
    if (c300x_qrc_overlay_so == NULL || c300x_qrc_overlay_so_end == NULL
        || (uintptr_t)c300x_qrc_overlay_so_end <= (uintptr_t)c300x_qrc_overlay_so) {
        return print_result(0, "overlay_missing", 0);
    }
    len = (size_t)((uintptr_t)c300x_qrc_overlay_so_end - (uintptr_t)c300x_qrc_overlay_so);
    same = c300x_patch_read_file(argv[0], &current, &current_len)
        && current_len == len && memcmp(current, c300x_qrc_overlay_so, len) == 0;
    free(current);
    if (!same && !write_whole_file(argv[0], c300x_qrc_overlay_so, len)) {
        return print_result(0, "write_failed", 0);
    }
    return print_result(1, NULL, 1);
}

static int wrapper_check(int argc, char **argv)
{
    static const struct { const char *sha256; size_t size; } originals[] = {
        /* Original C300X 3.0.6 BtClass_qws, not a model-detection rule. */
        {"852a5b0f0755a738e4e25127cd10b903fbf9c2ebdb4109872d4e1d0aac13c59c", 952},
#ifdef C300X_DISPLAY_QT5_TEST_WRAPPER
        C300X_DISPLAY_QT5_TEST_WRAPPER,
#endif
    };
    char hash[65], link;
    if (argc != 1) return print_result(0, "invalid_arguments", 0);
    /* Use the shared ARM-compatible regular-file check before opening. */
    if (readlink(argv[0], &link, 1) < 0 && errno == EINVAL) {
        for (size_t i = 0; i < sizeof(originals) / sizeof(originals[0]); i++) {
            if (c300x_patch_file_size_matches(argv[0], originals[i].size)
                && c300x_sha256_file_hex(argv[0], hash, sizeof(hash))
                && strcmp(hash, originals[i].sha256) == 0) {
                return print_result(1, NULL, 1);
            }
        }
    }
    return print_result(0, "display_wrapper_unknown", 0);
}

int c300x_display_qt5_cli(int argc, char **argv)
{
    if (argc >= 1 && strcmp(argv[0], "wrapper-check") == 0) {
        return wrapper_check(argc - 1, argv + 1);
    }
    if (argc >= 1 && strcmp(argv[0], "overlay") == 0) {
        return overlay(argc - 1, argv + 1);
    }
    if (argc >= 1 && strcmp(argv[0], "extract") == 0) {
        return extract(argc - 1, argv + 1);
    }
    if (argc >= 1 && strcmp(argv[0], "pack") == 0) {
        return pack(argc - 1, argv + 1);
    }
    if (argc >= 1 && (strcmp(argv[0], "keep") == 0 || strcmp(argv[0], "kept") == 0
                      || strcmp(argv[0], "start") == 0)) {
        return c300x_display_qt5_pages_cli(argc, argv);
    }
    fprintf(stderr, "fatal: invalid_arguments: --display-qt5 needs extract DIR REL..., pack ROOT OUT REL..., "
                    "keep VENDOR TREE OUT REL..., kept VENDOR DIR, start, overlay PATH or wrapper-check PATH\n");
    return 2;
}
