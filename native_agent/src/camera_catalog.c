#define _LARGEFILE64_SOURCE 1
#include "camera_catalog.h"

#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#ifdef __arm__
#include <sys/syscall.h>
#endif
#include <unistd.h>

#include "device_detect.h"
#include "firmware_version.h"

#ifndef C300X_CAMERA_ARCHIVE_PATH
#define C300X_CAMERA_ARCHIVE_PATH C300X_ARCHIVE_XML_PATH
#endif
#define XML_LIMIT (128 * 1024)

struct reader {
    struct c300x_camera_catalog *catalog;
    int depth, archive;
    const char *type;
    char dev[8], where[C300X_UNIT_WHERE_LEN], name[C300X_UNIT_NAME_LEN];
};

static const char *attr(const char **atts, const char *key, const char *fallback)
{
    for (; *atts; atts += 2) if (strcmp(atts[0], key) == 0) return atts[1];
    return fallback;
}

static void field(char *out, size_t len, const char *s)
{
    snprintf(out, len, "%s", strlen(s) < len ? s : "");
}

static void start(void *ctx, const char *tag, const char **atts)
{
    struct reader *r = ctx;
    r->depth++;
    if (r->depth == 1) r->archive = strcmp(tag, "archive") == 0;
    if (!r->archive) return;
    if (r->depth == 2 && strcmp(tag, "obj") == 0) {
        const char *cid = attr(atts, "cid", "");
        if (strcmp(attr(atts, "id", cid), cid)) cid = "";
        r->type = strcmp(cid, "10061") == 0 ? "tvcc" : strcmp(cid, "10051") == 0 ? "vde_camera" : NULL;
        field(r->dev, sizeof(r->dev), attr(atts, "dev", ""));
        field(r->where, sizeof(r->where), attr(atts, "where", ""));
        field(r->name, sizeof(r->name), attr(atts, "descr", ""));
        return;
    }
    if (!r->type || r->depth != 3 || strcmp(tag, "ist") != 0 || attr(atts, "cid", NULL)) return;
    const char *dev = attr(atts, "dev", r->dev), *where = attr(atts, "where", r->where);
    const char *name = attr(atts, "descr", r->name);
    struct c300x_camera_item item = {.type = r->type};
    /* dev 6 is a different (IP) camera. Never infer a missing bus address. */
    if (strcmp(dev, "2") != 0 || !c300x_unit_where_valid(where) || !*name || strlen(name) >= sizeof(item.name)
        || (r->dev[0] && strcmp(r->dev, dev))
        || snprintf(item.where, sizeof(item.where), "%s%s", dev, where) >= (int)sizeof(item.where)) return;
    snprintf(item.id, sizeof(item.id), "%s_%s", item.type, item.where);
    for (char *p = item.id; *p; p++) if (*p == '#') *p = '_';
    for (unsigned i = 0; i < r->catalog->count; i++) {
        if (strcmp(item.id, r->catalog->items[i].id) == 0) return;
    }
    field(item.name, sizeof(item.name), name);
    if (r->catalog->count < C300X_ARCHIVE_MAX_ENTRIES) r->catalog->items[r->catalog->count++] = item;
}

static void end(void *ctx, const char *tag)
{
    struct reader *r = ctx;
    (void)tag;
    if (r->depth-- == 2) r->type = NULL;
}

static int symbol(void *handle, const char *name, void *dest, size_t len)
{
    void *address = dlsym(handle, name);
    if (!address || len != sizeof(address)) return 0;
    memcpy(dest, &address, len);
    return 1;
}

/* All four stock images ship the narrow-character Expat ABI. Load only on
 * discovery, keep the agent usable if the parser or its input is missing. */
static int parse(struct c300x_camera_catalog *catalog, const char *xml, int len)
{
    void *lib = dlopen("libexpat.so.1", RTLD_NOW | RTLD_LOCAL);
    if (!lib) return 0;
    void *(*create)(const char *);
    void (*destroy)(void *);
    void (*data)(void *, void *);
    void (*handlers)(void *, void (*)(void *, const char *, const char **),
                     void (*)(void *, const char *));
    int (*run)(void *, const char *, int, int);
#define LOAD(name, dest) symbol(lib, "XML_" name, &dest, sizeof(dest))
    void *p = LOAD("ParserCreate", create) && LOAD("ParserFree", destroy) && LOAD("SetUserData", data)
        && LOAD("SetElementHandler", handlers) && LOAD("Parse", run) ? create("UTF-8") : NULL;
#undef LOAD
    struct reader reader = {.catalog = catalog};
    int ok = 0;
    if (p) {
        data(p, &reader);
        handlers(p, start, end);
        ok = run(p, xml, len, 1) == 1 && reader.archive;
        destroy(p);
    }
    dlclose(lib);
    return ok;
}

static int archive_file(int fd, struct c300x_camera_archive_file *file)
{
#ifdef __arm__
    struct stat64 st;
    if (syscall(SYS_fstat64, fd, &st) != 0) return 0;
#else
    struct stat st;
    if (fstat(fd, &st) != 0) return 0;
#endif
    if (!S_ISREG(st.st_mode) || st.st_size <= 0 || st.st_size > XML_LIMIT) return 0;
    *file = (struct c300x_camera_archive_file){st.st_dev, st.st_ino, (size_t)st.st_size, st.st_mtim, st.st_ctim};
    return 1;
}

static int unchanged(const struct c300x_camera_archive_file *a, const struct c300x_camera_archive_file *b)
{
    return a->device == b->device && a->inode == b->inode && a->size == b->size
        && a->modified.tv_sec == b->modified.tv_sec && a->modified.tv_nsec == b->modified.tv_nsec
        && a->changed.tv_sec == b->changed.tv_sec && a->changed.tv_nsec == b->changed.tv_nsec;
}

static int read_catalog(int fd, const struct c300x_camera_archive_file *file, struct c300x_camera_catalog *catalog)
{
    struct c300x_camera_catalog next = {.archive = *file};
    struct c300x_camera_archive_file after;
    char *xml = malloc(file->size + 1);
    size_t used = 0;
    int ok = 0;
    if (!xml) return 0;
    while (used < file->size) {
        ssize_t n = read(fd, xml + used, file->size - used);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) break;
        used += (size_t)n;
    }
    xml[used] = 0;
    if (used == file->size && archive_file(fd, &after) && unchanged(file, &after)
        && !memchr(xml, 0, used) && !strstr(xml, "<!DOCTYPE") && parse(&next, xml, (int)used)) {
        *catalog = next;
        ok = 1;
    }
    free(xml);
    return ok;
}

int c300x_camera_catalog_refresh(struct c300x_camera_catalog *catalog, int force)
{
    int fd = open(C300X_CAMERA_ARCHIVE_PATH, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) return 0;
    struct c300x_camera_archive_file file;
    int ok = archive_file(fd, &file)
        && ((!force && unchanged(&catalog->archive, &file)) || read_catalog(fd, &file, catalog));
    close(fd);
    return ok;
}

int c300x_camera_firmware_supported(void)
{
    struct c300x_device_profile profile = c300x_device_profile();
    char version[C300X_MAX_VERSION_LEN];
    if (profile.model_check != C300X_MODEL_CHECK_OK) return 0;
    resolve_device_firmware(NULL, version, sizeof(version));
    if (profile.model == C300X_DEVICE_MODEL_C100X) return strcmp(version, "1.5.8") == 0;
    return strcmp(version, "1.7.19") == 0 || strcmp(version, "2.0.2") == 0 || strcmp(version, "3.0.6") == 0;
}
