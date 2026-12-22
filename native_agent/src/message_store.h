#ifndef C300X_MESSAGE_STORE_H
#define C300X_MESSAGE_STORE_H

#include "c300x_agent.h"
#include "setting_state.h"
#include <stddef.h>

#define C300X_MAX_VOICEMAIL_WATCHES (C300X_MAX_VOICEMAIL_MESSAGES + 1)
#define C300X_MAX_VOICEMAIL_DATE_LEN 64
#define C300X_MAX_VOICEMAIL_REASON_LEN 48
struct voicemail_message {
    char id[C300X_MAX_VOICEMAIL_ID_LEN];
    char kind[16];
    int read;
    char date[C300X_MAX_VOICEMAIL_DATE_LEN];
    long long unix_time;
    char iso_time[40];
    int has_thumbnail;
    int has_video;
    char video_mime_type[32];
    long long video_size;
    int has_text;
    int has_audio;
    char audio_mime_type[32];
    long long audio_size;
    int text_truncated;
    long long timestamp;
    char dir_path[C300X_MAX_PATH_LEN];
    char text[C300X_MAX_MEMO_TEXT_LEN + 1];
};
struct voicemail_snapshot {
    int available;
    char reason[C300X_MAX_VOICEMAIL_REASON_LEN];
    int total;
    int unread;
    int read;
    int text_total;
    int voice_total;
    char newest_at[C300X_MAX_VOICEMAIL_DATE_LEN];
    int message_count;
    struct voicemail_message messages[C300X_MAX_VOICEMAIL_MESSAGES];
};
struct voicemail_watch {
    int wd;
    int is_root;
    char path[C300X_MAX_PATH_LEN];
};
struct voicemail_runtime {
    int enabled;
    int watch_enabled;
    int max_messages;
    char root[C300X_MAX_PATH_LEN];
    int inotify_fd;
    int watch_count;
    struct voicemail_watch watches[C300X_MAX_VOICEMAIL_WATCHES];
    struct c300x_setting_state content_state;
};

int safe_voicemail_entry_name(const char *name);
int find_answering_message_video(
    const struct voicemail_runtime *voicemail,
    const char *message_id,
    char *path,
    size_t path_len,
    const char **content_type,
    long long *size
);
int parse_memo_id(
    const char *memo_id,
    char *kind,
    size_t kind_len,
    char *entry_name,
    size_t entry_name_len
);
int find_memo_audio(
    const struct voicemail_runtime *memos,
    const char *entry_name,
    char *path,
    size_t path_len,
    const char **content_type,
    long long *size
);
int entry_number_from_prefixed_name(const char *name, const char *prefix, int *number);
void message_collection_read_snapshot(
    const struct voicemail_runtime *voicemail,
    const char *kind,
    struct voicemail_snapshot *snapshot
);
void voicemail_read_snapshot(
    const struct voicemail_runtime *voicemail,
    struct voicemail_snapshot *snapshot
);
unsigned long long voicemail_signature(const struct voicemail_snapshot *snapshot);
void drain_inotify_events(int fd);
int read_inotify_change_events(const struct voicemail_runtime *store, int *structure_changed);
void voicemail_refresh_watches(struct voicemail_runtime *voicemail);
void voicemail_close(struct voicemail_runtime *voicemail);
void voicemail_runtime_init(
    struct voicemail_runtime *voicemail,
    int enabled,
    int watch_enabled,
    int max_messages,
    const char *root,
    const char *kind
);

#endif
