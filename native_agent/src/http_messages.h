#ifndef C300X_HTTP_MESSAGES_H
#define C300X_HTTP_MESSAGES_H

struct agent_runtime;
struct c300x_config;
struct request;
struct voicemail_runtime;

void c300x_message_delete_ack(const struct c300x_config *config, struct agent_runtime *runtime,
                              const char *path, const char *id, const char *kind, const char *entry);
int c300x_message_delete_poll(const struct c300x_config *config, struct agent_runtime *runtime);
void voicemail_init(struct agent_runtime *runtime, const struct c300x_config *config);
void memos_init(struct agent_runtime *runtime, const struct c300x_config *config);
void voicemail_event_dispatch_snapshot(
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    int force
);
void memos_event_dispatch_snapshot(
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    int force
);
void handle_memos_inotify(
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    struct voicemail_runtime *memos
);
void handle_voicemail_inotify(
    const struct c300x_config *config,
    struct agent_runtime *runtime
);
void handle_answering_get(int client_fd, const struct c300x_config *config);
void handle_answering_messages_get(int client_fd, const struct c300x_config *config, struct agent_runtime *runtime);
void handle_answering_message_video_get(
    int client_fd,
    struct agent_runtime *runtime,
    const char *message_id
);
void handle_answering_message_delete(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
);
void handle_memos_get(int client_fd, const struct agent_runtime *runtime);
void handle_memo_audio_get(
    int client_fd,
    struct agent_runtime *runtime,
    const char *memo_entry_name
);
void handle_text_memo_create(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
);
void handle_memos_delete(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
);
void handle_answering_post(
    int client_fd,
    const struct c300x_config *config,
    const struct request *request
);

#endif
