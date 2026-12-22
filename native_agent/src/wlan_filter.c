#define _LARGEFILE64_SOURCE
#include "wlan_filter.h"
#include "file_stat.h"
#include "agent_update.h"
#include "device_profile.h"
#include "http_util.h"
#include "json_util.h"
#include "media_base64.h"
#include "sha256.h"

#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/utsname.h>
#include <unistd.h>

#define FILTER_SYS "/sys/module/station_llc"
#define FILTER_MAX 6144

struct target {
    const char *profile, *release, *config_hash, *module_hash;
    size_t size;
};

static const struct target targets[] = {
    {"c300x-1.7.19", "4.9.11+imx+g30477ab",
     "4cf423b74fc74f75454744cf526cfa3fb8f9bf82a8d7573b33a1ac5d521b82c5",
     "bd4612feb4b98d74d808a7d1558e21eda10f07bf52e6424023e9312df6076df2", 5480},
    {"c300x-2.0.2", "4.9.11-1.0.0+g7270f59",
     "d939b5b0cfde7786ae4a730438a225ea383a36ee6c5d09ed8f0f9a63ae34afb9",
     "6ab4c08fa43671bacf636aab91d28aa1cac9b87173ee908138184521120cb06f", 5484},
    {"c100x-1.5.8", "4.9.11+imx+",
     "57f3b489e20d67aa4e29ed522e657295e1a9f9fe02c7e8d06aca68f9e6ed59ab",
     "d6cdb7295ae214f4d2b738ec360ddcfb2c080c3bfb75bc4cd67b240e6db87aa4", 5736},
};

static const struct target *match(struct c300x_device_profile device, const char *firmware,
                                  const char *release, const char *digest)
{
    const char *profile = c300x_wlan_profile(device, firmware);
    if (!profile) return NULL;
    for (size_t i = 0; i < sizeof(targets) / sizeof(*targets); ++i) {
        const struct target *t = &targets[i];
        if (!strcmp(t->profile, profile) &&
            !strcmp(t->release, release) && !strcmp(t->config_hash, digest)) return t;
    }
    return NULL;
}

static const struct target *current_target(void)
{
    struct utsname kernel;
    char firmware[64], digest[65];
    if (uname(&kernel) || strncmp(kernel.release, "4.9.11", 6) ||
        !c300x_sha256_file_hex("/proc/config.gz", digest, sizeof(digest))) return NULL;
    c300x_device_declared_firmware(firmware, sizeof(firmware));
    return match(c300x_device_profile(), firmware, kernel.release, digest);
}

static int module_path(const struct c300x_config *config, char *out, size_t size)
{
    char base[C300X_MAX_PATH_LEN];
    if (!agent_base_dir(config, base, sizeof(base))) return 0;
    int n = snprintf(out, size, "%s/station_llc.ko", base);
    return n > 0 && (size_t)n < size;
}

static int attached(void)
{
    FILE *f = fopen(FILTER_SYS "/parameters/attached", "r");
    if (!f) return 0;
    int yes = fgetc(f) == 'Y';
    fclose(f);
    return yes;
}

static int owned;

static int unload(void)
{
    if (!owned) return 1;
    if (syscall(SYS_delete_module, "station_llc", O_NONBLOCK) && errno != ENOENT) return 0;
    owned = 0;
    return 1;
}

static int verified(const struct target *t, const unsigned char *data)
{
    char digest[65];
    return t && t->size <= FILTER_MAX &&
        c300x_sha256_bytes_hex(data, t->size, digest, sizeof(digest)) &&
        !strcmp(digest, t->module_hash);
}

/* Check exactly the memory passed to the kernel. Never force module loading. */
static int activate(const struct target *t, const unsigned char *data)
{
    if (!verified(t, data)) return 0;
    if (!owned && syscall(SYS_init_module, data, t->size, "")) {
        /* Still loaded by an agent that was killed: replaced, so that this one owns it. */
        if (errno != EEXIST || syscall(SYS_delete_module, "station_llc", O_NONBLOCK) ||
            syscall(SYS_init_module, data, t->size, "")) return 0;
    }
    owned = 1;
    return 1;
}

void c300x_wlan_filter_start(const struct c300x_config *config)
{
    char path[C300X_MAX_PATH_LEN];
    if (!module_path(config, path, sizeof(path))) return;
    int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0) return;
    c300x_file_stat st;
    const struct target *t = current_target();
    unsigned char *data = malloc(FILTER_MAX);
    if (data && t && !c300x_fd_stat(fd, &st) && S_ISREG(st.st_mode) &&
        st.st_size == (off_t)t->size && read(fd, data, t->size) == (ssize_t)t->size) {
        (void)activate(t, data);
    }
    free(data);
    close(fd);
}

void c300x_wlan_filter_stop(void)
{
    (void)unload();
}

struct upload {
    char text[6144];
    unsigned char compressed[4608], data[FILTER_MAX];
};

static int decode(const struct target *t, const char *body, struct upload *upload)
{
    size_t n = 0;
    c300x_json_string_field(body, "module", upload->text, sizeof(upload->text));
    if (!c300x_media_base64_decode(C300X_BASE64_WHOLE, upload->text, upload->compressed,
                                  sizeof(upload->compressed), &n)) return 0;
    void *lib = dlopen("libz.so.1", RTLD_LOCAL | RTLD_NOW);
    if (!lib) return 0;
    int (*unpack)(unsigned char *, unsigned long *, const unsigned char *, unsigned long);
    void *symbol = dlsym(lib, "uncompress");
    memcpy(&unpack, &symbol, sizeof(unpack));
    unsigned long len = sizeof(upload->data);
    int ok = unpack && !unpack(upload->data, &len, upload->compressed, n) && len == t->size;
    dlclose(lib);
    return ok;
}

static int install(const struct target *t, const char *path, const char *body)
{
    struct upload *upload = calloc(1, sizeof(*upload));
    int was_owned = owned;
    int ok = upload && decode(t, body, upload) && activate(t, upload->data) && attached();
    if (ok && !was_owned) {
        char tmp[C300X_MAX_PATH_LEN + 16];
        snprintf(tmp, sizeof(tmp), "%s.XXXXXX", path);
        int fd = mkstemp(tmp);
        ok = fd >= 0;
        if (ok) {
            ok = write(fd, upload->data, t->size) == (ssize_t)t->size && !fsync(fd);
            if (close(fd) || !ok || rename(tmp, path)) {
                unlink(tmp);
                ok = 0;
            }
        }
    }
    if (!ok && !was_owned) (void)unload();
    free(upload);
    return ok;
}

int c300x_http_wlan_filter(struct c300x_http_maintenance *owner, int fd,
    const struct c300x_config *config, const struct request *request)
{
    if (strcmp(request->path, "/api/v1/maintenance/wlan-filter")) return 0;
    int post = !strcmp(request->method, "POST");
    if (!post && strcmp(request->method, "GET")) return 0;
    if (!maintenance_authorized(config, request)) {
        c300x_http_send_json(fd, 403, "Forbidden", "{\"ok\":false,\"error\":\"maintenance_unauthorized\"}\n");
        return 1;
    }
    char path[C300X_MAX_PATH_LEN];
    if (!module_path(config, path, sizeof(path))) {
        c300x_http_send_json(fd, 409, "Conflict", "{\"ok\":false,\"error\":\"not_supported\"}\n");
        return 1;
    }
    const struct target *t = current_target();
    if (post) {
        int wanted;
        if (!confirm_matches(request, "set_wlan_filter") ||
            !c300x_json_bool_field(request->body, "enabled", &wanted)) {
            c300x_http_send_json(fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_request\"}\n");
            return 1;
        }
        if (c300x_http_maintenance_busy(owner)) {
            c300x_http_send_json(fd, 409, "Conflict", "{\"ok\":false,\"error\":\"maintenance_busy\"}\n");
            return 1;
        }
        if (wanted && !t) {
            c300x_http_send_json(fd, 409, "Conflict", "{\"ok\":false,\"error\":\"not_supported\"}\n");
            return 1;
        }
        if (wanted ? !install(t, path, request->body) :
            (!unload() || (unlink(path) && errno != ENOENT))) {
            c300x_http_send_json(fd, 409, "Conflict", "{\"ok\":false,\"error\":\"not_applied\"}\n");
            return 1;
        }
        owner->record_write(owner->write_context, "wlan_filter", "set_wlan_filter");
    }
    int enabled = !access(path, F_OK);
    int active = owned && attached();
    char body[256];
    snprintf(body, sizeof(body), "{\"ok\":true,\"supported\":%s,\"enabled\":%s,\"active\":%s,"
             "\"profile\":\"%s\",\"reason\":\"%s\"}\n",
             t ? "true" : "false", enabled ? "true" : "false", active ? "true" : "false",
             t ? t->profile : "", !t ? "not_supported" : active ? "active" : enabled ? "not_applied" : "off");
    c300x_http_send_json(fd, 200, "OK", body);
    return 1;
}
