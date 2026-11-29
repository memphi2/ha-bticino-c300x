#ifndef C300X_CAMERA_QUALITY_H
#define C300X_CAMERA_QUALITY_H

#include "camera_settings.h"

#include <stddef.h>

/*
 * Bit rate, frame rate and size of the selected camera stream. The primary
 * stream is High on older C300X firmware, Low on Low-only devices.
 * The device keeps both sets of keys in the [Answering Machine]
 * section of its bt_answering_machine settings file, on the read-only root
 * file system, and reads them only when it starts. A change is written there
 * the way the audio codec switch writes its files (one backup of the
 * original on the data partition, an atomic write, the root writable only
 * around it, the result read back) and takes effect with a device restart.
 */

#define C300X_CAMERA_SIZE_LEN 16

/* The values offered for a stream. */
struct c300x_camera_limits {
    int bitrate_min; /* kbit/s */
    int bitrate_max;
    int fps_min;
    int fps_max;
};

struct c300x_camera_quality {
    int supported; /* the file has each value exactly once */
    int low;       /* the selected stream is Low */
    int secondary; /* separately selectable Low on dual-stream firmware */
    struct c300x_camera_values saved;   /* in the file */
    struct c300x_camera_values running; /* what the device started with; 0 if unknown */
    char size[C300X_CAMERA_SIZE_LEN];   /* the stream size the saved values give */
    char running_size[C300X_CAMERA_SIZE_LEN];
    int restart_required; /* the file differs from what the device runs */
    int changed;          /* the last apply wrote the file */
    int remount_ro_failed;
    int geometry_supported; /* exact verified media executable, High stream only */
    int geometry_enabled;
};

/* Called once when the agent starts. */
void c300x_camera_quality_note_running(void);
/* Fills the selected stream's status and returns whether it can be edited. */
int c300x_camera_quality_status(struct c300x_camera_quality *quality, int video_enabled, int secondary);
/* Writes the values when they are in range; size NULL keeps the size.
 * error names the failed step. */
int c300x_camera_quality_apply(struct c300x_camera_quality *quality, int bitrate_kbps, int fps,
    const char *size, const char **error);
/* Puts back the values of the original file, when one was backed up. A file
 * that lost them meanwhile is left alone. */
int c300x_camera_quality_remove_patches(const char **error);

/* camera_sizes.c: the limits and sizes offered. */
const struct c300x_camera_limits *c300x_camera_quality_limits(int low);
/* The name of the offered size at index; NULL past the last. */
const char *c300x_camera_quality_size_at(int low, size_t index);
int c300x_camera_quality_size_offered(const struct c300x_camera_quality *quality, const char *name);
void c300x_camera_quality_size_name(int low, const struct c300x_camera_values *values,
    char *out, size_t out_len);
/* Sets width and height for an offered size; 0 for any other name. */
int c300x_camera_quality_size_values(int low, const char *name, struct c300x_camera_values *values);
/* camera_quality_body.c: the JSON answer. */
void c300x_camera_quality_body(const struct c300x_camera_quality *quality, int rebooting,
    char *body, size_t body_len);
/* Sends that answer; context is the quality. */
void c300x_camera_quality_reply(int fd, int rebooting, void *context);
int c300x_camera_quality_refuse(int fd, int status, const char *reason, const char *error);
int c300x_camera_quality_error(int fd, const char *error);

#endif
