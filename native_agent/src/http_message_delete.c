#include "http_messages.h"
#include "http_runtime.h"
#include "file_io.h"
#include "json_util.h"
#include "memo_deleted.h"
#include "string_util.h"
#include "time_util.h"

#include <stdio.h>
#include <stdlib.h>

struct c300x_message_delete {
    char path[C300X_MAX_PATH_LEN];
    char id[128];
    char kind[16];
    char entry[C300X_MAX_VOICEMAIL_ID_LEN];
};

static void deleted(const struct c300x_config *config, struct agent_runtime *runtime,
                    const char *id, const char *kind, const char *entry_name)
{
    char body[512], id_json[256], kind_json[48];
    c300x_json_string(id, id_json, sizeof(id_json));
    if (kind) {
        c300x_memo_deleted_add(kind, entry_name);
        voicemail_refresh_watches(&runtime->text_memos);
        voicemail_refresh_watches(&runtime->voice_memos);
        memos_event_dispatch_snapshot(config, runtime, 0);
        c300x_json_string(kind, kind_json, sizeof(kind_json));
    } else {
        voicemail_refresh_watches(&runtime->voicemail);
        voicemail_event_dispatch_snapshot(config, runtime, 0);
    }
    record_agent_write(config, runtime, "memo_delete", kind ? kind : "video_message");
    snprintf(body, sizeof(body), "{\"ok\":true,\"deleted\":true,\"id\":%s%s%s}\n",
             id_json, kind ? ",\"kind\":" : "", kind ? kind_json : "");
    send_json(runtime->http_clients.current->fd, 200, "OK", body);
}

/* Once acknowledged, release the bus worker. Only the original HTTP slot
 * waits for the directory to disappear; never replay the delete command. */
void c300x_message_delete_ack(const struct c300x_config *config, struct agent_runtime *runtime,
                              const char *path, const char *id, const char *kind, const char *entry)
{
    struct c300x_http_client *client = runtime->http_clients.current;
    if (!path || !path_exists(path)) {
        deleted(config, runtime, id, kind, entry);
        return;
    }
    struct c300x_message_delete *pending = calloc(1, sizeof(*pending));
    if (!pending) {
        send_json(client->fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"out_of_memory\"}\n");
        return;
    }
    c300x_copy_string(pending->path, sizeof(pending->path), path);
    c300x_copy_string(pending->id, sizeof(pending->id), id);
    if (kind) {
        c300x_copy_string(pending->kind, sizeof(pending->kind), kind);
        c300x_copy_string(pending->entry, sizeof(pending->entry), entry);
    }
    client->deletion = pending;
    long long now = c300x_monotonic_ms();
    client->deadline = now + 3000;
    client->retry_ms = now + 100;
}

int c300x_message_delete_poll(const struct c300x_config *config, struct agent_runtime *runtime)
{
    struct c300x_http_client *client = runtime->http_clients.current;
    const struct c300x_message_delete *pending = client->deletion;
    long long now = c300x_monotonic_ms();
    if (now < client->retry_ms) return 0;
    if (!path_exists(pending->path)) {
        deleted(config, runtime, pending->id, pending->kind[0] ? pending->kind : NULL, pending->entry);
    } else if (now >= client->deadline) {
        send_json(client->fd, 502, "Bad Gateway", pending->kind[0]
                  ? "{\"ok\":false,\"error\":\"memo_delete_timeout\"}\n"
                  : "{\"ok\":false,\"error\":\"video_message_delete_timeout\"}\n");
    } else {
        client->retry_ms = now + 100 < client->deadline ? now + 100 : client->deadline;
        return 0;
    }
    return 1;
}
