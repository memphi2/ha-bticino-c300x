#ifndef C300X_VIDEO_RTSP_H
#define C300X_VIDEO_RTSP_H

#include <poll.h>
#include <stddef.h>

#include "c300x_agent.h"
#include "media_unit.h"

#define C300X_VIDEO_MAX_POLL_FDS 10
#define C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS 3
#define C300X_TALKBACK_RTP_PORT 40004
#define C300X_TALKBACK_RTP_PAYLOAD_TYPE 97
#define C300X_RTSP_AUDIO_CODEC "PCMU/8000"
#define C300X_TALKBACK_CODEC "speex/8000"
#define C300X_HOME_CALL_MAX_DURATION_SECONDS 3600

struct c300x_video_status {
    unsigned long picture_session;
    int enabled;
    int running;
    int call_active;
    int clients;
    int max_clients;
    int unit_view_clients; /* Clients of a fixed unit or camera path among clients. */
    int ring_preview_clients; /* Clients of the ring's entrance preview path among clients: the answer retires them. */
    int view_running; /* A view runs that a connection could join; view says what it dials. */
    int view_fixed; /* A fixed path owns that view. */
    int view_station_joins; /* A station-path start joins that fixed view rather than ending it. */
    struct c300x_media_view view;
    int media_starting;
    int stream_audio;
    int talkback_running;
    int device_codec_known;
    int device_codec_pcmu;
    int bridge_running;
    int bridge_media_active;
    int bridge_stop_in_progress;
    int bridge_open_fds;
    int bridge_active_threads;
    int external_media_active;
    int ring_receiver_running;
    int ring_registered;
    int ring_call_active;
    int ring_audio_only; /* The ring's INVITE has no video: a unit without a camera. */
    int ring_media_active;
    int ring_audio_active;
    int ring_answer_requested;
    int ring_answered;
    int ring_hangup_requested;
    int home_call_running;
    int home_call_active;
    int home_call_answered;
    int home_call_rtp_proxy;
    int home_call_target_audio_port;
    char media_owner[32];
    char source_id[C300X_MEDIA_TARGET_LEN];
    char external_owner[32];
    char last_block_reason[64];
    unsigned long long bt_media_start_attempts;
    unsigned long long bt_media_stop_attempts;
    unsigned long long rtp_packets;
    unsigned long long home_call_rtp_packets;
    unsigned long long home_call_rtcp_packets;
    unsigned long long rtsp_options_requests;
    unsigned long long rtsp_describe_requests;
    unsigned long long rtsp_setup_requests;
    unsigned long long rtsp_play_requests;
    unsigned long long rtsp_teardown_requests;
    unsigned long long rtsp_rejected_clients;
    unsigned long long rtsp_rejected_describes;
    unsigned long long rtsp_play_failures;
    char last_rtp_at[40];
    char last_media_started_at[40];
    char last_error[128];
    char last_error_at[40];
    char last_rtsp_method[16];
    char last_rtsp_reject_reason[64];
};

struct c300x_video;

typedef void (*c300x_video_event_callback)(
    void *user_data,
    const char *event_type,
    const char *data_json,
    int ttl_seconds
);

struct c300x_video *c300x_video_create(
    const struct c300x_config *config,
    char *error,
    size_t error_len
);
void c300x_video_destroy(struct c300x_video *video);
void c300x_video_set_ring_receiver_enabled(struct c300x_video *video, int enabled);
/* devaddr: the outdoor unit to show (a=DEVADDR), NULL or "" for the
 * configured default unit; a view of another unit ends first. */
/* 0 refused, 1 started or kept, 2 after ending another unit's view. */
int c300x_video_activate(struct c300x_video *video, int include_audio, const char *devaddr);
void c300x_video_stop(struct c300x_video *video);
int c300x_video_doorbell_call_answer(struct c300x_video *video);
/* Ends the agent's ring leg; without one it stops nothing, an on-demand view neither. */
void c300x_video_doorbell_call_hangup(struct c300x_video *video);
int c300x_video_home_call_start(struct c300x_video *video, int duration_seconds);
void c300x_video_home_call_stop(struct c300x_video *video);
int c300x_video_pollfds(struct c300x_video *video, struct pollfd *fds, int max_fds);
void c300x_video_handle_pollfds(struct c300x_video *video, struct pollfd *fds, int count);
int c300x_video_poll_timeout_ms(const struct c300x_video *video);
void c300x_video_status(struct c300x_video *video, struct c300x_video_status *status);
void c300x_video_set_event_callback(
    struct c300x_video *video,
    c300x_video_event_callback callback,
    void *user_data
);
void c300x_video_dispatch_event(
    struct c300x_video *video,
    const char *event_type,
    const char *data_json,
    int ttl_seconds
);
/* The data of the agent's own doorbell.view_requested and
 * doorbell.media.closed: the media they are of, its ring leg or its
 * on-demand view. The call hub reads it and sends {} on. */
#define C300X_VIDEO_EVENT_RING "{\"media\":\"ring\"}"
#define C300X_VIDEO_EVENT_VIEW "{\"media\":\"view\"}"
/* A view started or ended, of the station path or a fixed path. Its data
 * is the view as status names it when the event goes out. */
#define C300X_VIEW_CHANGED_EVENT "video.view_changed"
void c300x_video_bridge_client_connected(struct c300x_video *video);
void c300x_video_bridge_client_disconnected(struct c300x_video *video);
void c300x_video_bridge_media_starting(struct c300x_video *video);
void c300x_video_bridge_media_started(struct c300x_video *video, int include_audio);
void c300x_video_bridge_ring_media_started(struct c300x_video *video, int include_audio);
void c300x_video_bridge_media_stopped(struct c300x_video *video);
void c300x_video_bridge_rtp_packet(struct c300x_video *video);
void c300x_video_bridge_set_error(struct c300x_video *video, const char *message);
int c300x_video_should_dispatch_event(struct c300x_video *video, const char *event_type);
void c300x_video_note_event(struct c300x_video *video, const char *event_type, int ttl_seconds);
int c300x_video_consume_media_closed_event(struct c300x_video *video);
/* Refuses (and reports why) an on-demand start the station cannot take now:
 * external media, or a recent 486 Busy without a bus call end since. A
 * station-path start is also refused (view_unit_retry_wait) for 65 s after
 * the outdoor unit it would dial did not answer; a fixed path's start and a
 * start for another target, also the station path's fallback, are not. */
int c300x_video_refuse_ondemand_start(struct c300x_video *video);
int c300x_video_refuse_fixed_start(struct c300x_video *video);
/* The unit of target (an address or a camera key) did not answer a
 * station-path start's view request: the guard holds that target back, and
 * the station path may fall back to another unit (station_view_unit.h). */
void c300x_video_bridge_unit_no_answer(struct c300x_video *video, const char *target);
void c300x_video_bridge_station_busy(struct c300x_video *video);
/* Every bus call end frame, also one filtered as a start transition: the
 * station is free, and a 486 to an INVITE sent before it is stale. */
void c300x_video_note_bus_call_end(struct c300x_video *video);
int c300x_video_ignore_transient_media_closed(struct c300x_video *video);
int c300x_video_ignore_transient_view_requested(struct c300x_video *video);

#endif
