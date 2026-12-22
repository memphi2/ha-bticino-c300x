#include "http_video_status.h"

#include "http_runtime.h"
#include "audio_level.h"
#include "device_profile.h"
#include "http_response.h"
#include "http_util.h"
#include "json_util.h"
#include "media_gop_cache.h"
#include "media_view_source.h"
#include "picture_worker.h"
#include "video_rtsp.h"
#include "video_snapshot.h"
#include "view_start_failure.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int snapshot_dimension(const char *query, const char *name, unsigned int maximum,
                              unsigned int *value)
{
    char text[16];
    char *end = NULL;
    unsigned long parsed;
    *value = 0;
    if (!query_param_value(query, name, text, sizeof(text))) {
        return 1;
    }
    /* A longer value is cut to the buffer; only a short one is whole. */
    parsed = strtoul(text, &end, 10);
    if (strlen(text) > 4 || text[0] < '0' || text[0] > '9' || *end != '\0'
        || parsed < C300X_SNAPSHOT_MIN_SIZE || parsed > maximum) {
        return 0;
    }
    *value = (unsigned int)parsed;
    return 1;
}

void handle_doorbell_snapshot(int client_fd, const struct request *request)
{
    unsigned char *data = NULL;
    size_t size = 0;
    char header[256];
    unsigned int width = 0, height = 0;
    enum c300x_snapshot_result result;
    if (!snapshot_dimension(request->query, "width", C300X_SNAPSHOT_MAX_WIDTH, &width)
        || !snapshot_dimension(request->query, "height", C300X_SNAPSHOT_MAX_HEIGHT, &height)
        || (width == 0) != (height == 0)) {
        send_json(client_fd, 400, "Bad Request",
                  "{\"ok\":false,\"error\":\"invalid_snapshot_size\"}\n");
        return;
    }
    result = c300x_video_snapshot(&data, &size, width, height);
    if (result != C300X_SNAPSHOT_OK) {
        send_json(client_fd, result == C300X_SNAPSHOT_THROTTLED ? 429 : 503,
                  result == C300X_SNAPSHOT_THROTTLED ? "Too Many Requests" : "Service Unavailable",
                  result == C300X_SNAPSHOT_THROTTLED
                      ? "{\"ok\":false,\"error\":\"snapshot_throttled\"}\n"
                      : "{\"ok\":false,\"error\":\"snapshot_unavailable\"}\n");
        return;
    }
    int length = snprintf(header, sizeof(header),
        "HTTP/1.1 200 OK\r\nContent-Type: image/bmp\r\nContent-Length: %zu\r\n"
        "Cache-Control: no-store\r\nConnection: close\r\n\r\n", size);
    if (length > 0 && (size_t)length < sizeof(header)
        && c300x_http_write(client_fd, header, (size_t)length)) {
        (void)c300x_http_write(client_fd, (const char *)data, size);
    }
    free(data);
}

void handle_doorbell_video_get(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime
)
{
    /* Room for bridge.view, the start failures and the first keyframe as well. */
    enum { VIDEO_STATUS_BODY_LEN = 12544 + C300X_AUDIO_LEVEL_JSON_MAX + C300X_VIEW_START_JSON_SIZE
                                   + C300X_MEDIA_GOP_START_JSON_SIZE };
    char *body = malloc(VIDEO_STATUS_BODY_LEN);
    struct c300x_video_status video_status = {0};
    int running = 0;
    int call_active = 0;
    int clients = 0;
    int max_clients = 1;
    int media_starting = 0;
    int stream_audio = 0;
    int talkback_running = 0;
    int device_codec_known = 0;
    int device_codec_pcmu = 0;
    int bridge_running = 0;
    int bridge_media_active = 0;
    int bridge_stop_in_progress = 0;
    int bridge_open_fds = 0;
    int bridge_active_threads = 0;
    int external_media_active = 0;
    int ring_receiver_running = 0;
    int ring_registered = 0;
    int ring_call_active = 0;
    int ring_media_active = 0;
    int ring_audio_active = 0;
    int ring_answer_requested = 0;
    int ring_answered = 0, ring_hangup = 0;
    int home_call_running = 0;
    int home_call_active = 0;
    int home_call_answered = 0;
    int home_call_rtp_proxy = 0;
    int home_call_target_audio_port = 0;
    char media_owner_json[C300X_JSON_QUOTED_LEN(32)];
    char external_owner_json[C300X_JSON_QUOTED_LEN(32)];
    char last_block_reason_json[C300X_JSON_QUOTED_LEN(64)];
    char last_rtsp_method_json[C300X_JSON_QUOTED_LEN(16)];
    char last_rtsp_reject_reason_json[C300X_JSON_QUOTED_LEN(64)];
    unsigned long long rtp_packets = 0;
    unsigned long long home_call_rtp_packets = 0;
    unsigned long long home_call_rtcp_packets = 0;
    unsigned long long rtsp_options_requests = 0;
    unsigned long long rtsp_describe_requests = 0;
    unsigned long long rtsp_setup_requests = 0;
    unsigned long long rtsp_play_requests = 0;
    unsigned long long rtsp_teardown_requests = 0;
    unsigned long long rtsp_rejected_clients = 0;
    unsigned long long rtsp_rejected_describes = 0;
    unsigned long long rtsp_play_failures = 0;
    char audio_level_json[C300X_AUDIO_LEVEL_JSON_MAX], view_json[256], view_start_json[C300X_VIEW_START_JSON_SIZE];
    char first_keyframe_json[C300X_MEDIA_GOP_START_JSON_SIZE];
    unsigned long long bt_media_start_attempts = 0;
    unsigned long long bt_media_stop_attempts = 0;
    const char *last_rtp_at_json = "null";
    const char *last_media_started_at_json = "null";
    char source_json[C300X_JSON_QUOTED_LEN(C300X_MEDIA_TARGET_LEN)] = "null";
    const char *last_error_json = "null";
    const char *last_error_at_json = "null";
    char stream_path[C300X_MAX_PATH_JSON_LEN];
    char audio_stream_path[C300X_MAX_PATH_JSON_LEN];
    char recorder_stream_path[C300X_MAX_PATH_JSON_LEN];
    char last_rtp_at_quoted[96];
    char last_media_started_at_quoted[96];
    char last_error_quoted[(C300X_MAX_ERROR_LEN * 6) + 3];
    char last_error_at_quoted[96];
    int window_available = 0;

    if (body == NULL) {
        send_json(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"out_of_memory\"}\n");
        return;
    }
    c300x_json_string("idle", media_owner_json, sizeof(media_owner_json));
    c300x_json_string("", external_owner_json, sizeof(external_owner_json));
    c300x_json_string("", last_block_reason_json, sizeof(last_block_reason_json));
    c300x_json_string("", last_rtsp_method_json, sizeof(last_rtsp_method_json));
    c300x_json_string("", last_rtsp_reject_reason_json, sizeof(last_rtsp_reject_reason_json));
    if (runtime != NULL && runtime->video != NULL) {
        c300x_video_status(runtime->video, &video_status);
        running = video_status.running;
        c300x_json_string_or_null(video_status.source_id[0] ? video_status.source_id : NULL,
                                  source_json, sizeof(source_json));
        call_active = video_status.call_active;
        clients = video_status.clients;
        max_clients = video_status.max_clients > 0 ? video_status.max_clients : 1;
        media_starting = video_status.media_starting;
        stream_audio = video_status.stream_audio;
        talkback_running = video_status.talkback_running;
        device_codec_known = video_status.device_codec_known;
        device_codec_pcmu = video_status.device_codec_pcmu;
        bridge_running = video_status.bridge_running;
        bridge_media_active = video_status.bridge_media_active;
        bridge_stop_in_progress = video_status.bridge_stop_in_progress;
        bridge_open_fds = video_status.bridge_open_fds;
        bridge_active_threads = video_status.bridge_active_threads;
        external_media_active = video_status.external_media_active;
        ring_receiver_running = video_status.ring_receiver_running;
        ring_registered = video_status.ring_registered;
        ring_call_active = video_status.ring_call_active;
        ring_media_active = video_status.ring_media_active;
        ring_audio_active = video_status.ring_audio_active;
        ring_answer_requested = video_status.ring_answer_requested;
        ring_answered = video_status.ring_answered; ring_hangup = video_status.ring_hangup_requested;
        home_call_running = video_status.home_call_running;
        home_call_active = video_status.home_call_active;
        home_call_answered = video_status.home_call_answered;
        home_call_rtp_proxy = video_status.home_call_rtp_proxy;
        home_call_target_audio_port = video_status.home_call_target_audio_port;
        bt_media_start_attempts = video_status.bt_media_start_attempts;
        bt_media_stop_attempts = video_status.bt_media_stop_attempts;
        c300x_json_string(video_status.media_owner, media_owner_json, sizeof(media_owner_json));
        c300x_json_string(video_status.external_owner, external_owner_json, sizeof(external_owner_json));
        c300x_json_string(video_status.last_block_reason, last_block_reason_json, sizeof(last_block_reason_json));
        rtp_packets = video_status.rtp_packets;
        home_call_rtp_packets = video_status.home_call_rtp_packets;
        home_call_rtcp_packets = video_status.home_call_rtcp_packets;
        rtsp_options_requests = video_status.rtsp_options_requests;
        rtsp_describe_requests = video_status.rtsp_describe_requests;
        rtsp_setup_requests = video_status.rtsp_setup_requests;
        rtsp_play_requests = video_status.rtsp_play_requests;
        rtsp_teardown_requests = video_status.rtsp_teardown_requests;
        rtsp_rejected_clients = video_status.rtsp_rejected_clients;
        rtsp_rejected_describes = video_status.rtsp_rejected_describes;
        rtsp_play_failures = video_status.rtsp_play_failures;
        c300x_json_string(
            video_status.last_rtsp_method,
            last_rtsp_method_json,
            sizeof(last_rtsp_method_json)
        );
        c300x_json_string(
            video_status.last_rtsp_reject_reason,
            last_rtsp_reject_reason_json,
            sizeof(last_rtsp_reject_reason_json)
        );
        last_rtp_at_json = c300x_json_string_or_null(
            video_status.last_rtp_at,
            last_rtp_at_quoted,
            sizeof(last_rtp_at_quoted)
        );
        last_media_started_at_json = c300x_json_string_or_null(
            video_status.last_media_started_at,
            last_media_started_at_quoted,
            sizeof(last_media_started_at_quoted)
        );
        last_error_json = c300x_json_string_or_null(
            video_status.last_error,
            last_error_quoted,
            sizeof(last_error_quoted)
        );
        last_error_at_json = c300x_json_string_or_null(
            video_status.last_error_at,
            last_error_at_quoted,
            sizeof(last_error_at_quoted)
        );
    }
    enum picture_route picture = runtime ? picture_worker_request(&runtime->video_control,
        runtime->video, &video_status, NULL, NULL) : PICTURE_UNAVAILABLE;
    if (picture == PICTURE_DEFERRED) { free(body); return; }
    window_available = (
        ring_call_active
        || ring_media_active
        || (
            !home_call_running
            && !home_call_active
            && (bridge_media_active || call_active)
        )
    );
    c300x_view_source_json(config, &video_status, view_json, sizeof(view_json));
    c300x_view_start_json(config, view_start_json, sizeof(view_start_json));
    c300x_media_gop_start_json(first_keyframe_json, sizeof(first_keyframe_json));
    if (c300x_audio_level_json(audio_level_json, sizeof(audio_level_json)) == 0) {
        snprintf(audio_level_json, sizeof(audio_level_json), "null");
    }
    c300x_json_escape_string(config->video_rtsp_video_path, stream_path, sizeof(stream_path));
    c300x_json_escape_string(config->video_rtsp_path, audio_stream_path, sizeof(audio_stream_path));
    c300x_json_escape_string(config->video_rtsp_recorder_path, recorder_stream_path, sizeof(recorder_stream_path));
    snprintf(
        body,
        VIDEO_STATUS_BODY_LEN,
        "{"
        "\"ok\":true,"
        "\"available\":%s,"
        "\"window_available\":%s,"
        "\"stream_path\":\"%s\","
        "\"audio_stream_path\":\"%s\","
        "\"recorder_stream_path\":\"%s\","
        "\"bridge\":{"
        "\"picture_controls_supported\":%s,"
        "\"picture_controls_scope\":%s,"
        "\"enabled\":%s,"
        "\"running\":%s,"
        "\"bridge_running\":%s,"
        "\"media_active\":%s,"
        "\"media_owner\":%s,"
        "\"source_id\":%s,"
        "\"external_media_active\":%s,"
        "\"ring_receiver_running\":%s,"
        "\"ring_registered\":%s,"
        "\"ring_call_active\":%s,"
        "\"ring_media_active\":%s,"
        "\"ring_audio_active\":%s,"
        "\"ring_answer_requested\":%s,"
        "\"ring_answered\":%s,\"ring_hangup_requested\":%s,"
        "\"home_call_running\":%s,"
        "\"home_call_active\":%s,"
        "\"home_call_answered\":%s,"
        "\"home_call_rtp_proxy\":%s,"
        "\"home_call_target_audio_port\":%d,"
        "\"home_call_rtp_packets\":%llu,"
        "\"home_call_rtcp_packets\":%llu,"
        "\"external_owner\":%s,"
        "\"last_block_reason\":%s,"
        "\"stop_in_progress\":%s,"
        "\"open_fds\":%d,"
        "\"active_threads\":%d,"
        "\"call_active\":%s,"
        "\"clients\":%d,"
        "\"max_clients\":%d,"
        "\"unit_view_clients\":%d,\"ring_preview_clients\":%d,\"view\":%s,"
        "\"ring_preview_sharing\":%s,"
        "\"media_starting\":%s,"
        "\"audio_enabled\":%s,"
        "\"audio_level\":%s,"
        "\"bt_media_start_attempts\":%llu,"
        "\"bt_media_stop_attempts\":%llu,"
        "\"rtsp_options_requests\":%llu,"
        "\"rtsp_describe_requests\":%llu,"
        "\"rtsp_setup_requests\":%llu,"
        "\"rtsp_play_requests\":%llu,"
        "\"rtsp_teardown_requests\":%llu,"
        "\"rtsp_rejected_clients\":%llu,"
        "\"rtsp_rejected_describes\":%llu,"
        "\"rtsp_play_failures\":%llu,"
        "\"last_rtsp_method\":%s,"
        "\"last_rtsp_reject_reason\":%s,"
        "\"rtp_packets\":%llu,"
        "\"last_rtp_at\":%s,"
        "\"last_media_started_at\":%s,"
        "\"last_error\":%s,"
        "\"last_error_at\":%s,"
        "%s,"
        "\"first_keyframe\":%s,"
        "\"stream_path\":\"%s\","
        "\"audio_stream_path\":\"%s\","
        "\"recorder_stream_path\":\"%s\","
        "\"device_audio_codec\":\"%s\","
        "\"audio_codec\":\"%s\","
        "\"talkback_supported\":true,"
        "\"talkback_running\":%s,"
        "\"talkback_port\":%d,"
        "\"talkback_payload_type\":%d,"
        "\"talkback_codec\":\"%s\","
        "\"video_codec\":\"H264/90000\","
        "\"video_profile_level_id\":\"42401E\""
        "}"
        "}\n",
        config->video_enabled ? "true" : "false",
        window_available ? "true" : "false",
        stream_path,
        audio_stream_path,
        recorder_stream_path,
        picture == PICTURE_DIRECT || (runtime && c300x_gui_supports_picture(&runtime->ringer_control)) ? "true" : "false",
        picture == PICTURE_DIRECT ? "\"ring_and_on_demand\"" :
            (runtime && c300x_gui_supports_picture(&runtime->ringer_control) ? "\"ring\"" : "null"),
        config->video_enabled ? "true" : "false",
        running ? "true" : "false",
        bridge_running ? "true" : "false",
        bridge_media_active ? "true" : "false",
        media_owner_json,
        source_json,
        external_media_active ? "true" : "false",
        ring_receiver_running ? "true" : "false",
        ring_registered ? "true" : "false",
        ring_call_active ? "true" : "false",
        ring_media_active ? "true" : "false",
        ring_audio_active ? "true" : "false",
        ring_answer_requested ? "true" : "false",
        ring_answered ? "true" : "false", ring_hangup ? "true" : "false",
        home_call_running ? "true" : "false",
        home_call_active ? "true" : "false",
        home_call_answered ? "true" : "false",
        home_call_rtp_proxy ? "true" : "false",
        home_call_target_audio_port,
        home_call_rtp_packets,
        home_call_rtcp_packets,
        external_owner_json,
        last_block_reason_json,
        bridge_stop_in_progress ? "true" : "false",
        bridge_open_fds,
        bridge_active_threads,
        call_active ? "true" : "false",
        clients,
        max_clients,
        video_status.unit_view_clients, video_status.ring_preview_clients, view_json,
        max_clients > 1 ? "true" : "false",
        media_starting ? "true" : "false",
        stream_audio ? "true" : "false",
        audio_level_json,
        bt_media_start_attempts,
        bt_media_stop_attempts,
        rtsp_options_requests,
        rtsp_describe_requests,
        rtsp_setup_requests,
        rtsp_play_requests,
        rtsp_teardown_requests,
        rtsp_rejected_clients,
        rtsp_rejected_describes,
        rtsp_play_failures,
        last_rtsp_method_json,
        last_rtsp_reject_reason_json,
        rtp_packets,
        last_rtp_at_json,
        last_media_started_at_json,
        last_error_json,
        last_error_at_json,
        view_start_json, first_keyframe_json,
        stream_path,
        audio_stream_path,
        recorder_stream_path,
        device_codec_known ? (device_codec_pcmu ? "pcmu" : "speex") : "unknown",
        C300X_RTSP_AUDIO_CODEC,
        talkback_running ? "true" : "false",
        C300X_TALKBACK_RTP_PORT,
        device_codec_pcmu ? 0 : C300X_TALKBACK_RTP_PAYLOAD_TYPE,
        device_codec_pcmu ? "PCMU/8000" : C300X_TALKBACK_CODEC
    );
    send_json(client_fd, 200, "OK", body);
    free(body);
}

void handle_home_call_get(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime
) {
    char body[2048];
    struct c300x_video_status video_status;
    int running = 0;
    int active = 0;
    int answered = 0;
    int rtp_proxy = 0;
    int target_audio_port = 0;
    unsigned long long rtp_packets = 0;
    unsigned long long rtcp_packets = 0;
    const char *last_error_json = "null";
    char last_error_quoted[(C300X_MAX_ERROR_LEN * 6) + 3];

    if (runtime != NULL && runtime->video != NULL) {
        c300x_video_status(runtime->video, &video_status);
        running = video_status.home_call_running;
        active = video_status.home_call_active;
        answered = video_status.home_call_answered;
        rtp_proxy = video_status.home_call_rtp_proxy;
        target_audio_port = video_status.home_call_target_audio_port;
        rtp_packets = video_status.home_call_rtp_packets;
        rtcp_packets = video_status.home_call_rtcp_packets;
        last_error_json = c300x_json_string_or_null(
            video_status.last_error,
            last_error_quoted,
            sizeof(last_error_quoted)
        );
    }
    snprintf(
        body,
        sizeof(body),
        "{"
        "\"ok\":true,"
        "\"available\":%s,"
        "\"running\":%s,"
        "\"active\":%s,"
        "\"answered\":%s,"
        "\"rtp_proxy\":%s,"
        "\"target_audio_port\":%d,"
        "\"rtp_packets\":%llu,"
        "\"rtcp_packets\":%llu,"
        "\"max_duration_seconds\":%d,"
        "\"last_error\":%s"
        "}\n",
        config->video_enabled ? "true" : "false",
        running ? "true" : "false",
        active ? "true" : "false",
        answered ? "true" : "false",
        rtp_proxy ? "true" : "false",
        target_audio_port,
        rtp_packets,
        rtcp_packets,
        C300X_HOME_CALL_MAX_DURATION_SECONDS,
        last_error_json
    );
    send_json(client_fd, 200, "OK", body);
}
