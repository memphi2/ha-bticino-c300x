#ifndef C300X_DEVICE_PROFILE_H
#define C300X_DEVICE_PROFILE_H

#include "device_detect.h"

/* Keep model and firmware checks here and in device_profile.c, not in callers. */

/* The speaker path, the microphone path and the audio chip are the C300X's,
 * with its mixer controls, and the station is the one it says it is. The
 * C100X has another audio chip and no proven path. */
static inline int c300x_device_sound_path_writable(void)
{
    return c300x_device_model() == C300X_DEVICE_MODEL_C300X && c300x_device_identity_allows_writes();
}

/* Firmware 3.0.x: the device's software shares the sound card through
 * /etc/asound.conf ("default": dmix and dsnoop over hw:0,0), and whether the
 * card is in use shows only in who has its device nodes open (sound_idle.h). */
static inline int c300x_device_sound_card_shared(void)
{
    return c300x_device_display_kind() == C300X_DISPLAY_QT5_RCC;
}

/* The firmware's call audio can be switched between Speex and PCMU. Not on
 * the C100X: its device PCM runs at 16 kHz and rtppcmupay takes only 8 kHz. */
static inline int c300x_device_codec_switchable(void)
{
    return c300x_device_model() != C300X_DEVICE_MODEL_C100X;
}

/* The station has the answering machine and voice memos. */
static inline int c300x_device_answering_machine(void)
{
    return c300x_device_model() != C300X_DEVICE_MODEL_C100X;
}

/* The display pages come as the C100X display adapter, with its own
 * activation, presence route and update file. */
static inline int c300x_device_display_adapter(void)
{
    return c300x_device_model() == C300X_DEVICE_MODEL_C100X;
}

/* In module mode, on-demand views are dialed by module ID. */
static inline int c300x_device_module_view_dialing(void)
{
    return c300x_device_model() == C300X_DEVICE_MODEL_C100X;
}

/* How the station names itself: its model, and on the network. */
#define C300X_MDNS_SERVICE "_bticino-c300x-agent._tcp.local"
#define C100X_MDNS_SERVICE "_bticino-c100x-agent._tcp.local"
struct c300x_device_names {
    const char *model;
    const char *mdns_name;    /* the default instance name */
    const char *mdns_service; /* one service type per model, so HA tells them apart before setup */
    const char *mdns_model;   /* the TXT item */
};
const struct c300x_device_names *c300x_device_names(void);

/* What is proven for one firmware of one model. Another firmware has none. */
enum {
    C300X_STATION_CAMERA_CATALOG = 1 << 0, /* the layout of the camera catalog files */
    C300X_STATION_FLOOR_BELL_ZIA = 1 << 1, /* Zia DT: gpio-keys/ch_piano, key 6 on event2 */
    C300X_STATION_FLOOR_BELL_SHARK = 1 << 2, /* Shark DT: gpio-keys/floor_call, key 213 on event0/1 */
    C300X_STATION_PICTURE_ADV7180 = 1 << 3,
    C300X_STATION_PICTURE_EITHER = 1 << 4,
    C300X_STATION_PICTURE_TVP5150 = 1 << 5,
    C300X_STATION_STAR_KEY = 1 << 6,
    C300X_STATION_PANEL_64 = 1 << 7,
    C300X_STATION_PANEL_BY_REVISION = 1 << 8,
    C300X_STATION_LOCAL_ALPHA_PANEL = 1 << 9,
};
const char *c300x_wlan_profile(struct c300x_device_profile device, const char *firmware);
/* By the names, for a caller that was given them; 0 for a pair not listed. */
unsigned c300x_station_features(const char *model, const char *firmware);
/* For the station the agent runs on. */
unsigned c300x_device_firmware_features(const char *firmware);
/* "1.7.x" for any 1.7 firmware of the listed families, else "unknown". */
const char *c300x_device_firmware_family(const char *firmware);

static inline int c300x_device_local_alpha_panel(void)
{
    struct c300x_device_profile p = c300x_device_profile();
    char fw[32];
    if (p.model_check != C300X_MODEL_CHECK_OK || p.display != C300X_DISPLAY_QT5_RCC) return 0;
    c300x_device_declared_firmware(fw, sizeof(fw));
    return (c300x_device_firmware_features(fw) & C300X_STATION_LOCAL_ALPHA_PANEL) != 0;
}

#endif
