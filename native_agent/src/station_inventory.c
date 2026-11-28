#define _LARGEFILE64_SOURCE 1
#include "station_inventory.h"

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

#include "archive_xml.h"
#include "http_util.h"
#include "json_util.h"
#include "station_archive.h"
#include "station_inventory_schema.h"
#include "string_util.h"

#ifndef C300X_INVENTORY_ARCHIVE
#define C300X_INVENTORY_ARCHIVE C300X_ARCHIVE_XML_PATH
#endif
#define XML_LIMIT (128 * 1024)
#define ROW_LIMIT 128

struct row {
    const char *type;
    unsigned class_id;
    int variant_id;
    char name[C300X_UNIT_NAME_LEN], address[C300X_UNIT_WHERE_LEN];
};

struct object {
    const struct inventory_class *kind;
    char dev[8], where[C300X_UNIT_WHERE_LEN], description[C300X_UNIT_NAME_LEN], cid[12];
};

struct inventory {
    struct row rows[ROW_LIMIT];
    size_t count;
    int depth, archive, truncated, partial;
    struct object objects[2];
};

static const char *attribute(const char **atts, const char *key, const char *fallback)
{
    for (; *atts; atts += 2) if (!strcmp(*atts, key)) return atts[1];
    return fallback;
}

static void copy_field(char *out, size_t len, const char *value)
{
    size_t n = strlen(value);
    if (n < len) memcpy(out, value, n + 1);
    else out[0] = 0;
}

/* Publish display labels only. Never use identifiers, URLs, or connection
 * attributes as a fallback, including when one was pasted into descr. */
static void display_name(char *out, size_t len, const char *value)
{
    if (strlen(value) >= len) return;
    for (const unsigned char *p = (const unsigned char *)value; *p; p++) {
        if ((*p < 128 && !((*p >= 'A' && *p <= 'Z') || (*p >= 'a' && *p <= 'z') ||
                (*p >= '0' && *p <= '9') || strchr(" -_'()&,", *p) || (*p == '.' && p[1] == ' '))) ||
            (*p == 0xc2 && p[1] >= 0x80 && p[1] <= 0x9f) ||
            (*p == 0xe2 && (p[1] == 0x80 || p[1] == 0x81) && (p[2] & 0xc0) == 0x80)) return;
    }
    copy_field(out, len, value);
}

static void instance(struct inventory *s, const struct object *o, const char **atts)
{
    unsigned id = o->kind->id;
    const char *kind = o->kind->type, *cid = attribute(atts, "cid", NULL);
    const char *dev = attribute(atts, "dev", o->dev), *where = attribute(atts, "where", o->where);
    enum inventory_address mode = o->kind->address;
    int variant = c300x_inventory_variant(id, cid ? cid : o->cid);
    if (variant < 0) s->partial = 1;
    if (id == 10050 && cid) {
        if (strcmp(cid, "10060")) { s->partial = 1; return; }
        if (!strcmp(attribute(atts, "dev", ""), "5")) { kind = "connected_lock"; mode = NO_ADDRESS; }
        else kind = "lock";
    } else if (id == 10052 && ((!*dev && !strcmp(where, "4")) || (!strcmp(dev, "4") && !*where))) {
        kind = "general_intercom"; mode = NO_ADDRESS;
    } else if ((id == 10051 || id == 10053 || id == 10054 || id == 10061) && !strcmp(dev, "6")) {
        kind = "ip_camera"; mode = NO_ADDRESS;
    }
    if (s->count == ROW_LIMIT) {
        s->truncated = 1;
        return;
    }
    struct row *r = &s->rows[s->count++];
    r->type = kind;
    r->class_id = id;
    r->variant_id = variant;
    display_name(r->name, sizeof(r->name), attribute(atts, "descr", o->description));
    if (!c300x_unit_where_valid(where)) return;
    if (mode == RAW_WHERE) copy_field(r->address, sizeof(r->address), where);
    if (mode == PLACE_WHERE && strlen(dev) == 1 && *dev >= '0' && *dev <= '9' && strlen(where) + 1 < sizeof(r->address)) {
        r->address[0] = *dev;
        copy_field(r->address + 1, sizeof(r->address) - 1, where);
    }
}

static void start(void *ctx, const char *tag, const char **atts)
{
    struct inventory *s = ctx;
    if (++s->depth == 1) s->archive = !strcmp(tag, "archive");
    if (!s->archive) return;
    if (!strcmp(tag, "obj")) {
        unsigned parent = 0;
        if (s->depth == 3 && s->objects[0].kind) parent = s->objects[0].kind->id;
        if (s->depth != 2 && !parent) { s->partial = 1; return; }
        struct object *o = &s->objects[s->depth - 2];
        o->kind = c300x_inventory_class(attribute(atts, "id", ""), parent);
        if (!o->kind) { s->partial = 1; return; }
        copy_field(o->dev, sizeof(o->dev), attribute(atts, "dev", ""));
        copy_field(o->where, sizeof(o->where), attribute(atts, "where", ""));
        copy_field(o->description, sizeof(o->description), attribute(atts, "descr", ""));
        const char *cid = attribute(atts, "cid", "");
        if (strlen(cid) >= sizeof(o->cid)) s->partial = 1;
        copy_field(o->cid, sizeof(o->cid), cid);
    } else if (!strcmp(tag, "ist")) {
        if (s->depth >= 3 && s->depth <= 4 && s->objects[s->depth - 3].kind) {
            instance(s, &s->objects[s->depth - 3], atts);
        } else s->partial = 1;
    } else if (s->depth == 2) {
        s->partial = 1;
    }
}

static void end(void *ctx, const char *tag)
{
    struct inventory *s = ctx;
    (void)tag;
    if (s->depth == 2 || s->depth == 3) s->objects[s->depth - 2].kind = NULL;
    s->depth--;
}

#ifdef __arm__
typedef struct stat64 file_stat;
static int fd_stat(int fd, file_stat *st) { return (int)syscall(SYS_fstat64, fd, st); }
#else
typedef struct stat file_stat;
static int fd_stat(int fd, file_stat *st) { return fstat(fd, st); }
#endif

static const char *read_archive(int fd, struct inventory *s)
{
    file_stat st, after;
    if (fd_stat(fd, &st) || !S_ISREG(st.st_mode) || st.st_size < 0) return "unreadable";
    if (st.st_size > XML_LIMIT) return "too_large";
    size_t size = (size_t)st.st_size, used = 0;
    char *xml = malloc(size + 1);
    if (!xml) return "unreadable";
    while (used < size) {
        ssize_t n = read(fd, xml + used, size - used);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) break;
        used += (size_t)n;
    }
    xml[used] = 0;
    const char *state = "unreadable";
    if (used == size && !fd_stat(fd, &after) && st.st_size == after.st_size &&
            st.st_ctim.tv_sec == after.st_ctim.tv_sec && st.st_ctim.tv_nsec == after.st_ctim.tv_nsec) {
        if (strspn(xml, " \t\r\n") == size) {
            state = "empty";
        } else {
            int ok = c300x_archive_xml(xml, (int)size, s, start, end);
            state = ok < 0 ? "unreadable" : ok && s->archive ? "ok" : "invalid";
        }
    }
    free(xml);
    return state;
}

void c300x_station_inventory_get(int client_fd)
{
    struct inventory *s = calloc(1, sizeof(*s));
    char *body = NULL;
    if (s) {
        int fd = open(C300X_INVENTORY_ARCHIVE, O_RDONLY | O_CLOEXEC | O_NONBLOCK | O_NOFOLLOW);
        const char *state = fd < 0 ? (errno == ENOENT ? "missing" : "unreadable") : read_archive(fd, s);
        if (fd >= 0) close(fd);
        if (strcmp(state, "ok")) { s->count = 0; s->truncated = 0; s->partial = 0; }
        size_t cap = 128 + s->count * (C300X_JSON_QUOTED_LEN(C300X_UNIT_NAME_LEN) + C300X_UNIT_WHERE_LEN + 128);
        size_t used = 0;
        body = malloc(cap);
        int ok = body && c300x_appendf(body, cap, &used,
            "{\"ok\":true,\"archive\":\"%s\",\"partial\":%s,\"truncated\":%s,\"items\":[", state,
            s->partial || s->truncated ? "true" : "false", s->truncated ? "true" : "false");
        for (size_t i = 0; ok && i < s->count; i++) {
            char name[C300X_JSON_QUOTED_LEN(C300X_UNIT_NAME_LEN)];
            const struct row *r = &s->rows[i];
            ok = c300x_appendf(body, cap, &used, "%s{\"type\":\"%s\",\"name\":%s,\"address\":\"%s\",\"class_id\":%u",
                i ? "," : "", r->type, c300x_json_string(r->name, name, sizeof(name)), r->address, r->class_id);
            if (ok && r->variant_id > 0) ok = c300x_appendf(body, cap, &used, ",\"variant_id\":%d", r->variant_id);
            if (ok) ok = c300x_appendf(body, cap, &used, "}");
        }
        if (!ok || !c300x_appendf(body, cap, &used, "]}\n")) { free(body); body = NULL; }
        free(s);
    }
    if (body) c300x_http_send_json(client_fd, 200, "OK", body);
    else c300x_http_send_json(client_fd, 503, "Service Unavailable", "{\"ok\":false,\"error\":\"inventory_unavailable\"}\n");
    free(body);
}
