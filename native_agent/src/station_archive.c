#define _LARGEFILE64_SOURCE 1
#include "station_archive.h"
#include "file_stat.h"

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "archive_xml.h"
#include "file_io.h"
#include "string_util.h"

#define ARCHIVE_MAX_BYTES (128 * 1024)
#define CONF_MAX_BYTES (128 * 1024)
#define OUTDOOR_UNITS_CID "10050"
#define DOOR_LOCK_CID "10060"
#define CLOUD_LOCK_DEV "5"
#define ACTUATORS_CID "3008"
#define STAIR_LIGHT_CID "2009"

int c300x_unit_where_valid(const char *where)
{
    size_t length = where != NULL ? strlen(where) : 0;
    int digits = 0;

    if (length == 0 || length >= C300X_UNIT_WHERE_LEN) {
        return 0;
    }
    for (const char *p = where; *p != '\0'; p++) {
        if (isdigit((unsigned char)*p)) {
            digits++;
        } else if (*p != '#' || digits == 0) {
            return 0;
        } else {
            digits = 0;
        }
    }
    return digits > 0;
}

/* Cuts text to fit out_len without splitting a UTF-8 character. */
static void fit_utf8(char *text, size_t used)
{
    size_t end = used;

    while (end > 0 && ((unsigned char)text[end - 1] & 0xC0) == 0x80) {
        end--;
    }
    if (end > 0 && ((unsigned char)text[end - 1] & 0x80) != 0) {
        /* A lead byte: keep it only with all of its continuation bytes. */
        unsigned char lead = (unsigned char)text[end - 1];
        size_t want = lead >= 0xF0 ? 4 : lead >= 0xE0 ? 3 : 2;
        if (used - (end - 1) < want) {
            used = end - 1;
        }
    }
    text[used] = '\0';
}

/* Values already have XML entities decoded. Never cut a bus address. */
static int tag_attribute(const char **attributes, const char *name, char *out, size_t out_len, int may_cut)
{
    for (; *attributes; attributes += 2) {
        if (strcmp(*attributes, name)) continue;
        size_t n = strlen(attributes[1]);
        if (n >= out_len && !may_cut) return -1;
        if (n >= out_len) n = out_len - 1;
        memcpy(out, attributes[1], n);
        fit_utf8(out, n);
        return 1;
    }
    return 0;
}

struct place {
    char cid[16];
    char dev[8];
    char where[C300X_UNIT_WHERE_LEN];
    char name[C300X_UNIT_NAME_LEN];
    int has_cid;
    int valid;
};

/* The attributes of one tag; an attribute it lacks keeps the value in place
 * (its <obj>'s). The tag's cid is its own. */
static void read_place(const char **attributes, struct place *place)
{
    place->cid[0] = '\0';
    int cid = tag_attribute(attributes, "cid", place->cid, sizeof(place->cid), 0);
    place->has_cid = cid != 0;
    if (cid < 0 || tag_attribute(attributes, "dev", place->dev, sizeof(place->dev), 0) < 0
        || tag_attribute(attributes, "where", place->where, sizeof(place->where), 0) < 0)
        place->valid = 0;
    (void)tag_attribute(attributes, "descr", place->name, sizeof(place->name), 1);
}

/* The bus address: dev (2 when the archive has none) followed by where. */
static int place_address(const struct place *place, char *out, size_t out_len)
{
    const char *dev = place->dev[0] != '\0' ? place->dev : "2";

    return place->valid && snprintf(out, out_len, "%s%s", dev, place->where) < (int)out_len
        && c300x_unit_where_valid(out);
}

static int add_entry(struct c300x_archive_entry *entries, int *count, const char *where, const char *name)
{
    for (int index = 0; index < *count; index++) {
        if (strcmp(entries[index].where, where) == 0) {
            return 1;
        }
    }
    if (*count < C300X_ARCHIVE_MAX_ENTRIES) {
        c300x_copy_string(entries[*count].where, sizeof(entries[0].where), where);
        c300x_copy_string(entries[*count].name, sizeof(entries[0].name), name);
        (*count)++;
        return 1;
    }
    return 0;
}

int c300x_unit_same_action(const char *first, const char *second)
{
    size_t n = strcspn(first, "#");
    return !strncmp(first, second, n) && (!second[n] || second[n] == '#');
}

static void add_outdoor(struct c300x_station_archive *archive, const char *where, const char *name)
{
    if (add_entry(archive->units, &archive->unit_count, where, name)) return;
    /* A distinct omitted address can still disqualify a retained plain caller. */
    for (int i = 0; i < archive->unit_count; i++) {
        if (c300x_unit_same_action(archive->units[i].where, where)) archive->omitted_sibling[i] = 1;
    }
}

struct archive_reader {
    struct c300x_station_archive *archive;
    struct place object;
    unsigned depth;
    int root;
};

static void archive_start(void *context, const char *tag, const char **attributes)
{
    struct archive_reader *r = context;
    ++r->depth;
    if (r->depth == 1) r->root = strcmp(tag, "archive") == 0;
    if (!r->root) return;
    if (r->depth == 2) {
        r->object = (struct place){.valid = 1};
        if (!strcmp(tag, "obj")) read_place(attributes, &r->object);
        return;
    }
    if (r->depth != 3 || strcmp(tag, "ist") || !r->object.has_cid) return;

    int units = strcmp(r->object.cid, OUTDOOR_UNITS_CID) == 0;
    int actuators = strcmp(r->object.cid, ACTUATORS_CID) == 0;
    int stair_light = strcmp(r->object.cid, STAIR_LIGHT_CID) == 0;
    struct c300x_station_archive *archive = r->archive;
    struct place place = r->object;
    read_place(attributes, &place);
    if (stair_light && !archive->stair_light) {
        archive->stair_light = 1;
        c300x_copy_string(archive->stair_light_name, sizeof(archive->stair_light_name), place.name);
    }
    char address[C300X_UNIT_WHERE_LEN];
    if (!place_address(&place, address, sizeof(address))) return;
    if (units && !place.has_cid) {
        add_outdoor(archive, address, place.name);
    } else if (units && strcmp(place.cid, DOOR_LOCK_CID) == 0 && strcmp(place.dev, CLOUD_LOCK_DEV) != 0) {
        add_entry(archive->locks, &archive->lock_count, address, place.name);
    } else if (actuators) {
        add_entry(archive->actuators, &archive->actuator_count, address, place.name);
    }
}

static void archive_end(void *context, const char *tag)
{
    struct archive_reader *r = context;
    (void)tag;
    --r->depth;
}

static int parse_archive(struct c300x_station_archive *archive, const char *xml, size_t length)
{
    struct archive_reader r = {.archive = archive};
    if (length <= ARCHIVE_MAX_BYTES && c300x_archive_xml(xml, (int)length, &r, archive_start, archive_end) == 1
        && r.root) return 1;
    /* No partial evidence from a malformed or interrupted document. */
    memset(archive, 0, sizeof(*archive));
    return 0;
}

static int element_text(const char *start, const char *end, const char *name, char *out, size_t out_len)
{
    char open[32], close[32];
    snprintf(open, sizeof(open), "<%s>", name);
    snprintf(close, sizeof(close), "</%s>", name);
    const char *value = strstr(start, open);
    if (value == NULL || value >= end) return 0;
    value += strlen(open);
    const char *value_end = strstr(value, close);
    if (value_end == NULL || value_end > end) return 0;
    while (value < value_end && isspace((unsigned char)*value)) value++;
    while (value_end > value && isspace((unsigned char)value_end[-1])) value_end--;
    if ((size_t)(value_end - value) >= out_len) return 0;
    memcpy(out, value, (size_t)(value_end - value));
    out[value_end - value] = '\0';
    return 1;
}

static int join_address(char *out, size_t out_len, const char *dev, const char *where)
{
    return snprintf(out, out_len, "%s%s", dev, where) < (int)out_len && c300x_unit_where_valid(out);
}

/* dev + address of the block [start, end) into out (1, 1 -> 11). */
static void block_address(const char *start, const char *end, char *out, size_t out_len)
{
    char dev[8], address[16];

    if (start == NULL || end == NULL
        || !element_text(start, end, "dev", dev, sizeof(dev))
        || !element_text(start, end, "address", address, sizeof(address))
        || !join_address(out, out_len, dev, address)) {
        out[0] = '\0';
    }
}

/* setup/vdes/communication: its own dev + address, outside p_default, is
 * the station (1, 1 -> 11). */
static void conf_own_where(const char *xml, char *out, size_t out_len)
{
    const char *communication = strstr(xml, "<communication>");
    const char *end = communication != NULL ? strstr(communication, "</communication>") : NULL;
    const char *block = communication != NULL ? strstr(communication, "<p_default>") : NULL;

    if (end != NULL && block != NULL && block < end) {
        end = block;
    }
    block_address(communication, end, out, out_len);
}

/* p_default: dev + address of the default outdoor unit (2, 0 -> 20). */
static void parse_conf(struct c300x_station_archive *archive, const char *xml)
{
    const char *block = strstr(xml, "<p_default>");
    const char *block_end = block != NULL ? strstr(block, "</p_default>") : NULL;

    block_address(block, block_end, archive->default_where, sizeof(archive->default_where));
    conf_own_where(xml, archive->own_where, sizeof(archive->own_where));
    /* Whole: the station writes the file while it boots. */
    archive->conf_read = strstr(xml, "</configuratore>") != NULL;
}

void c300x_station_archive_parse(struct c300x_station_archive *archive, const char *archive_xml,
                                 const char *conf_xml)
{
    memset(archive, 0, sizeof(*archive));
    if (archive_xml != NULL) {
        (void)parse_archive(archive, archive_xml, strlen(archive_xml));
    }
    if (conf_xml != NULL) {
        parse_conf(archive, conf_xml);
    }
}

/* No stat(): the device's old libc does not export it. */
char *c300x_station_file_read(const char *path, size_t limit, const char **state)
{
    char *text = malloc(limit);
    int truncated = 0;

    errno = 0;
    if (text == NULL || !read_bounded_text_file(path, text, limit, &truncated) || truncated) {
        *state = text != NULL && errno == ENOENT ? "missing" : "unreadable";
        free(text);
        return NULL;
    }
    *state = "ok";
    return text;
}

char *c300x_station_verified_text(const char *path, size_t limit, size_t *length, const char **state)
{
    c300x_file_stat st, after;
    char *xml = NULL;
    *state = "unreadable";
    int fd = open(path, O_RDONLY | O_CLOEXEC | O_NONBLOCK | O_NOFOLLOW);
    if (fd < 0) { if (errno == ENOENT) *state = "missing"; return NULL; }
    if (c300x_fd_stat(fd, &st) || !S_ISREG(st.st_mode) || st.st_size < 0) goto done;
    if ((unsigned long long)st.st_size > limit) { *state = "too_large"; goto done; }
    size_t size = (size_t)st.st_size, used = 0;
    xml = malloc(size + 1);
    if (!xml) goto done;
    while (used < size) {
        ssize_t n = read(fd, xml + used, size - used);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) break;
        used += (size_t)n;
    }
    xml[used] = 0;
    if (used == size && !c300x_fd_stat(fd, &after) && st.st_size == after.st_size &&
            st.st_ctim.tv_sec == after.st_ctim.tv_sec && st.st_ctim.tv_nsec == after.st_ctim.tv_nsec) {
        *length = size;
        *state = "ok";
    } else {
        free(xml);
        xml = NULL;
    }
done:
    close(fd);
    return xml;
}

void c300x_station_archive_load(struct c300x_station_archive *archive, const char *archive_path,
                                const char *conf_path, const char **archive_state)
{
    const char *conf_state = "missing";
    size_t length;
    char *archive_xml = c300x_station_verified_text(archive_path, ARCHIVE_MAX_BYTES, &length, archive_state);
    char *conf_xml = c300x_station_file_read(conf_path, CONF_MAX_BYTES, &conf_state);

    memset(archive, 0, sizeof(*archive));
    if (archive_xml ? !parse_archive(archive, archive_xml, length) : strcmp(*archive_state, "missing"))
        *archive_state = "unreadable";
    if (conf_xml) parse_conf(archive, conf_xml);
    free(archive_xml);
    free(conf_xml);
}

int c300x_station_own_where(const char *conf_path, char *out, size_t out_len)
{
    const char *state = "missing";
    char *conf_xml = c300x_station_file_read(conf_path, CONF_MAX_BYTES, &state);

    out[0] = '\0';
    if (conf_xml != NULL) {
        conf_own_where(conf_xml, out, out_len);
    }
    free(conf_xml);
    return out[0] != '\0';
}
