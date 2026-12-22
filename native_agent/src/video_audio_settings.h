#ifndef C300X_VIDEO_AUDIO_SETTINGS_H
#define C300X_VIDEO_AUDIO_SETTINGS_H

#include <stdbool.h>

/* {"door_level_db": 0|3|6|9|12, "fine_gain_db": -10..10,
 *  "hum_filter": "off"|"mild"|"strong"}, the numbers whole, all required. */
bool c300x_parse_audio_level_request(const char *body, int *door_level_db, int *fine_gain_db, int *hum_filter);
/* The optional "hum_notch": {"step_mhz": 12000..26000, "top_hz": 100..800},
 * whole numbers; absent or null gives step 0 (no notches). */
bool c300x_parse_hum_notch_request(const char *body, int *step_mhz, int *top_hz);
bool c300x_try_handle_doorbell_video_audio_settings_route(
    int client_fd,
    const char *method,
    const char *path,
    const char *request_body
);

#endif
