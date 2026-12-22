#if defined(__arm__) && !defined(_LARGEFILE64_SOURCE)
#define _LARGEFILE64_SOURCE
#endif

#include "overlay_adopt.h"

#include "audio_codec.h"
#include "camera_crop.h"
#include "camera_quality.h"
#include "camera_settings.h"
#include "device_file.h"
#include "device_routing.h"
#include "file_io.h"
#include "file_stat.h"
#include "overlay_mount.h"
#include "overlay_store.h"
#include "overlay_takeover.h"
#include "root_mount.h"
#include "sha256.h"

#include <dirent.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <unistd.h>

/* The only display library pair managed by the previous agent. */
#ifndef C300X_DISPLAY_TOUCH_STOCK_SHA256
#define C300X_DISPLAY_TOUCH_STOCK_SHA256 "bdbff744eebe0f8acbf13d9aebb7868e2f60c9cfc9ffd1a7014abbee86701fe4"
#endif
#ifndef C300X_DISPLAY_TOUCH_PATCHED_SHA256
#define C300X_DISPLAY_TOUCH_PATCHED_SHA256 "8088d9cdc83aaecb875357becb1579be273e9c34fa28c2dadb470db6d4080b5e"
#endif

enum kind { STACK, CAMERA, LINPHONE, AUDIO_HOOK, EACH_FILE, DISPLAY_LIBRARY, PAGES, FIREWALL };

/* Where the originals are kept, and what they are the originals of. The
 * camera's and the codec's copy of one file: the older one is the original.
 * DISPLAY_LIBRARY: the original goes back and no patch is kept (the display
 * library; its swipe threshold comes with the display start script now). */
static const struct source {
    enum kind kind;
    const char *kept, *other, *env, *target;
} SOURCES[] = {
    {STACK, "original/stack_open.xml", "original/stack_open.xml.camera", "C300X_AUDIO_STACK_OPEN",
        "/home/bticino/cfg/stack_open.xml"},
    {CAMERA, "original/bt_answering_machine", NULL, "C300X_CAMERA_QUALITY_FILE",
        "/home/bticino/cfg/bt_answering_machine"},
    {LINPHONE, "original/linphone.conf", NULL, "C300X_AUDIO_LINPHONE_CONF", "/etc/linphone.conf"},
    {AUDIO_HOOK, "original/Audio_State.sh", NULL, "C300X_AUDIO_STATE_HOOK", "/home/root/demo/Audio_State.sh"},
    {EACH_FILE, "original/home/bticino/bin", NULL, "C300X_ROUTING_TARGET_DIR", "/home/bticino/bin"},
    {EACH_FILE, "original/bin", NULL, "C300X_ROUTING_TARGET_DIR", "/home/bticino/bin"},
    {DISPLAY_LIBRARY, "original/usr/lib/libQtGuiE.so.4.8.7", NULL, "C300X_DISPLAY_TOUCH_TARGET_DIR", "/usr/lib"},
    {PAGES, "original/gui/skins/default", NULL, "C300X_QML_GUI_DIR", "/home/bticino/bin/gui/skins/default"},
    {PAGES, "c100x-display", NULL, "C100X_GUI_DIR", "/home/bticino/bin/gui/skins/default"},
    {FIREWALL, NULL, NULL, "C300X_IPTABLES", "/etc/network/if-pre-up.d/iptables"},
    {FIREWALL, NULL, NULL, "C300X_IPTABLES6", "/etc/network/if-pre-up.d/iptables6"},
};

static int kept_path(const char *name, char *out, size_t out_len)
{
    const char *root = getenv("C300X_BACKUP_ROOT");
    return snprintf(out, out_len, "%s/%s", root != NULL && root[0] != '\0'
        ? root : "/home/bticino/cfg/extra/c300x-device-file-backups", name) < (int)out_len;
}

static int is_file(const char *path, c300x_file_stat *st)
{
    return c300x_link_stat(path, st) == 0 && S_ISREG(st->st_mode);
}

/* The patched content of one file, with the hash of its original; nothing
 * when the file is the original. original NULL: the station had none. */
static int add_record(struct c300x_overlay_image *image, const char *name, const char *path,
    const unsigned char *original, size_t original_len)
{
    struct c300x_overlay_record *record;
    unsigned char *data;
    size_t len;
    c300x_file_stat st;

    if (c300x_path_stat(path, &st) != 0 || !c300x_overlay_read(path, &data, &len)) {
        return 0;
    }
    if (original != NULL && len == original_len && memcmp(data, original, len) == 0) {
        free(data);
        return 1;
    }
    record = c300x_overlay_image_add(image);
    if (record == NULL) {
        free(data);
        return 0;
    }
    record->owned = data;
    record->data = data;
    record->len = len;
    /* Kept as the changes to it: it is not back on the station yet. */
    record->original = original;
    record->original_len = original_len;
    record->mode = st.st_mode & 07777;
    snprintf(record->name, sizeof(record->name), "%s", name);
    snprintf(record->stock, sizeof(record->stock), "-");
    return c300x_sha256_bytes_hex(data, len, record->sha, sizeof(record->sha))
        && (original == NULL || c300x_sha256_bytes_hex(original, original_len, record->stock, sizeof(record->stock)));
}

/* A line of the agent's own block, "# c300x-native-agent [ipv6 ]firewall begin".
 * The file read ends with a NUL. */
static int agent_marker(const char *text, size_t line, const char *word)
{
    const char *found;

    if (strncmp(text, "# c300x-native-agent ", 21) != 0) {
        return 0;
    }
    found = strstr(text, word);
    return found != NULL && (size_t)(found - text) + strlen(word) <= line;
}

/* Drop only the complete source-port stanza emitted by the old agent.
 * Match both ports and never rewrite rules outside the managed block. */
static int upgrade_ipv6(struct c300x_overlay_record *record)
{
    static const char prefix[] = "    if ! ip6tables -C INPUT -p tcp --sport ";
    char *start = (char *)record->owned, *line = start;
    int inside = 0;

    while (*line) {
        char *end = strchr(line, '\n');
        if (!end) {
            break;
        }
        size_t len = (size_t)(end - line) + 1;
        if (agent_marker(line, len, "ipv6 firewall begin")) {
            inside = 1;
        } else if (agent_marker(line, len, "firewall end")) {
            inside = 0;
        } else if (inside && !strncmp(line, prefix, sizeof(prefix) - 1)) {
            const char *port = line + sizeof(prefix) - 1;
            size_t digits = strspn(port, "0123456789");
            if (digits > 0 && digits <= 5) {
                char stanza[192];
                int n = snprintf(stanza, sizeof(stanza),
                    "%s%.*s -j ACCEPT 2>/dev/null; then\n"
                    "        ip6tables -I INPUT 1 -p tcp --sport %.*s -j ACCEPT\n"
                    "    fi\n", prefix, (int)digits, port, (int)digits, port);
                if (n > 0 && (size_t)n < sizeof(stanza) && !strncmp(line, stanza, (size_t)n)) {
                    record->len -= (size_t)n;
                    memmove(line, line + n, record->len - (size_t)(line - start) + 1);
                    continue;
                }
            }
        }
        line = end + 1;
    }
    return c300x_sha256_bytes_hex(record->data, record->len, record->sha, sizeof(record->sha));
}

/* 3.7 replaced a verified stock or neutral stub with its entire v1 script.
 * The marker alone does not establish that the script is still ours. */
#ifndef STOCK_HOOK_SHA256
#define STOCK_HOOK_SHA256 "358cd68c78aa70569e9ec4546afa8c4ff33227f4bf21d8a586ae93a3a0a15aa8"
#endif
static int hook_matches(const struct c300x_overlay_record *record)
{
    static const char *const v1[] = { /* gain 12 through 15 */
        "a34b3d8a0b4a15c90e803cae63eba6a3758a998990174d8de0e92f6c65090557",
        "f0e893edec8ffcaffc6f790464a1deb4f20d96d0cb3133fa5ffff8d6f49062a2",
        "362637f0eb5f317e0fd4ea8f576934e614f514ee5bf9450fe20ef99011edc93f",
        "00f890d9465d5e50ae21f06fa2c551c1b09f67ca604d1e27737e187e5335c5c8",
    };
    if (strcmp(record->stock, STOCK_HOOK_SHA256) && strcmp((const char *)record->original, "#!/bin/sh\nexit 1\n")) {
        return 0;
    }
    for (size_t i = 0; i < sizeof(v1) / sizeof(v1[0]); i++) {
        if (!strcmp(record->sha, v1[i])) return 1;
    }
    return 0;
}

static int known_size(int low, const struct c300x_camera_values *values, const int *crop)
{
    struct c300x_camera_values preset;
    const char *name;
    for (size_t i = 0; (name = c300x_camera_quality_size_at(low, i)) != NULL; i++) {
        if (!c300x_camera_quality_size_values(low, name, &preset)) continue;
        if (crop ? !memcmp(crop, preset.crop, sizeof(preset.crop))
                 : (values->width == preset.width && values->height == preset.height)) return 1;
    }
    return 0;
}

/* Both streams could be changed in succession against the same backup. */
static int camera_matches(const char *saved, const char *live)
{
    char *text = strdup(saved);
    if (!text) return -1;
    for (int low = 0; low <= 1; low++) {
        struct c300x_camera_values values, before;
        if (!c300x_camera_settings_parse(live, low, &values)
            || !c300x_camera_settings_parse(saved, low, &before)) continue;
        int size_changed = values.width != before.width || values.height != before.height;
        int bitrate = values.bitrate_kbps, fps = values.fps;
        if (!size_changed && bitrate == before.bitrate_kbps && fps == before.fps) continue;
        /* 3.7 limits, including the former 24 fps ceiling on the high stream. */
        if ((size_changed && !known_size(low, &values, NULL))
            || (bitrate != before.bitrate_kbps && (bitrate < (low ? 100 : 300) || bitrate > (low ? 2000 : 3000)))
            || (fps != before.fps && (fps < 5 || fps > (low ? 25 : 24)))) {
            free(text);
            return 0;
        }
        text = c300x_camera_settings_with(text, low, &values);
        if (!text) return -1;
    }
    int match = !strcmp(text, live);
    free(text);
    return match;
}

/* Replay only the old agent's edits. All other bytes must still agree.
 * 1 verified, 0 unrelated, -1 could not build the comparison. */
static int patch_matches(enum kind kind, const struct c300x_overlay_record *record)
{
    const char *saved = (const char *)record->original, *live = (const char *)record->data;
    if (memchr(saved, 0, record->original_len) || memchr(live, 0, record->len)) return 0;
    if (kind == AUDIO_HOOK) return hook_matches(record);
    if (kind == LINPHONE) return c300x_audio_codec_patch_matches(saved, live, 1);
    if (kind == CAMERA) return camera_matches(saved, live);
    if (kind == STACK) {
        int crop[4], before[4];
        int match = c300x_audio_codec_patch_matches(saved, live, 0);
        if (match || !c300x_camera_crop_parse(live, crop) || !c300x_camera_crop_parse(saved, before)) {
            return match;
        }
        if (!known_size(0, NULL, crop)) return 0;
        char *cut = c300x_camera_crop_with(strdup(saved), crop);
        if (!cut) return -1;
        match = !strcmp(cut, live) ? 1 : c300x_audio_codec_patch_matches(cut, live, 0);
        free(cut);
        return match;
    }
    return 0;
}

/* Retire only the unverified pair, leaving other migrations independent.
 * Move the selected (older) copy last so a retry never promotes the newer one. */
static int retire_file(const char *kept, const char *other)
{
    char folder[C300X_OVERLAY_PATH], path[C300X_OVERLAY_PATH];
    const char *copies[] = {other, kept};
    if (!kept_path("previous-system-XXXXXX", folder, sizeof(folder)) || !mkdtemp(folder)) return 0;
    for (size_t i = 0; i < sizeof(copies) / sizeof(copies[0]); i++) {
        if (!copies[i]) continue;
        const char *name = strrchr(copies[i], '/');
        if (!name || snprintf(path, sizeof(path), "%s%s", folder, name) >= (int)sizeof(path)
            || rename(copies[i], path) != 0) return 0;
    }
    return 1;
}

/* Kept first, so a power cut in between loses neither of the two. */
static int adopt_file(const char *target, const unsigned char *original, size_t original_len,
    enum kind kind, const char *kept, const char *other, int ipv6)
{
    struct c300x_overlay_image image;
    int ok;

    c300x_overlay_image_init(&image, target, 0);
    ok = add_record(&image, ".", target, original, original_len);
    if (ok && image.count > 0) {
        int match = kind == EACH_FILE || kind == FIREWALL ? 1 : patch_matches(kind, &image.records[0]);
        if (!match) {
            ok = retire_file(kept, other);
        } else {
            ok = match > 0 && (!ipv6 || upgrade_ipv6(&image.records[0])) && c300x_overlay_store_save(&image)
                && c300x_device_file_write(target, (const char *)original, original_len);
        }
    }
    c300x_overlay_image_free(&image);
    return ok;
}

static int adopt_from(const char *target, const char *kept, const char *other, enum kind kind)
{
    unsigned char *original;
    size_t len;
    c300x_file_stat st;
    int ok;

    if (!is_file(kept, &st) || !is_file(target, &st)) {
        return 1;
    }
    if (!c300x_overlay_read(kept, &original, &len)) {
        return 0;
    }
    ok = adopt_file(target, original, len, kind, kept, other, 0);
    free(original);
    return ok;
}

/* The original back in place, without a patch. */
static int restore_display_library(const char *folder, const char *kept)
{
    char target[C300X_OVERLAY_PATH];
    unsigned char *original;
    size_t len;
    c300x_file_stat st;
    char sha[65], kept_sha[65];
    int ok;

    if (c300x_link_stat(kept, &st) != 0) {
        return errno == ENOENT;
    }
    if (!S_ISREG(st.st_mode)
        || snprintf(target, sizeof(target), "%s/libQtGuiE.so.4.8.7", folder) >= (int)sizeof(target)
        || !is_file(target, &st) || !c300x_sha256_file_hex(target, sha, sizeof(sha))) {
        return 0;
    }
    if (strcmp(sha, C300X_DISPLAY_TOUCH_STOCK_SHA256) == 0) {
        return 1;
    }
    if (strcmp(sha, C300X_DISPLAY_TOUCH_PATCHED_SHA256) != 0 || !c300x_overlay_read(kept, &original, &len)) {
        return 0;
    }
    ok = c300x_sha256_bytes_hex(original, len, kept_sha, sizeof(kept_sha))
        && strcmp(kept_sha, C300X_DISPLAY_TOUCH_STOCK_SHA256) == 0
        && c300x_device_file_write(target, (const char *)original, len);
    free(original);
    return ok;
}

static int adopt_each(const char *folder, const char *kept)
{
    char target[C300X_OVERLAY_PATH], original[C300X_OVERLAY_PATH];
    struct dirent *entry;
    DIR *directory = opendir(kept);
    int ok = 1;

    while (directory != NULL && (entry = readdir(directory)) != NULL) {
        if (snprintf(target, sizeof(target), "%s/%s", folder, entry->d_name) < (int)sizeof(target)
            && snprintf(original, sizeof(original), "%s/%s", kept, entry->d_name) < (int)sizeof(original)) {
            /* On retry the individual programs, not their folder, are mounted. */
            if (!c300x_overlay_mount_covered(target)) {
                ok = adopt_from(target, original, NULL, EACH_FILE) && ok;
            }
        }
    }
    if (directory != NULL) {
        closedir(directory);
    }
    return ok;
}

/* The pages those agents added; no original has such a name. */
static int added_page(const char *name)
{
    return strcasestr(name, "c300x") != NULL || strncmp(name, ".c100x-", 7) == 0
        || strcmp(name, "Alarm.qml") == 0 || strcmp(name, "HomeAssistant.qml") == 0;
}

/* A page those agents added is one of the agent's own (overlay_image.h): its
 * own one is laid over, one it has not yet goes into its folder first. */
static int add_page(struct c300x_overlay_image *image, const char *name, const char *path)
{
    char own[C300X_OVERLAY_PATH];
    unsigned char *data = NULL;
    size_t len, before = image->count;
    c300x_file_stat st;
    int ok;

    if (!c300x_overlay_own_path(name, own, sizeof(own)) || c300x_path_stat(path, &st) != 0) {
        return 0;
    }
    if (access(own, F_OK) != 0) {
        ok = c300x_overlay_read(path, &data, &len) && mkdir_parent(own, 0755)
            && c300x_device_file_write(own, (const char *)data, len);
        free(data);
        if (!ok) {
            return 0;
        }
    }
    ok = add_record(image, name, own, NULL, 0);
    if (ok && image->count > before) {
        image->records[before].mode = st.st_mode & 07777;
    }
    return ok;
}

static int collect_pages(struct c300x_overlay_image *image, const char *folder, const char *kept, const char *below)
{
    char path[C300X_OVERLAY_PATH], original[C300X_OVERLAY_PATH], name[C300X_OVERLAY_NAME];
    struct dirent *entry;
    DIR *directory;
    int ok = 1;

    if (snprintf(path, sizeof(path), "%s/%s", folder, below) >= (int)sizeof(path)
        || (directory = opendir(path)) == NULL) {
        return 0;
    }
    while (ok && (entry = readdir(directory)) != NULL) {
        unsigned char *data = NULL;
        size_t len = 0;
        c300x_file_stat st;

        if (strcmp(entry->d_name, ".") == 0 || strcmp(entry->d_name, "..") == 0) {
            continue;
        }
        ok = snprintf(name, sizeof(name), "%s%s%s", below, below[0] != '\0' ? "/" : "", entry->d_name)
                < (int)sizeof(name)
            && snprintf(path, sizeof(path), "%s/%s", folder, name) < (int)sizeof(path)
            && snprintf(original, sizeof(original), "%s/%s", kept, name) < (int)sizeof(original)
            && c300x_link_stat(path, &st) == 0;
        if (ok && S_ISDIR(st.st_mode)) {
            ok = collect_pages(image, folder, kept, name);
        } else if (ok && S_ISREG(st.st_mode) && added_page(name)) {
            ok = add_page(image, name, path);
        } else if (ok && S_ISREG(st.st_mode) && is_file(original, &st)) {
            size_t before = image->count;
            ok = c300x_overlay_read(original, &data, &len) && add_record(image, name, path, data, len);
            if (ok && image->count > before) {
                image->records[before].original_owned = data;
            } else {
                free(data);
            }
        }
    }
    closedir(directory);
    return ok;
}

static int restore_page(const char *folder, const char *kept, const struct c300x_overlay_record *record)
{
    char path[C300X_OVERLAY_PATH], original[C300X_OVERLAY_PATH];
    unsigned char *data;
    char sha[65];
    size_t len, root = strlen(folder);
    int ok;

    if (snprintf(path, sizeof(path), "%s/%s", folder, record->name) >= (int)sizeof(path)
        || snprintf(original, sizeof(original), "%s/%s", kept, record->name) >= (int)sizeof(original)) {
        return 0;
    }
    if (strcmp(record->stock, "-") != 0) {
        if (c300x_sha256_file_hex(path, sha, sizeof(sha)) && strcmp(sha, record->stock) == 0) {
            return 1;
        }
        ok = c300x_overlay_read(original, &data, &len);
        if (ok) {
            ok = c300x_device_file_write(path, (const char *)data, len);
            free(data);
        }
        return ok;
    }
    ok = unlink(path) == 0 || errno == ENOENT;
    /* A folder of added pages only is empty now; any other one stays. */
    for (char *end = strrchr(path, '/'); ok && end != NULL && (size_t)(end - path) > root; end = strrchr(path, '/')) {
        *end = '\0';
        if (rmdir(path) != 0) {
            break;
        }
    }
    return ok;
}

static int adopt_pages(const char *folder, const char *kept)
{
    struct c300x_overlay_image image;
    char path[C300X_OVERLAY_PATH];
    int ok;

    if (access(kept, F_OK) != 0) {
        return 1;
    }
    /* Cut off after it was kept: some pages are the originals already. */
    ok = c300x_overlay_image_path(folder, path, sizeof(path)) && c300x_overlay_image_load(path, &image, 0);
    if (!ok) {
        c300x_overlay_image_init(&image, folder, 1);
        ok = collect_pages(&image, folder, kept, "");
        /* A fresh display tree has no agent pages. Differences from an old
         * backup alone do not prove a patch. A saved image above handles retries. */
        int added = 0;
        for (size_t i = 0; i < image.count; i++) {
            added |= added_page(image.records[i].name);
        }
        if (ok && !added) {
            c300x_overlay_image_free(&image);
            return 1;
        }
        ok = ok && c300x_overlay_store_save(&image);
    }
    if (ok) {
        for (size_t i = 0; ok && i < image.count; i++) {
            ok = restore_page(folder, kept, &image.records[i]);
        }
    }
    c300x_overlay_image_free(&image);
    return ok;
}

/* The vendor's rules without the agent's block: another tool may have changed
 * the rest since the copy was made. */
static int adopt_firewall(const char *target, int ipv6)
{
    unsigned char *data;
    size_t len, out = 0;
    c300x_file_stat st;
    int inside = 0, ok;

    if (!is_file(target, &st)) {
        return 1;
    }
    if (!c300x_overlay_read(target, &data, &len)) {
        return 0;
    }
    if (data == NULL) {
        return 1;
    }
    unsigned char *rules = malloc(len + 1);
    for (size_t at = 0; rules != NULL && at < len;) {
        const unsigned char *end = memchr(data + at, '\n', len - at);
        size_t line = end != NULL ? (size_t)(end - data) - at + 1 : len - at;
        const char *text = (const char *)data + at;

        if (agent_marker(text, line, "firewall begin")) {
            inside = 1;
        } else if (agent_marker(text, line, "firewall end")) {
            inside = 0;
        } else if (!inside) {
            memcpy(rules + out, text, line);
            out += line;
        }
        at += line;
    }
    /* A block without its end: nobody can say where the vendor's rules go on. */
    ok = rules != NULL && (inside || adopt_file(target, rules, out, FIREWALL, NULL, NULL, ipv6));
    free(rules);
    free(data);
    return ok;
}

static const char *destination(const struct source *source)
{
    const char *env = getenv(source->env);
    return env != NULL && env[0] != '\0' ? env : source->target;
}

/* The data partition can survive replacement of the system partition.
 * Check the whole set before writing even the first configuration file. */
static int check_system(const struct source *source)
{
    char kept[C300X_OVERLAY_PATH], target[C300X_OVERLAY_PATH], live[65], saved[65];
    const char *folder = destination(source);
    c300x_file_stat st;
    DIR *dir;
    struct dirent *entry;
    int match = 1;

    if (!kept_path(source->kept, kept, sizeof(kept))) {
        return -1;
    }
    if (source->kind == DISPLAY_LIBRARY) {
        if (c300x_link_stat(kept, &st) != 0) {
            return errno == ENOENT ? 1 : -1;
        }
        if (!S_ISREG(st.st_mode) || !c300x_sha256_file_hex(kept, saved, sizeof(saved))
            || snprintf(target, sizeof(target), "%s/libQtGuiE.so.4.8.7", folder) >= (int)sizeof(target)) {
            return -1;
        }
        if (c300x_link_stat(target, &st) != 0) {
            return errno == ENOENT && !strcmp(saved, C300X_DISPLAY_TOUCH_STOCK_SHA256) ? 0 : -1;
        }
        if (!S_ISREG(st.st_mode) || !c300x_sha256_file_hex(target, live, sizeof(live))) {
            return -1;
        }
        if (!strcmp(live, C300X_DISPLAY_TOUCH_STOCK_SHA256)) {
            return 1;
        }
        if (strcmp(saved, C300X_DISPLAY_TOUCH_STOCK_SHA256)) {
            return -1;
        }
        return !strcmp(live, C300X_DISPLAY_TOUCH_PATCHED_SHA256);
    }
    dir = opendir(kept);
    if (!dir) {
        return errno == ENOENT ? 1 : -1;
    }
    while (match && (entry = readdir(dir)) != NULL) {
        char original[C300X_OVERLAY_PATH];
        if (snprintf(original, sizeof(original), "%s/%s", kept, entry->d_name) >= (int)sizeof(original)
            || snprintf(target, sizeof(target), "%s/%s", folder, entry->d_name) >= (int)sizeof(target)) {
            match = -1;
            break;
        }
        if (is_file(original, &st) && is_file(target, &st) && !c300x_overlay_mount_covered(target)) {
            if (!c300x_sha256_file_hex(target, live, sizeof(live))) {
                match = -1;
                break;
            }
            if (c300x_device_routing_stock_hash(live)) {
                match = c300x_sha256_file_hex(original, saved, sizeof(saved)) ? !strcmp(saved, live) : -1;
                if (match < 0) {
                    break;
                }
            }
        }
    }
    closedir(dir);
    return match;
}

static int retire_originals(const char *originals, const char *pages)
{
    char folder[C300X_OVERLAY_PATH], path[C300X_OVERLAY_PATH];

    /* Move the directory containing the mismatch last, so a retry still sees it. */
    if (!kept_path("previous-system-XXXXXX", folder, sizeof(folder)) || !mkdtemp(folder)
        || snprintf(path, sizeof(path), "%s/c100x-display", folder) >= (int)sizeof(path)
        || (rename(pages, path) != 0 && errno != ENOENT)
        || snprintf(path, sizeof(path), "%s/original", folder) >= (int)sizeof(path)
        || rename(originals, path) != 0) {
        return 0;
    }
    c300x_overlay_takeover_done();
    sync();
    return 1;
}

static int adopt(const struct source *source)
{
    const char *target = destination(source);
    char kept[C300X_OVERLAY_PATH], other[C300X_OVERLAY_PATH];
    c300x_file_stat st, other_st;

    if (c300x_overlay_mount_covered(target)) {
        return 1;
    }
    if (source->kind == FIREWALL) {
        return adopt_firewall(target, strcmp(source->env, "C300X_IPTABLES6") == 0);
    }
    if (!kept_path(source->kept, kept, sizeof(kept))) {
        return 0;
    }
    if (source->kind == DISPLAY_LIBRARY) {
        return restore_display_library(target, kept);
    }
    if (source->kind == EACH_FILE) {
        return adopt_each(target, kept);
    }
    if (source->kind == PAGES) {
        return adopt_pages(target, kept);
    }
    if (source->other != NULL && kept_path(source->other, other, sizeof(other)) && is_file(other, &other_st)) {
        if (!is_file(kept, &st)) return adopt_from(target, other, NULL, source->kind);
        if (other_st.st_mtime < st.st_mtime) return adopt_from(target, other, kept, source->kind);
        return adopt_from(target, kept, other, source->kind);
    }
    return adopt_from(target, kept, NULL, source->kind);
}

int c300x_overlay_adopt(void)
{
    char originals[C300X_OVERLAY_PATH], pages[C300X_OVERLAY_PATH];
    int ok = 1;

    if (!kept_path("original", originals, sizeof(originals)) || !kept_path("c100x-display", pages, sizeof(pages))
        || (access(originals, F_OK) != 0 && access(pages, F_OK) != 0)) {
        return 1;
    }
    for (size_t i = 0; i < sizeof(SOURCES) / sizeof(SOURCES[0]); i++) {
        if (SOURCES[i].kind == DISPLAY_LIBRARY || SOURCES[i].kind == EACH_FILE) {
            int match = check_system(&SOURCES[i]);
            if (match < 0) {
                fprintf(stderr, "overlay: the patch of %s was not taken over\n", SOURCES[i].target);
                return 0;
            }
            if (!match) {
                return retire_originals(originals, pages);
            }
        }
    }
    if (!c300x_root_remount("rw")) {
        return 0;
    }
    for (size_t i = 0; i < sizeof(SOURCES) / sizeof(SOURCES[0]); i++) {
        if (!adopt(&SOURCES[i])) {
            fprintf(stderr, "overlay: the patch of %s was not taken over\n", SOURCES[i].target);
            ok = 0;
        }
    }
    sync();
    if (!c300x_root_finish_takeover()) {
        fprintf(stderr, "overlay: root still writable, keeping originals for retry\n");
        return 0;
    }
    ok = ok && remove_tree(originals) && remove_tree(pages);
    if (ok) {
        /* Only a folder with nothing else in it (legacy-mqtt/ stays). */
        if (kept_path("", originals, sizeof(originals))) {
            (void)rmdir(originals);
        }
        c300x_overlay_takeover_done();
    }
    return ok;
}
