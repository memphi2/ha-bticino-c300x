#define _POSIX_C_SOURCE 200809L

#include "media_geometry_patch.h"
#include "c300x_agent.h"
#include "device_patch_io.h"
#include "overlay.h"
#include "sha256.h"

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define IMAGE_SIZE 186932
#define PATH_SIZE C300X_MAX_PATH_LEN
/* Only verified builds are supported. No vendor executable is bundled. */
#ifndef C300X_MEDIA_GEOMETRY_STOCK_SHA256
#define C300X_MEDIA_GEOMETRY_STOCK_SHA256 "97b61ad80e67c1b3ea494956568645b93c7fe3ef359f77af9c7e2ad6dff1bf9e"
#endif
#ifndef C300X_MEDIA_GEOMETRY_PATCHED_SHA256
#define C300X_MEDIA_GEOMETRY_PATCHED_SHA256 "baac8d478db5c4ae1baa46da963b379941d2952cfe047f3030b6a3182579821c"
#endif
#ifndef C300X_MEDIA_GEOMETRY_STOCK_SHA256_2_0_2
#define C300X_MEDIA_GEOMETRY_STOCK_SHA256_2_0_2 "e08227abb4bbc8ec47cdb6a2cf875c1b32c70ad0a295482b5ee7d73672b7479b"
#endif
#ifndef C300X_MEDIA_GEOMETRY_PATCHED_SHA256_2_0_2
#define C300X_MEDIA_GEOMETRY_PATCHED_SHA256_2_0_2 "b8b278f801284f8e573700554054e886e5ab256c08f09a609c15bdff2bb73e1d"
#endif
#ifndef C300X_MEDIA_GEOMETRY_LCD_SHA256
#define C300X_MEDIA_GEOMETRY_LCD_SHA256 "1c974e2d8ae58d04044a46162b54664ce08674c967d66c20267caaebfcad964e"
#endif
#ifndef C300X_MEDIA_GEOMETRY_LCD_SHA256_2_0_2
#define C300X_MEDIA_GEOMETRY_LCD_SHA256_2_0_2 "d5d8ba6a53c6044f9bdbc658e1a1e149dd0ae342889259cc0c55e9b5b5a0924e"
#endif
#define VARIANT_STATES 3
#ifndef C300X_MEDIA_GEOMETRY_TARGET_DIR
#define C300X_MEDIA_GEOMETRY_TARGET_DIR "/home/bticino/bin"
#endif

int c300x_media_geometry_process_name(char *buf, size_t len)
{
    static const char name[] = "bt_av_media";
    if (!buf || len < sizeof(name)) return 0;
    memcpy(buf, name, sizeof(name));
    return 1;
}

static const char *media_path(char out[PATH_SIZE])
{
    const char *p = getenv("C300X_MEDIA_GEOMETRY_TARGET");
    char name[32];
    if (p && *p) return p;
    if (!c300x_media_geometry_process_name(name, sizeof(name))) return NULL;
    int written = snprintf(out, PATH_SIZE, "%s/%s", C300X_MEDIA_GEOMETRY_TARGET_DIR, name);
    return written >= 0 && written < PATH_SIZE ? out : NULL;
}

/* The whole executable when it has the size of the verified builds. */
static int read_image(const char *path, int flags, unsigned char *data)
{
    unsigned char extra;
    size_t used = 0;
    int fd = path ? open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC | flags) : -1;

    if (fd < 0) return 0;
    while (used < IMAGE_SIZE) {
        ssize_t n = read(fd, data + used, IMAGE_SIZE - used);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) break;
        used += (size_t)n;
    }
    int ok = used == IMAGE_SIZE && read(fd, &extra, 1) == 0;
    close(fd);
    return ok;
}

/* Identify the firmware and its geometry without normalizing any bytes. */
static int identify(const unsigned char *data)
{
    static const char *const variants[][VARIANT_STATES] = {
        {C300X_MEDIA_GEOMETRY_STOCK_SHA256, C300X_MEDIA_GEOMETRY_PATCHED_SHA256,
            C300X_MEDIA_GEOMETRY_LCD_SHA256},
        {C300X_MEDIA_GEOMETRY_STOCK_SHA256_2_0_2, C300X_MEDIA_GEOMETRY_PATCHED_SHA256_2_0_2,
            C300X_MEDIA_GEOMETRY_LCD_SHA256_2_0_2},
    };
    char hash[65];
    if (!c300x_sha256_bytes_hex(data, IMAGE_SIZE, hash, sizeof(hash))) return C300X_MEDIA_GEOMETRY_UNKNOWN;
    for (size_t i = 0; i < sizeof(variants) / sizeof(variants[0]); i++) {
        for (int mode = 0; mode < VARIANT_STATES; mode++)
            if (!strcmp(hash, variants[i][mode])) return (int)i * VARIANT_STATES + mode;
    }
    return C300X_MEDIA_GEOMETRY_UNKNOWN;
}

static enum c300x_media_geometry_state image_state(const char *path, int flags)
{
    unsigned char *data = malloc(IMAGE_SIZE);
    int identity = data && read_image(path, flags, data) ? identify(data) : C300X_MEDIA_GEOMETRY_UNKNOWN;

    free(data);
    return identity < 0 ? C300X_MEDIA_GEOMETRY_UNKNOWN : identity % VARIANT_STATES;
}

enum c300x_media_geometry_state c300x_media_geometry_state(const char *path)
{
    char default_path[PATH_SIZE];
    return image_state(path ? path : media_path(default_path), O_NOFOLLOW);
}

enum c300x_media_geometry_state c300x_media_geometry_running_state(pid_t pid)
{
    char path[64];
    if (pid <= 0) return C300X_MEDIA_GEOMETRY_UNKNOWN;
    /* The kernel's link leads to the executable that runs, also when another
     * one has been laid over its name since. */
    snprintf(path, sizeof(path), "/proc/%ld/exe", (long)pid);
    return image_state(path, 0);
}

static void patch_words(unsigned char *data, int mode)
{
    unsigned char low = mode == C300X_MEDIA_GEOMETRY_LCD ? 0x32 : 0x0f;
    unsigned char high = mode == C300X_MEDIA_GEOMETRY_LCD ? 0x0e : 0x0d;
    unsigned char geometry_width_1[] = {low, 0x70 | high, 0xa0, 0xe3};
    unsigned char geometry_width_2[] = {low, 0x50 | high, 0xa0, 0xe3};
    const struct c300x_patch_write writes[] = {
        {0x14a24, geometry_width_1, sizeof(geometry_width_1)}, {0x14de4, geometry_width_2, sizeof(geometry_width_2)}
    };
    for (size_t i = 0; i < sizeof(writes) / sizeof(writes[0]); i++)
        memcpy(data + writes[i].offset, writes[i].data, writes[i].len);
}

int c300x_media_geometry_apply(int mode, const char **error)
{
    char path[PATH_SIZE], stock[PATH_SIZE], code[48] = "";
    const char *target = media_path(path);
    unsigned char *data;
    int identity, ok = 0;

    *error = "invalid_geometry";
    if (mode < 0 || mode >= VARIANT_STATES) return 0;
    *error = "geometry_target_invalid";
    data = malloc(IMAGE_SIZE);
    if (!data || !target || !c300x_overlay_stock_path(target, stock, sizeof(stock))
        || !read_image(stock, O_NOFOLLOW, data)
        || (identity = identify(data)) < 0 || identity % VARIANT_STATES != C300X_MEDIA_GEOMETRY_STOCK) goto done;
    if (mode) patch_words(data, mode);
    *error = "geometry_patch_hash_mismatch";
    if (identify(data) != identity + mode) goto done;
    ok = c300x_overlay_put(target, data, IMAGE_SIZE, code, sizeof(code));
    *error = ok ? "" : strcmp(code, "overlay_held") == 0 ? "overlay_held" : "geometry_write_failed";
done:
    free(data);
    return ok;
}
