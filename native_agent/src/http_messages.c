#include "http_messages.h"

#include "http_runtime.h"
#include "camera_update_guard.h"
#include "device_profile.h"
#include "file_io.h"
#include "json_util.h"
#include "media_base64.h"
#include "memo_deleted.h"
#include "memo_store.h"
#include "memo_vendor.h"
#include "string_util.h"
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define C300X_MAX_MEMO_TEXT_JSON_LEN ((C300X_MAX_MEMO_TEXT_LEN * 6) + 1)
/* Every stored text and voice memo with a text that escapes to six bytes
 * per byte must fit: the list is not paged. */
#define C300X_MEMOS_RESPONSE_SIZE \
    (3072 + (2 * C300X_MAX_VOICEMAIL_MESSAGES * (C300X_MAX_MEMO_TEXT_JSON_LEN + 768)))

/* -1 once answered, else whether the entry is there. With the delete out the
 * device may be removing the entry: then only its presence counts. */
static int delete_target_present(int fd, struct agent_runtime *runtime, const char *path,
                                 const char *stat_error, const char *entry_error)
{
    char body[96];
    int is_symlink = 0;

    if (c300x_openwebnet_async_owns(&runtime->openwebnet)) {
        return path_exists(path);
    }
    if (!path_is_symlink(path, &is_symlink)) {
        if (errno == ENOENT) {
            return 0;
        }
        snprintf(body, sizeof(body), "{\"ok\":false,\"error\":\"%s\"}\n", stat_error);
        send_json(fd, 502, "Bad Gateway", body);
        return -1;
    }
    if (is_symlink || !path_is_directory(path)) {
        snprintf(body, sizeof(body), "{\"ok\":false,\"error\":\"%s\"}\n", entry_error);
        send_json(fd, 400, "Bad Request", body);
        return -1;
    }
    return 1;
}


/* The folders of a station with an answering machine only (answering_scope.h). */
void voicemail_init(struct agent_runtime *runtime, const struct c300x_config *config)
{
    int enabled = config->answering_machine_messages_enabled && c300x_device_answering_machine();
    voicemail_runtime_init(
        &runtime->voicemail,
        enabled,
        enabled && config->answering_machine_messages_watch,
        config->answering_machine_messages_max,
        config->answering_machine_messages_root,
        ""
    );
}

void memos_init(struct agent_runtime *runtime, const struct c300x_config *config)
{
    int enabled = config->memos_enabled && c300x_device_answering_machine();
    int watch = enabled && config->memos_watch;
    voicemail_runtime_init(
        &runtime->text_memos,
        enabled,
        watch,
        config->memos_max,
        config->memos_text_root,
        "text"
    );
    voicemail_runtime_init(
        &runtime->voice_memos,
        enabled,
        watch,
        config->memos_max,
        config->memos_voice_root,
        "voice"
    );
}

void voicemail_event_dispatch_snapshot(
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    int force
)
{
    struct voicemail_snapshot *snapshot = calloc(1, sizeof(*snapshot));
    enum c300x_setting_transition transition;
    char data[512];
    char newest_at_escaped[96];
    char newest_at_quoted[100];
    const char *newest_at_json = "null";

    if (snapshot == NULL) {
        return;
    }
    voicemail_read_snapshot(&runtime->voicemail, snapshot);
    transition = c300x_setting_observe(
        &runtime->voicemail.content_state, snapshot->available, voicemail_signature(snapshot)
    );
    if (!force && transition == C300X_SETTING_SAME) {
        free(snapshot);
        return;
    }
    if (snapshot->newest_at[0] != '\0') {
        c300x_json_escape_string(snapshot->newest_at, newest_at_escaped, sizeof(newest_at_escaped));
        snprintf(newest_at_quoted, sizeof(newest_at_quoted), "\"%s\"", newest_at_escaped);
        newest_at_json = newest_at_quoted;
    }
    snprintf(
        data,
        sizeof(data),
        "{\"voicemail\":{\"available\":%s,\"total\":%d,\"unread\":%d,\"read\":%d,\"newest_at\":%s}}",
        snapshot->available ? "true" : "false",
        snapshot->total,
        snapshot->unread,
        snapshot->read,
        newest_at_json
    );
    free(snapshot);
    ui_event_notify(runtime, "answering_machine.messages");
    if (force || transition != C300X_SETTING_CHANGED) {
        dispatch_event_snapshot(config, runtime, "answering_machine.messages_changed", data, 30);
    } else {
        dispatch_event(config, runtime, "answering_machine.messages_changed", data, 30);
    }
}

static void voicemail_event_dispatch_if_changed(
    const struct c300x_config *config,
    struct agent_runtime *runtime
)
{
    voicemail_event_dispatch_snapshot(config, runtime, 0);
}

static const char *newest_memo_time(
    const struct voicemail_snapshot *text,
    const struct voicemail_snapshot *voice
)
{
    long long text_timestamp = text->message_count > 0 ? text->messages[0].timestamp : 0;
    long long voice_timestamp = voice->message_count > 0 ? voice->messages[0].timestamp : 0;
    if (voice_timestamp > text_timestamp) {
        return voice->newest_at;
    }
    return text->newest_at;
}

void memos_event_dispatch_snapshot(
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    int force
)
{
    struct voicemail_snapshot *text = calloc(1, sizeof(*text));
    struct voicemail_snapshot *voice = calloc(1, sizeof(*voice));
    enum c300x_setting_transition text_transition;
    enum c300x_setting_transition voice_transition;
    char data[2048];
    char newest_at_escaped[96];
    char newest_at_quoted[100];
    const char *newest_at_json = "null";
    const char *newest_at;

    if (text == NULL || voice == NULL) {
        free(text);
        free(voice);
        return;
    }
    message_collection_read_snapshot(&runtime->text_memos, "text", text);
    message_collection_read_snapshot(&runtime->voice_memos, "voice", voice);
    text_transition = c300x_setting_observe(
        &runtime->text_memos.content_state, text->available, voicemail_signature(text)
    );
    voice_transition = c300x_setting_observe(
        &runtime->voice_memos.content_state, voice->available, voicemail_signature(voice)
    );
    if (!force && text_transition == C300X_SETTING_SAME && voice_transition == C300X_SETTING_SAME) {
        free(text);
        free(voice);
        return;
    }

    newest_at = newest_memo_time(text, voice);
    if (newest_at[0] != '\0') {
        c300x_json_escape_string(newest_at, newest_at_escaped, sizeof(newest_at_escaped));
        snprintf(newest_at_quoted, sizeof(newest_at_quoted), "\"%s\"", newest_at_escaped);
        newest_at_json = newest_at_quoted;
    }
    snprintf(
        data,
        sizeof(data),
        "{\"memos\":{\"available\":%s,\"total\":%d,\"text_total\":%d,\"voice_total\":%d,\"unread\":%d,\"read\":%d,\"newest_at\":%s}}",
        (text->available || voice->available) ? "true" : "false",
        text->total + voice->total,
        text->total,
        voice->total,
        text->unread + voice->unread,
        text->read + voice->read,
        newest_at_json
    );
    free(text);
    free(voice);
    ui_event_notify(runtime, "memos");
    if (force || (text_transition != C300X_SETTING_CHANGED && voice_transition != C300X_SETTING_CHANGED)) {
        dispatch_event_snapshot(config, runtime, "memos.changed", data, 30);
    } else {
        dispatch_event(config, runtime, "memos.changed", data, 30);
    }
}

static void memos_event_dispatch_if_changed(
    const struct c300x_config *config,
    struct agent_runtime *runtime
)
{
    memos_event_dispatch_snapshot(config, runtime, 0);
}

void handle_memos_inotify(
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    struct voicemail_runtime *memos
)
{
    int structure_changed = 0;

    if (memos->inotify_fd < 0) {
        return;
    }
    if (!read_inotify_change_events(memos, &structure_changed)) {
        return;
    }
    if (structure_changed) {
        voicemail_refresh_watches(memos);
    }
    if (config->memos_enabled && config->memos_watch)
        memos_event_dispatch_if_changed(config, runtime);
}

void handle_voicemail_inotify(
    const struct c300x_config *config,
    struct agent_runtime *runtime
)
{
    int structure_changed = 0;

    if (runtime->voicemail.inotify_fd < 0) {
        return;
    }
    if (!read_inotify_change_events(&runtime->voicemail, &structure_changed)) {
        return;
    }
    if (structure_changed) {
        voicemail_refresh_watches(&runtime->voicemail);
    }
    voicemail_event_dispatch_if_changed(config, runtime);
}

static int answering_enabled_from_reply(const char *reply, int fallback, int *enabled, int *greeting)
{
    const char *prefix = "*#8**40*";

    if (strncmp(reply, prefix, strlen(prefix)) == 0 && strlen(reply) >= strlen(prefix) + 5) {
        const char *ptr = reply + strlen(prefix);
        if ((ptr[0] == '0' || ptr[0] == '1') && ptr[1] == '*' && (ptr[2] == '0' || ptr[2] == '1')) {
            *enabled = ptr[0] == '1';
            *greeting = ptr[2] == '1';
            return 1;
        }
    }
    if (strcmp(reply, "*#*1##") == 0 && fallback >= 0) {
        *enabled = fallback;
        *greeting = -1;
        return 1;
    }
    return 0;
}

void handle_answering_get(int client_fd, const struct c300x_config *config)
{
    char reply[C300X_MAX_FRAME_LEN];
    char error[C300X_MAX_ERROR_LEN];
    char body[2048];
    char reply_json[C300X_JSON_QUOTED_LEN(C300X_MAX_FRAME_LEN)];
    int enabled = 0;
    int greeting = -1;

    if (!c300x_openwebnet_send(config, "*#8**40##", reply, sizeof(reply), error, sizeof(error))) {
        send_device_error(client_fd, error);
        return;
    }
    c300x_json_string(reply, reply_json, sizeof(reply_json));
    if (!answering_enabled_from_reply(reply, -1, &enabled, &greeting)) {
        snprintf(body, sizeof(body), "{\"ok\":true,\"enabled\":null,\"status\":\"unknown\",\"raw\":%s}\n", reply_json);
    } else {
        snprintf(
            body,
            sizeof(body),
            "{\"ok\":true,\"enabled\":%s,\"greeting_message_enabled\":%s,\"raw\":%s}\n",
            enabled ? "true" : "false",
            greeting < 0 ? "null" : (greeting ? "true" : "false"),
            reply_json
        );
    }
    send_json(client_fd, 200, "OK", body);
}

void handle_answering_messages_get(int client_fd, const struct c300x_config *config, struct agent_runtime *runtime)
{
    struct voicemail_snapshot *snapshot = calloc(1, sizeof(*snapshot));
    char *body = allocate_response_buffer(client_fd, C300X_LARGE_RESPONSE_SIZE);
    size_t used = 0;
    char newest_at[C300X_MAX_VOICEMAIL_DATE_LEN * 2];
    char reason[C300X_MAX_VOICEMAIL_REASON_LEN * 2];
    const char *newest_at_json = "null";
    const char *reason_json = "null";

    if (snapshot == NULL || body == NULL) {
        free(snapshot);
        free(body);
        return;
    }
    voicemail_refresh_watches(&runtime->voicemail);
    /* The refresh drops pending inotify events: report what they announced. */
    voicemail_event_dispatch_if_changed(config, runtime);
    voicemail_read_snapshot(&runtime->voicemail, snapshot);
    if (snapshot->newest_at[0] != '\0') {
        c300x_json_escape_string(snapshot->newest_at, newest_at, sizeof(newest_at));
        newest_at_json = newest_at;
    }
    if (snapshot->reason[0] != '\0') {
        c300x_json_escape_string(snapshot->reason, reason, sizeof(reason));
        reason_json = reason;
    }
    if (!c300x_appendf(
        body,
        C300X_LARGE_RESPONSE_SIZE,
        &used,
        "{\"ok\":true,\"available\":%s,\"reason\":%s%s%s,\"total\":%d,\"unread\":%d,\"read\":%d,\"newest_at\":%s%s%s,\"messages\":[",
        snapshot->available ? "true" : "false",
        reason_json == reason ? "\"" : "",
        reason_json,
        reason_json == reason ? "\"" : "",
        snapshot->total,
        snapshot->unread,
        snapshot->read,
        newest_at_json == newest_at ? "\"" : "",
        newest_at_json,
        newest_at_json == newest_at ? "\"" : ""
    )) {
        send_response_too_large(client_fd);
        free(snapshot);
        free(body);
        return;
    }
    for (int index = 0; index < snapshot->message_count; index++) {
        const struct voicemail_message *message = &snapshot->messages[index];
        char message_id[C300X_MAX_VOICEMAIL_ID_LEN * 2];
        char date[C300X_MAX_VOICEMAIL_DATE_LEN * 2];
        char iso_time[80];
        char media_mime_type[96];
        char unix_time_json[32];
        char media_size_json[32];
        const char *read_json = "null";
        const char *date_json = "null";
        const char *iso_time_json = "null";
        const char *media_mime_type_json = "null";

        if (message->read == 0) {
            read_json = "false";
        } else if (message->read == 1) {
            read_json = "true";
        }
        c300x_json_escape_string(message->id, message_id, sizeof(message_id));
        if (message->date[0] != '\0') {
            c300x_json_escape_string(message->date, date, sizeof(date));
            date_json = date;
        }
        if (message->iso_time[0] != '\0') {
            c300x_json_escape_string(message->iso_time, iso_time, sizeof(iso_time));
            iso_time_json = iso_time;
        }
        if (message->video_mime_type[0] != '\0') {
            c300x_json_escape_string(message->video_mime_type, media_mime_type, sizeof(media_mime_type));
            media_mime_type_json = media_mime_type;
        }
        if (message->unix_time > 0) {
            snprintf(unix_time_json, sizeof(unix_time_json), "%lld", message->unix_time);
        } else {
            snprintf(unix_time_json, sizeof(unix_time_json), "null");
        }
        if (message->video_size > 0) {
            snprintf(media_size_json, sizeof(media_size_json), "%lld", message->video_size);
        } else {
            snprintf(media_size_json, sizeof(media_size_json), "null");
        }
        if (!c300x_appendf(
            body,
            C300X_LARGE_RESPONSE_SIZE,
            &used,
            "%s{\"id\":\"%s\",\"read\":%s,\"date\":%s%s%s,\"unix_time\":%s,\"iso_time\":%s%s%s,\"has_thumbnail\":%s,\"has_video\":%s,\"media_mime_type\":%s%s%s,\"media_size\":%s}",
            index == 0 ? "" : ",",
            message_id,
            read_json,
            date_json == date ? "\"" : "",
            date_json,
            date_json == date ? "\"" : "",
            unix_time_json,
            iso_time_json == iso_time ? "\"" : "",
            iso_time_json,
            iso_time_json == iso_time ? "\"" : "",
            message->has_thumbnail ? "true" : "false",
            message->has_video ? "true" : "false",
            media_mime_type_json == media_mime_type ? "\"" : "",
            media_mime_type_json,
            media_mime_type_json == media_mime_type ? "\"" : "",
            media_size_json
        )) {
            send_response_too_large(client_fd);
            free(snapshot);
            free(body);
            return;
        }
    }
    if (!c300x_appendf(body, C300X_LARGE_RESPONSE_SIZE, &used, "]}\n")) {
        send_response_too_large(client_fd);
        free(snapshot);
        free(body);
        return;
    }
    send_json(client_fd, 200, "OK", body);
    free(snapshot);
    free(body);
}

void handle_answering_message_video_get(
    int client_fd,
    struct agent_runtime *runtime,
    const char *message_id
)
{
    char video_path[C300X_MAX_PATH_LEN];
    const char *content_type = "application/octet-stream";
    long long size = 0;

    if (!safe_voicemail_entry_name(message_id)) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_message_id\"}\n");
        return;
    }
    if (!find_answering_message_video(
        &runtime->voicemail,
        message_id,
        video_path,
        sizeof(video_path),
        &content_type,
        &size
    )) {
        send_json(client_fd, 404, "Not Found", "{\"ok\":false,\"error\":\"video_message_not_found\"}\n");
        return;
    }
    (void)size;
    (void)c300x_http_file_transfers_start(&runtime->file_transfers, client_fd, video_path, content_type);
}

void handle_answering_message_delete(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
)
{
    char message_id[C300X_MAX_VOICEMAIL_ID_LEN];
    char message_path[C300X_MAX_PATH_LEN];
    char error[C300X_MAX_ERROR_LEN];
    int message_number = 0;
    int path_present;
    int sent;

    if (!config->answering_machine_messages_enabled || !runtime->voicemail.enabled) {
        send_json(client_fd, 404, "Not Found", "{\"ok\":false,\"error\":\"video_messages_disabled\"}\n");
        return;
    }
    c300x_json_string_field(request->body, "id", message_id, sizeof(message_id));
    if (!safe_voicemail_entry_name(message_id)) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_message_id\"}\n");
        return;
    }
    if (!c300x_join_path(message_path, sizeof(message_path), runtime->voicemail.root, message_id)) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_message_id\"}\n");
        return;
    }
    if (!entry_number_from_prefixed_name(message_id, "message_", &message_number)) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_message_id\"}\n");
        return;
    }
    path_present = delete_target_present(client_fd, runtime, message_path, "video_message_stat_failed", "invalid_message_entry");
    if (path_present < 0) {
        return;
    }
    sent = c300x_memo_vendor_delete(config, message_number, C300X_ANSWERING_DIRECTORY_VIDEO_MESSAGE,
                                    error, sizeof(error));
    if (sent == C300X_MEMO_VENDOR_REFUSED) {
        send_json(client_fd, 502, "Bad Gateway", "{\"ok\":false,\"error\":\"video_message_delete_refused\"}\n");
        return;
    }
    if (sent != C300X_MEMO_VENDOR_DONE) {
        send_device_error(client_fd, error);
        return;
    }
    c300x_message_delete_ack(config, runtime, path_present ? message_path : NULL, message_id, NULL, NULL);
}

static int append_memo_entries(
    char *body,
    size_t body_len,
    size_t *used,
    const struct voicemail_snapshot *snapshot,
    const char *kind,
    int *first
)
{
    for (int index = 0; index < snapshot->message_count; index++) {
        const struct voicemail_message *message = &snapshot->messages[index];
        char message_id[C300X_MAX_VOICEMAIL_ID_LEN * 2];
        char date[C300X_MAX_VOICEMAIL_DATE_LEN * 2];
        char iso_time[80];
        char text[C300X_MAX_MEMO_TEXT_JSON_LEN];
        char audio_mime_type[96];
        char unix_time_json[32];
        char audio_size_json[32];
        const char *read_json = "null";
        const char *date_json = "null";
        const char *iso_time_json = "null";
        const char *text_json = "null";
        const char *audio_mime_type_json = "null";

        if (message->read == 0) {
            read_json = "false";
        } else if (message->read == 1) {
            read_json = "true";
        }
        c300x_json_escape_string(message->id, message_id, sizeof(message_id));
        c300x_memo_deleted_seen(kind, message->id);
        if (message->date[0] != '\0') {
            c300x_json_escape_string(message->date, date, sizeof(date));
            date_json = date;
        }
        if (message->iso_time[0] != '\0') {
            c300x_json_escape_string(message->iso_time, iso_time, sizeof(iso_time));
            iso_time_json = iso_time;
        }
        if (message->text[0] != '\0') {
            c300x_json_escape_string(message->text, text, sizeof(text));
            text_json = text;
        }
        if (message->audio_mime_type[0] != '\0') {
            c300x_json_escape_string(message->audio_mime_type, audio_mime_type, sizeof(audio_mime_type));
            audio_mime_type_json = audio_mime_type;
        }
        if (message->unix_time > 0) {
            snprintf(unix_time_json, sizeof(unix_time_json), "%lld", message->unix_time);
        } else {
            snprintf(unix_time_json, sizeof(unix_time_json), "null");
        }
        if (message->audio_size > 0) {
            snprintf(audio_size_json, sizeof(audio_size_json), "%lld", message->audio_size);
        } else {
            snprintf(audio_size_json, sizeof(audio_size_json), "null");
        }
        if (!c300x_appendf(
            body,
            body_len,
            used,
            "%s{\"id\":\"%s/%s\",\"kind\":\"%s\",\"read\":%s,\"date\":%s%s%s,\"unix_time\":%s,\"iso_time\":%s%s%s,\"has_text\":%s,\"has_audio\":%s,\"audio_mime_type\":%s%s%s,\"audio_size\":%s,\"text\":%s%s%s,\"text_truncated\":%s}",
            *first ? "" : ",",
            kind,
            message_id,
            kind,
            read_json,
            date_json == date ? "\"" : "",
            date_json,
            date_json == date ? "\"" : "",
            unix_time_json,
            iso_time_json == iso_time ? "\"" : "",
            iso_time_json,
            iso_time_json == iso_time ? "\"" : "",
            message->has_text ? "true" : "false",
            message->has_audio ? "true" : "false",
            audio_mime_type_json == audio_mime_type ? "\"" : "",
            audio_mime_type_json,
            audio_mime_type_json == audio_mime_type ? "\"" : "",
            audio_size_json,
            text_json == text ? "\"" : "",
            text_json,
            text_json == text ? "\"" : "",
            message->text_truncated ? "true" : "false"
        )) {
            return 0;
        }
        *first = 0;
    }
    return 1;
}

void handle_memos_get(int client_fd, const struct agent_runtime *runtime)
{
    struct voicemail_snapshot *text = calloc(1, sizeof(*text));
    struct voicemail_snapshot *voice = calloc(1, sizeof(*voice));
    char *body = allocate_response_buffer(client_fd, C300X_MEMOS_RESPONSE_SIZE);
    size_t used = 0;
    char newest_at_escaped[C300X_MAX_VOICEMAIL_DATE_LEN * 2];
    const char *newest_at_json = "null";
    const char *newest_at_value;
    int first = 1;

    if (text == NULL || voice == NULL || body == NULL) {
        free(text);
        free(voice);
        free(body);
        return;
    }
    message_collection_read_snapshot(&runtime->text_memos, "text", text);
    message_collection_read_snapshot(&runtime->voice_memos, "voice", voice);
    newest_at_value = newest_memo_time(text, voice);
    if (newest_at_value[0] != '\0') {
        c300x_json_escape_string(newest_at_value, newest_at_escaped, sizeof(newest_at_escaped));
        newest_at_json = newest_at_escaped;
    }
    if (!c300x_appendf(
        body,
        C300X_MEMOS_RESPONSE_SIZE,
        &used,
        "{\"ok\":true,\"available\":%s,\"total\":%d,\"text_total\":%d,\"voice_total\":%d,\"unread\":%d,\"read\":%d,\"newest_at\":%s%s%s,\"memos\":[",
        (text->available || voice->available) ? "true" : "false",
        text->total + voice->total,
        text->total,
        voice->total,
        text->unread + voice->unread,
        text->read + voice->read,
        newest_at_json == newest_at_escaped ? "\"" : "",
        newest_at_json,
        newest_at_json == newest_at_escaped ? "\"" : ""
    )) {
        send_response_too_large(client_fd);
        free(text);
        free(voice);
        free(body);
        return;
    }
    if (!append_memo_entries(body, C300X_MEMOS_RESPONSE_SIZE, &used, text, "text", &first)
        || !append_memo_entries(body, C300X_MEMOS_RESPONSE_SIZE, &used, voice, "voice", &first)
        || !c300x_memo_deleted_finish_json(body, C300X_MEMOS_RESPONSE_SIZE, &used)) {
        send_response_too_large(client_fd);
        free(text);
        free(voice);
        free(body);
        return;
    }
    send_json(client_fd, 200, "OK", body);
    free(text);
    free(voice);
    free(body);
}

void handle_memo_audio_get(
    int client_fd,
    struct agent_runtime *runtime,
    const char *memo_entry_name
)
{
    char audio_path[C300X_MAX_PATH_LEN];
    const char *content_type = "application/octet-stream";
    long long size = 0;

    if (!safe_voicemail_entry_name(memo_entry_name)) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_memo_id\"}\n");
        return;
    }
    if (!find_memo_audio(
        &runtime->voice_memos,
        memo_entry_name,
        audio_path,
        sizeof(audio_path),
        &content_type,
        &size
    )) {
        send_json(client_fd, 404, "Not Found", "{\"ok\":false,\"error\":\"voice_memo_audio_not_found\"}\n");
        return;
    }
    (void)size;
    (void)c300x_http_file_transfers_start(&runtime->file_transfers, client_fd, audio_path, content_type);
}

void handle_text_memo_create(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
)
{
    char text_b64[1024];
    unsigned char text[C300X_MAX_MEMO_TEXT_LEN + 1];
    struct c300x_memo_vendor_text memo;
    char error[C300X_MAX_ERROR_LEN];
    char body[512];
    int result;

    if (!config->memos_enabled || !runtime->text_memos.enabled) {
        send_json(client_fd, 404, "Not Found", "{\"ok\":false,\"error\":\"memos_disabled\"}\n");
        return;
    }
    memset(&memo, 0, sizeof(memo));
    c300x_json_string_field(request->body, "text_b64", text_b64, sizeof(text_b64));
    if (
        text_b64[0] == '\0'
        || !c300x_media_base64_decode(C300X_BASE64_LENIENT, text_b64, text, sizeof(text) - 1, &memo.text_len)
        || !c300x_text_memo_normalize(text, &memo.text_len)
    ) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_text\"}\n");
        return;
    }
    (void)c300x_json_bool_field(request->body, "read", &memo.read);
    memo.client_fd = client_fd;
    memo.owns = c300x_openwebnet_async_owns(&runtime->openwebnet);
    memo.records_dir = config->memos_records_dir;
    memo.text_root = runtime->text_memos.root;
    memo.text = text;
    result = c300x_memo_vendor_create_text(config, &memo, error, sizeof(error));
    if (result == C300X_MEMO_VENDOR_REFUSED) {
        /* The station saves no memo during a call. Its refusal names no
         * reason, so the agent's own view of calls and streams does. */
        if (c300x_camera_update_media_busy(runtime->video)) {
            send_json(client_fd, 409, "Conflict", "{\"ok\":false,\"error\":\"station_busy\"}\n");
            return;
        }
        send_json(client_fd, 502, "Bad Gateway", "{\"ok\":false,\"error\":\"memo_create_refused\"}\n");
        return;
    }
    if (result != C300X_MEMO_VENDOR_DONE) {
        if (error[0] == '\0') {
            if (c300x_openwebnet_async_refusal(&runtime->openwebnet) != NULL) {
                c300x_memo_vendor_create_text_abort(&memo);
            }
            return;
        }
        send_device_error(client_fd, error);
        return;
    }
    voicemail_refresh_watches(&runtime->text_memos);
    memos_event_dispatch_if_changed(config, runtime);
    record_agent_write(config, runtime, "memo_create", "text");
    snprintf(
        body,
        sizeof(body),
        "{\"ok\":true,\"created\":true,\"id\":\"text/memo_%d\",\"kind\":\"text\",\"read\":%s}\n",
        memo.number,
        memo.read_set ? "true" : "false"
    );
    send_json(client_fd, 201, "Created", body);
}

void handle_memos_delete(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
)
{
    struct voicemail_runtime *collection;
    char memo_id[128];
    char kind[16];
    char entry_name[C300X_MAX_VOICEMAIL_ID_LEN];
    char memo_path[C300X_MAX_PATH_LEN];
    char error[C300X_MAX_ERROR_LEN];

    int memo_number = 0;
    int memo_directory = 0;
    int path_present;
    int sent;

    if (!config->memos_enabled) {
        send_json(client_fd, 404, "Not Found", "{\"ok\":false,\"error\":\"memos_disabled\"}\n");
        return;
    }
    c300x_json_string_field(request->body, "id", memo_id, sizeof(memo_id));
    if (!parse_memo_id(memo_id, kind, sizeof(kind), entry_name, sizeof(entry_name))) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_memo_id\"}\n");
        return;
    }
    collection = strcmp(kind, "text") == 0 ? &runtime->text_memos : &runtime->voice_memos;
    if (!collection->enabled || collection->root[0] == '\0') {
        send_json(client_fd, 404, "Not Found", "{\"ok\":false,\"error\":\"memos_disabled\"}\n");
        return;
    }
    if (!c300x_join_path(memo_path, sizeof(memo_path), collection->root, entry_name)) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_memo_id\"}\n");
        return;
    }
    if (!entry_number_from_prefixed_name(entry_name, "memo_", &memo_number)) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_memo_id\"}\n");
        return;
    }
    memo_directory = strcmp(kind, "text") == 0
        ? C300X_ANSWERING_DIRECTORY_TEXT_MEMO
        : C300X_ANSWERING_DIRECTORY_VOICE_MEMO;
    path_present = delete_target_present(client_fd, runtime, memo_path, "memo_stat_failed", "invalid_memo_entry");
    if (path_present < 0) {
        return;
    }
    sent = c300x_memo_vendor_delete(config, memo_number, memo_directory, error, sizeof(error));
    if (sent == C300X_MEMO_VENDOR_REFUSED) {
        send_json(client_fd, 502, "Bad Gateway", "{\"ok\":false,\"error\":\"memo_delete_refused\"}\n");
        return;
    }
    if (sent != C300X_MEMO_VENDOR_DONE) {
        send_device_error(client_fd, error);
        return;
    }
    c300x_message_delete_ack(config, runtime, path_present ? memo_path : NULL, memo_id, kind, entry_name);
}

void handle_answering_post(
    int client_fd,
    const struct c300x_config *config,
    const struct request *request
)
{
    char reply[C300X_MAX_FRAME_LEN];
    char error[C300X_MAX_ERROR_LEN];
    char body[2048];
    char reply_json[C300X_JSON_QUOTED_LEN(C300X_MAX_FRAME_LEN)];
    int enabled;
    int readback = 0;
    int greeting = -1;

    if (!c300x_json_bool_field(request->body, "enabled", &enabled)) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"answering_machine_enabled_required\"}\n");
        return;
    }
    if (!c300x_openwebnet_send(
        config,
        enabled ? "*8*91##" : "*8*92##",
        reply,
        sizeof(reply),
        error,
        sizeof(error)
    )) {
        send_device_error(client_fd, error);
        return;
    }
    if (!answering_enabled_from_reply(reply, enabled, &readback, &greeting)) {
        readback = enabled;
    }
    c300x_json_string(reply, reply_json, sizeof(reply_json));
    snprintf(
        body,
        sizeof(body),
        "{\"ok\":true,\"enabled\":%s,\"greeting_message_enabled\":%s,\"raw\":%s}\n",
        readback ? "true" : "false",
        greeting < 0 ? "null" : (greeting ? "true" : "false"),
        reply_json
    );
    send_json(client_fd, 200, "OK", body);
}
