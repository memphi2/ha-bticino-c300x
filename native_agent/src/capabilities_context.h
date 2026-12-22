#ifndef C300X_CAPABILITIES_CONTEXT_H
#define C300X_CAPABILITIES_CONTEXT_H

/* The runtime snapshot the capabilities answer is written from. */
struct c300x_capabilities_context {
    const char *device_id;
    const char *device_model;
    const char *display_kind;
    /* ok, unread or mismatch: c300x_device_model_check_name(). */
    const char *model_check;
    const char *board;
    const char *article;
    const char *device_firmware;
    const char *bundle_hash;
    /* "" without one: c300x_stair_light_address(). */
    const char *stair_light_address;
    int maintenance_supported;
    int memo_led_present;
    int floor_bell;
    int star_key;
    int ipv6_firewall_hook;
    int picture_supported;
    int activations_count;
    int device_codec_pcmu;
    int camera_resolution_fixed;
    int camera_quality_dual;
    /* Doorbell calls on High: c300x_local_high_supported(). */
    int video_resolution_ring;
    /* Key beep, alerts, bridge, ringer mute: c300x_device_display_features(). */
    int display_features;
    int announcements_supported;
    int mic_capture;
    int https_callbacks;
    int https_callbacks_enabled;
    int ringer_min_volume;
    int ringer_max_volume;
    int ringer_volume_step;
    /* Patches of an earlier agent wait for a start of the station. */
    int takeover_pending;
    /* More members, each after a comma; NULL for none. */
    const char *c100x;
};

#endif
