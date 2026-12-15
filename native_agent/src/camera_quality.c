#include "camera_quality.h"

#include "c300x_agent.h"
#include "camera_files.h"
#include "camera_running.h"
#include "camera_update.h"
#include "camera_update_lock.h"
#include "device_detect.h"
#include "device_file.h"
#include "media_geometry_patch.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

/* What the device started with; zero while not known. */
static struct c300x_camera_values running[2];

/* C300X 3.0.x and the C100X send only the low stream. */
static int low_stream(void)
{
    return c300x_device_camera_resolution_fixed();
}

static void load_running(int secondary)
{
    c300x_camera_running_load(secondary, secondary || low_stream(), c300x_camera_settings_path(),
        c300x_camera_crop_path(), &running[secondary]);
}

/* The values in the file when the device started. An agent that restarts
 * without the device finds them in a note that names the boot. */
void c300x_camera_quality_note_running(void)
{
    load_running(0);
    if (c300x_device_camera_has_dual_quality()) load_running(1);
}

/* Describe verified saved values. Process observation may be unknown, but does
 * not invalidate a configuration transaction that has already committed. */
static void describe_values(struct c300x_camera_quality *quality, int geometry)
{
    quality->geometry_supported = geometry != C300X_MEDIA_GEOMETRY_UNKNOWN;
    quality->geometry_mode = geometry > 0 ? geometry : C300X_MEDIA_GEOMETRY_STOCK;
    int running_geometry;
    quality->restart_required = c300x_camera_running_read(quality->secondary, quality->low,
        &running[quality->secondary], &quality->saved,
        geometry, &quality->running, &running_geometry);
    c300x_camera_quality_size_name(quality->low, &quality->running, quality->running_size,
        sizeof(quality->running_size));
    quality->supported = 1;
    c300x_camera_quality_size_name(quality->low, &quality->saved, quality->size, sizeof(quality->size));
    if (quality->geometry_mode)
        snprintf(quality->size, sizeof(quality->size), "%dx%d",
            geometry == C300X_MEDIA_GEOMETRY_LCD ? 800 : 960, quality->saved.crop[3]);
    if (!quality->low && quality->running.bitrate_kbps > 0 && running_geometry > 0)
        snprintf(quality->running_size, sizeof(quality->running_size), "%dx%d",
            running_geometry == C300X_MEDIA_GEOMETRY_LCD ? 800 : 960, quality->running.crop[3]);
    else if (quality->geometry_supported && running_geometry == C300X_MEDIA_GEOMETRY_UNKNOWN)
        quality->running_size[0] = '\0';
}

static int camera_quality_read(struct c300x_camera_quality *quality, int secondary)
{
    memset(quality, 0, sizeof(*quality));
    quality->secondary = secondary != 0;
    quality->low = secondary || low_stream();
    if (secondary && !c300x_device_camera_has_dual_quality()) return 0;
    int geometry = quality->low ? C300X_MEDIA_GEOMETRY_UNKNOWN : c300x_media_geometry_state(NULL);
    if (!c300x_camera_files_read(quality->low, c300x_camera_settings_path(),
            c300x_camera_crop_path(), &quality->saved)) {
        return 0;
    }
    describe_values(quality, geometry);
    return 1;
}

int c300x_camera_quality_status(struct c300x_camera_quality *quality, int video_enabled, int secondary)
{
    if (camera_quality_read(quality, secondary) && video_enabled) {
        return 1;
    }
    int low = quality->low; /* the stream stays named */
    memset(quality, 0, sizeof(*quality));
    quality->low = low;
    quality->secondary = secondary;
    return 0;
}

/* Writes the values, keeping everything else of the files, and reads them back. */
static int write_values(struct c300x_camera_quality *quality, const struct c300x_camera_values *values,
    int geometry, const char **error)
{
    struct c300x_camera_values now = quality->saved;
    int ro_failed = 0;

    if (!c300x_camera_update(quality->low, &now, values, quality->geometry_mode, geometry,
            c300x_camera_settings_path(), c300x_camera_crop_path(), &ro_failed, error)) {
        return 0;
    }
    quality->saved = *values;
    describe_values(quality, quality->geometry_supported ? geometry : C300X_MEDIA_GEOMETRY_UNKNOWN);
    quality->changed = 1;
    quality->remount_ro_failed = ro_failed;
    return 1;
}

static int in_range(int value, int saved, int minimum, int maximum)
{
    /* A value the file already has may stay, even outside the range. */
    return value == saved || (value >= minimum && value <= maximum);
}

static int camera_quality_apply_locked(struct c300x_camera_quality *quality, int bitrate_kbps, int fps,
    const char *size, const char **error)
{
    struct c300x_camera_values target;
    const struct c300x_camera_limits *limits;

    *error = "unsupported";
    if (!camera_quality_read(quality, quality->secondary)) {
        return 0;
    }
    limits = c300x_camera_quality_limits(quality->low);
    target = quality->saved;
    target.bitrate_kbps = bitrate_kbps;
    target.fps = fps;
    int geometry = quality->geometry_mode;
    if (size != NULL) {
        geometry = strcmp(size, "800x480") == 0 ? C300X_MEDIA_GEOMETRY_LCD
            : strcmp(size, "960x576") == 0 ? C300X_MEDIA_GEOMETRY_PATCHED : C300X_MEDIA_GEOMETRY_STOCK;
    }
    /* The size the file gives already stays as it is written there. */
    *error = "invalid_size";
    if (geometry && (!quality->geometry_supported || quality->low)) return 0;
    if (size != NULL && strcmp(size, quality->size) != 0
        && (!c300x_camera_quality_size_offered(quality, size)
            || !c300x_camera_quality_size_values(quality->low, size, &target))) {
        return 0;
    }
    const char *crop_size = geometry == C300X_MEDIA_GEOMETRY_LCD ? "800x480" : "960x576";
    if (geometry && !c300x_camera_quality_size_values(0, crop_size, &target)) return 0;
    *error = "out_of_range";
    if (!in_range(bitrate_kbps, quality->saved.bitrate_kbps, limits->bitrate_min, limits->bitrate_max)
        || !in_range(fps, quality->saved.fps, limits->fps_min, limits->fps_max)) {
        return 0;
    }
    if (memcmp(&target, &quality->saved, sizeof(target)) == 0 && geometry == quality->geometry_mode) {
        return 1;
    }
    /* Unreadable when the agent started: before its first change the file
     * holds what the device read, as the agent assumes at its start. */
    if (running[quality->secondary].bitrate_kbps <= 0) {
        load_running(quality->secondary);
    }
    if (!c300x_camera_running_prepare(quality->secondary, &running[quality->secondary], error)) return 0;
    return write_values(quality, &target, geometry, error);
}

int c300x_camera_quality_apply(struct c300x_camera_quality *quality, int bitrate_kbps, int fps,
    const char *size, const char **error)
{
    int fd = c300x_camera_update_lock_acquire(error);
    if (fd < 0) return 0;
    int ok = camera_quality_apply_locked(quality, bitrate_kbps, fps, size, error);
    close(fd);
    return ok;
}
