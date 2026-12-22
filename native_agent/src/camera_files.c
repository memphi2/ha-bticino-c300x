#include "camera_files.h"

#include "c300x_agent.h"
#include "camera_crop.h"
#include "device_file.h"
#include "overlay.h"

#include <stdlib.h>
#include <string.h>

const char *c300x_camera_settings_path(void)
{
    const char *path = getenv("C300X_CAMERA_QUALITY_FILE");
    return path != NULL && path[0] != '\0' ? path : "/home/bticino/cfg/bt_answering_machine";
}

const char *c300x_camera_crop_path(void)
{
    const char *path = getenv("C300X_CAMERA_CROP_FILE");
    return path != NULL && path[0] != '\0' ? path : "/home/bticino/cfg/stack_open.xml";
}

char *c300x_camera_file_text(const char *path)
{
    char *data = NULL;
    size_t len = 0;

    if (!c300x_device_file_read(path, &data, &len, NULL)) {
        return NULL;
    }
    if (strlen(data) != len) {
        free(data);
        return NULL;
    }
    return data;
}

int c300x_camera_files_read(int low, const char *settings_path, const char *crop_path,
    struct c300x_camera_values *values)
{
    char *data;
    int ok;

    memset(values, 0, sizeof(*values));
    if ((data = c300x_camera_file_text(settings_path)) == NULL) {
        return 0;
    }
    ok = c300x_camera_settings_parse(data, low, values);
    free(data);
    if (!ok || low) {
        return ok;
    }
    if ((data = c300x_camera_file_text(crop_path)) == NULL) {
        return 0;
    }
    ok = c300x_camera_crop_parse(data, values->crop);
    free(data);
    return ok;
}

int c300x_camera_file_put(const char *path, const char *text, const char **error)
{
    char code[48] = "";

    if (c300x_overlay_put(path, text, strlen(text), code, sizeof(code))) {
        return 1;
    }
    *error = strcmp(code, "overlay_held") == 0 ? "overlay_held" : "write_failed";
    return 0;
}

int c300x_camera_files_write(int low, const struct c300x_camera_values *now,
    const struct c300x_camera_values *target, const char *settings_path, const char *crop_path,
    const char **error)
{
    char *settings = NULL, *crop = NULL, *text;
    int ok = 1;

    *error = "read_failed";
    if (now->bitrate_kbps != target->bitrate_kbps || now->fps != target->fps
        || now->width != target->width || now->height != target->height) {
        text = c300x_camera_file_text(settings_path);
        settings = text != NULL ? c300x_camera_settings_with(text, low, target) : NULL;
        ok = settings != NULL;
    }
    if (ok && !low && memcmp(now->crop, target->crop, sizeof(now->crop)) != 0) {
        text = c300x_camera_file_text(crop_path);
        crop = text != NULL ? c300x_camera_crop_with(text, target->crop) : NULL;
        ok = crop != NULL;
    }
    ok = ok && (settings == NULL || c300x_camera_file_put(settings_path, settings, error))
        && (crop == NULL || c300x_camera_file_put(crop_path, crop, error));
    free(settings);
    free(crop);
    return ok;
}
