#include "overlay_store.h"

#include "device_file.h"
#include "file_io.h"
#include "overlay_mount.h"

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/file.h>
#include <unistd.h>

int c300x_overlay_store_remove(const char *path)
{
    return unlink(path) == 0 ? c300x_device_file_sync_parents(path) : errno == ENOENT;
}

static const char *agent_dir(void)
{
    const char *agent = getenv("C300X_AGENT_DIR");
    return agent != NULL && agent[0] != '\0' ? agent : "/home/bticino/cfg/extra/c300x-native-agent";
}

int c300x_overlay_store_path(const char *name, char *out, size_t out_len)
{
    const char *store = getenv("C300X_OVERLAY_STORE");
    int written;

    if (store != NULL && store[0] != '\0') {
        written = snprintf(out, out_len, "%s/%s", store, name);
    } else {
        written = snprintf(out, out_len, "%s/overlay/%s", agent_dir(), name);
    }
    return written > 0 && (size_t)written < out_len;
}

int c300x_overlay_agent_path(const char *name, char *out, size_t out_len)
{
    int written = snprintf(out, out_len, "%s/%s", agent_dir(), name);

    return written > 0 && (size_t)written < out_len;
}

int c300x_overlay_own_path(const char *name, char *out, size_t out_len)
{
    const char *source = getenv("C300X_QML_SOURCE_DIR");
    int written = source != NULL && source[0] != '\0' ? snprintf(out, out_len, "%s/%s", source, name)
        : snprintf(out, out_len, "%s/qml/%s", agent_dir(), name);

    return written > 0 && (size_t)written < out_len;
}

int c300x_overlay_image_path(const char *target, char *out, size_t out_len)
{
    char key[96], name[112];

    if (!c300x_overlay_key(target, key, sizeof(key))) {
        return 0;
    }
    snprintf(name, sizeof(name), "%s" C300X_OVERLAY_SUFFIX, key);
    return c300x_overlay_store_path(name, out, out_len);
}

/* One change at a time, across the agent and the scripts' calls. */
int c300x_overlay_lock(void)
{
    char path[C300X_OVERLAY_PATH];
    int fd;

    if (!mkdir_p(c300x_overlay_run_dir(), 0755)
        || snprintf(path, sizeof(path), "%s/lock", c300x_overlay_run_dir()) >= (int)sizeof(path)
        || (fd = open(path, O_RDWR | O_CREAT | O_CLOEXEC, 0600)) < 0) {
        return -1;
    }
    if (flock(fd, LOCK_EX) != 0) {
        close(fd);
        return -1;
    }
    return fd;
}

int c300x_overlay_store_save(const struct c300x_overlay_image *image)
{
    char path[C300X_OVERLAY_PATH], fresh[C300X_OVERLAY_PATH + 8];

    if (!c300x_overlay_image_path(image->target, path, sizeof(path)) || !mkdir_parent(path, 0755)) {
        return 0;
    }
    snprintf(fresh, sizeof(fresh), "%s.new", path);
    if (!c300x_overlay_image_save(fresh, image) || rename(fresh, path) != 0) {
        (void)unlink(fresh);
        return 0;
    }
    return c300x_device_file_sync_parents(path);
}
