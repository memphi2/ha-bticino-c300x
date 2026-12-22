#ifndef C300X_MEDIA_BRIDGE_STATE_H
#define C300X_MEDIA_BRIDGE_STATE_H

#include <pthread.h>
#include "call_table.h"
#include "media_audio_out.h"
#include "media_rtsp_clients.h"
#include "media_unit.h"
#include "media_sip.h"
#include "media_session_guard.h"

#define MEDIA_INSTANCE_UUID_LEN 37
#define RTSP_AUDIO_FRAME_SAMPLES 160
#define RTSP_BACKCHANNEL_FRAME_SAMPLES RTSP_AUDIO_FRAME_SAMPLES
/* Home Assistant's talk audio arrives as 128 ms packets about every 128 ms,
 * about 6.4 frames at once and up to some 30 ms late; the oldest frame goes when
 * a burst finds the queue full. */
#define RTSP_BACKCHANNEL_TALKBACK_QUEUE_FRAMES 12
#define RTSP_BACKCHANNEL_TALKBACK_PAYLOAD_MAX 256

typedef struct {
    unsigned char payload[RTSP_BACKCHANNEL_TALKBACK_PAYLOAD_MAX];
    size_t payload_len;
} talkback_queue_frame_t;

typedef struct {
    pthread_mutex_t mutex;
    pthread_cond_t ready_cond;
    pthread_t server_thread;
    pthread_t relay_thread;
    pthread_t sip_thread;
    pthread_t ondemand_media_thread;
    pthread_t talkback_thread;
    pthread_t ring_thread;
    pthread_t home_call_thread;
    int rtsp_client_threads;
    /* All sockets, including clients awaiting authentication or closing after TEARDOWN. */
    int rtsp_connection_fds[RTSP_CONNECTION_LIMIT]; /* fd + 1; zero means unused. */
    /* Accept time while unauthenticated, 0 once authenticated, -1 once evicted. */
    long long rtsp_connection_since[RTSP_CONNECTION_LIMIT];
    bool running;
    bool startup_done;
    bool startup_ok;
    bool relay_started;
    bool sip_monitor_started;
    bool sip_monitor_joinable;
    bool ondemand_media_started;
    bool ondemand_media_joinable;
    bool talkback_started;
    bool ring_started;
    bool home_call_started;
    bool home_call_joinable;
    bool home_call_joining;
    bool ring_registered;
    bool relay_stop;
    /* The station ended the live view during a ring: the ring's end closes its viewers. */
    bool view_ended_in_ring;
    bool sip_stop;
    bool ondemand_media_stop;
    bool talkback_stop;
    bool talkback_joining;
    bool ring_stop;
    bool home_call_stop;
    bool home_call_send_bye;
    bool ring_call_active;
    bool ring_media_active;
    struct c300x_scoped_snapshot *ring_high_snapshot;
    char ring_high_call_id[C300X_CALL_ID_LEN];
    unsigned int ring_high_press;
    bool ring_high_snapshot_revoked;
    /* What the running ring's media chose: 0 not yet known, 1 Low, 2 High. */
    unsigned char ring_high_choice;
    bool ring_audio_active;
    bool ring_answered;
    bool ring_answer_requested;
    bool ring_call_stop;
    bool ring_send_bye;
    char ring_preview_path[72];
    bool ring_preview_revoked;
    bool home_call_active;
    bool home_call_answered;
    bool home_call_rtp_proxy;
    bool media_active;
    char source_id[C300X_MEDIA_TARGET_LEN];
    bool media_starting;
    /* The on-demand relay has read the station's first video packet. */
    bool ondemand_video_seen;
    /* No video selected by the fixed client or accepted by SIP: no wait or High branch. */
    bool ondemand_audio_only;
    bool ondemand_video_declined; /* The station's answer to the view had no video. */
    /* The station branch the on-demand view took over; renew and stop use it. */
    int ondemand_quality;
    bool stop_in_progress;
    unsigned long media_generation;
    unsigned long scoped_owner;
    struct {
        char path[80];
        long long until_ms;
    } scoped_retry[16];
    unsigned long scoped_snapshot_generation;
    char scoped_snapshot_path[80];
    struct c300x_scoped_snapshot *scoped_snapshot;
    int scoped_register_fd; /* Borrowed only while the setup thread awaits REGISTER. */
    char scoped_where[C300X_MEDIA_DEVADDR_LEN];
    char scoped_unit_dial[C300X_MEDIA_DEVADDR_LEN];
    struct c300x_media_view view; /* What the running dialog dials; empty without one. */
    bool view_announced; /* Its start went out as C300X_VIEW_CHANGED_EVENT: its end goes out too. */
    bool scoped_call_busy;
    unsigned long picture_session;
    unsigned long rtsp_video_serial;
    c300x_media_session_guard_t ondemand_guard;
    int listen_fd;
    int rtp_fd;
    int audio_rtp_fd;
    int ondemand_audio_rtp_fd;
    int ondemand_audio_rtcp_fd;
    int ondemand_video_rtp_fd;
    int ondemand_video_rtcp_fd;
    int talkback_fd;
    int sip_fd;
    int ring_sip_fd;
    int home_call_sip_fd;
    int ring_audio_rtp_fd;
    int ring_audio_rtcp_fd;
    int ring_video_rtp_fd;
    int ring_video_rtcp_fd;
    int home_call_audio_rtp_fd;
    int home_call_audio_rtcp_fd;
    int ondemand_target_audio_port;
    int ondemand_target_video_port;
    int ring_target_audio_port;
    int ring_target_video_port;
    bool ring_audio_only; /* The ring's INVITE has no video: a unit without a camera. */
    int home_call_target_audio_port;
    int home_call_duration_seconds;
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
    long long ondemand_last_talkback_ms;
    long long ring_last_talkback_ms;
    long long home_call_last_talkback_ms;
    talkback_queue_frame_t talkback_queue[RTSP_BACKCHANNEL_TALKBACK_QUEUE_FRAMES];
    size_t talkback_queue_head;
    size_t talkback_queue_len;
    int16_t talkback_pcm_buffer[RTSP_BACKCHANNEL_FRAME_SAMPLES];
    size_t talkback_pcm_count;
    bool talkback_pcm_seq_initialized;
    uint16_t talkback_pcm_next_seq;
    unsigned int talkback_backchannel_generation;
    void *ondemand_srtp_state;
    void *ring_srtp_state;
    void *home_call_srtp_state;
    unsigned char ondemand_audio_srtp_key[C300X_MEDIA_SRTP_MASTER_KEY_LEN];
    unsigned char ondemand_video_srtp_key[C300X_MEDIA_SRTP_MASTER_KEY_LEN];
    unsigned char ondemand_audio_srtp_in_key[C300X_MEDIA_SRTP_MASTER_KEY_LEN];
    unsigned char ondemand_video_srtp_in_key[C300X_MEDIA_SRTP_MASTER_KEY_LEN];
    bool rtsp_audio_enabled;
    struct c300x_audio_out rtsp_audio_out; /* The shared clients' audio. */
    struct c300x_audio_out scoped_audio_out; /* The fixed view's, from its start. */
    rtsp_client_slot_t rtsp_clients[C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS];
    char domain[128];
    char from_aor[256];
    char to_aor[256];
    char sip_local_ip[64];
    char sip_transport[4];
    uint16_t sip_local_port;
    char call_id[128];
    char from_tag[64];
    char to_header[512];
    char contact_uri[512];
    char ondemand_instance_uuid[MEDIA_INSTANCE_UUID_LEN];
    char ondemand_sip_fail[32];
    char ring_instance_uuid[MEDIA_INSTANCE_UUID_LEN];
    char home_call_instance_uuid[MEDIA_INSTANCE_UUID_LEN];
    char last_rtsp_method[16];
    char last_rtsp_reject_reason[64];
    int invite_cseq;
    const struct c300x_config *config;
    int device_codec_pcmu;
    struct c300x_video *video;
} media_bridge_t;


/* One video packet of this scoped view: its dialog's Low (payload type 98)
 * or, high, the station's local High stream, to the view's client and the
 * clients that joined it. High goes to all of them from a keyframe. */
void scoped_video_packet(media_bridge_t *bridge, unsigned long owner, unsigned long generation,
                         unsigned char *packet, int len, bool high);
struct c300x_local_high;
/* Under the mutex, once at an outdoor unit's view start: whether it reads the
 * station's local High stream (Live view High, where supported). The dialog's
 * own video then starts it and is held while High starts and plays. */
bool scoped_unit_high_locked(const media_bridge_t *bridge, unsigned long owner);
/* The High packets that arrived, at most 32, through scoped_video_packet. */
void scoped_high_packets(media_bridge_t *bridge, unsigned long owner, unsigned long generation,
                         struct c300x_local_high *high);
/* One PCMU packet of this scoped dialog, only to the played slot of that view. */
void scoped_audio_packet(media_bridge_t *bridge, unsigned long owner, unsigned long generation,
                         const unsigned char *packet, size_t len);
/* PCMU payload of this scoped dialog, numbered on the view's own output. */
bool scoped_audio_payload(media_bridge_t *bridge, unsigned long owner, unsigned long generation,
                          const unsigned char *source_packet, const unsigned char *payload, size_t len, bool marker);
void revoke_scoped_locked(media_bridge_t *bridge);
/* Owner 0 (the station path's view), or an outdoor unit's fixed view while it is current:
 * only then may the dialog take the shared talk queue. */
bool scoped_talk_locked(const media_bridge_t *bridge, unsigned long owner, unsigned long generation);
unsigned char *ring_high_snapshot_copy(media_bridge_t *bridge, size_t *len, unsigned long *generation,
                                       bool *unattributed, int *ring_high);
void ring_high_call_state_locked(media_bridge_t *bridge, const char *call_id, unsigned int press);
void ring_high_snapshot_feed_locked(media_bridge_t *bridge, const unsigned char *packet, size_t len);
void ring_high_snapshot_clear(media_bridge_t *bridge);
unsigned char *scoped_snapshot_copy(media_bridge_t *bridge, const char *path, const char *where, const char *dial,
                                     size_t *len, unsigned long *generation);
void rtsp_note_play_failure(media_bridge_t *bridge, const char *reason);
void rtsp_note_describe_reject(media_bridge_t *bridge, const char *reason);
void rtsp_note_reject_reason(media_bridge_t *bridge, const char *reason);
bool scoped_register(media_bridge_t *bridge, unsigned long generation, int fd, const char *request,
                     char *response, size_t response_len);
bool scoped_invite(media_bridge_t *bridge, unsigned long generation, int fd, const char *request);
#endif
