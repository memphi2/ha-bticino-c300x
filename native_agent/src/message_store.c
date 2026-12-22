#include "message_store.h"

#include "file_io.h"
#include "http_util.h"
#include "memo_store.h"
#include "string_util.h"
#include <dirent.h>
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/inotify.h>
#include <time.h>
#include <unistd.h>

#define C300X_MESSAGE_STRUCTURE_MASK (IN_CREATE | IN_DELETE | IN_MOVED_FROM | IN_MOVED_TO | IN_DELETE_SELF | IN_MOVE_SELF)
#define C300X_MESSAGE_WATCH_MASK (C300X_MESSAGE_STRUCTURE_MASK | IN_MODIFY | IN_CLOSE_WRITE | IN_ATTRIB)
int safe_voicemail_entry_name(const char *name)
{
    size_t len;
    if (name == NULL) {
        return 0;
    }
    if (strcmp(name, ".") == 0 || strcmp(name, "..") == 0) {
        return 0;
    }
    len = strlen(name);
    if (len == 0 || len >= C300X_MAX_VOICEMAIL_ID_LEN) {
        return 0;
    }
    for (size_t index = 0; index < len; index++) {
        unsigned char ch = (unsigned char)name[index];
        if (
            (ch >= 'a' && ch <= 'z')
            || (ch >= 'A' && ch <= 'Z')
            || (ch >= '0' && ch <= '9')
            || ch == '_' || ch == '.' || ch == '-'
        ) {
            continue;
        }
        return 0;
    }
    return 1;
}

static const char *video_mime_type_for_name(const char *name)
{
    const char *extension = strrchr(name, '.');
    if (extension == NULL) {
        return "application/octet-stream";
    }
    if (strcasecmp(extension, ".avi") == 0) {
        return "video/x-msvideo";
    }
    if (strcasecmp(extension, ".mkv") == 0) {
        return "video/x-matroska";
    }
    if (strcasecmp(extension, ".mp4") == 0) {
        return "video/mp4";
    }
    return "application/octet-stream";
}

static const char *audio_mime_type_for_name(const char *name)
{
    const char *extension = strrchr(name, '.');
    if (extension == NULL) {
        return "application/octet-stream";
    }
    if (strcasecmp(extension, ".wav") == 0) {
        return "audio/wav";
    }
    if (strcasecmp(extension, ".mp3") == 0) {
        return "audio/mpeg";
    }
    if (strcasecmp(extension, ".ogg") == 0) {
        return "audio/ogg";
    }
    return "application/octet-stream";
}

static int regular_file_info(
    const char *path,
    long long *size,
    int *is_symlink
)
{
    FILE *file;
    long file_size;

    if (is_symlink != NULL) {
        *is_symlink = 0;
    }
    if (size != NULL) {
        *size = 0;
    }
    if (!path_is_symlink(path, is_symlink)) {
        return 0;
    }
    if (is_symlink != NULL && *is_symlink) {
        return 0;
    }
    file = fopen(path, "rb");
    if (file == NULL) {
        return 0;
    }
    if (fseek(file, 0, SEEK_END) != 0) {
        fclose(file);
        return 0;
    }
    file_size = ftell(file);
    fclose(file);
    if (file_size < 0) {
        return 0;
    }
    if (size != NULL) {
        *size = (long long)file_size;
    }
    return 1;
}

int find_answering_message_video(
    const struct voicemail_runtime *voicemail,
    const char *message_id,
    char *path,
    size_t path_len,
    const char **content_type,
    long long *size
)
{
    static const char *filenames[] = {"aswm.avi", "aswm.mkv", "aswm.mp4"};
    char message_dir[C300X_MAX_PATH_LEN];
    char info_path[C300X_MAX_PATH_LEN];
    int is_symlink = 0;

    if (path_len > 0) {
        path[0] = '\0';
    }
    if (content_type != NULL) {
        *content_type = "application/octet-stream";
    }
    if (size != NULL) {
        *size = 0;
    }
    if (
        voicemail == NULL
        || !voicemail->enabled
        || voicemail->root[0] == '\0'
        || !safe_voicemail_entry_name(message_id)
    ) {
        return 0;
    }
    if (!c300x_join_path(message_dir, sizeof(message_dir), voicemail->root, message_id)) {
        return 0;
    }
    if (!path_is_symlink(message_dir, &is_symlink) || is_symlink || !path_is_directory(message_dir)) {
        return 0;
    }
    if (!c300x_join_suffix(info_path, sizeof(info_path), message_dir, "/msg_info.ini") || !path_exists(info_path)) {
        return 0;
    }
    for (size_t index = 0; index < sizeof(filenames) / sizeof(filenames[0]); index++) {
        char candidate[C300X_MAX_PATH_LEN];
        long long candidate_size = 0;
        int file_is_symlink = 0;
        if (!c300x_join_path(candidate, sizeof(candidate), message_dir, filenames[index])) {
            continue;
        }
        if (!regular_file_info(candidate, &candidate_size, &file_is_symlink) || file_is_symlink) {
            continue;
        }
        c300x_copy_string(path, path_len, candidate);
        if (content_type != NULL) {
            *content_type = video_mime_type_for_name(filenames[index]);
        }
        if (size != NULL) {
            *size = candidate_size;
        }
        return 1;
    }
    return 0;
}

int parse_memo_id(
    const char *memo_id,
    char *kind,
    size_t kind_len,
    char *entry_name,
    size_t entry_name_len
)
{
    const char *separator;
    const char *name_start;
    size_t parsed_kind_len;
    size_t parsed_name_len;

    if (kind_len > 0) {
        kind[0] = '\0';
    }
    if (entry_name_len > 0) {
        entry_name[0] = '\0';
    }
    if (memo_id == NULL || memo_id[0] == '\0') {
        return 0;
    }
    separator = strchr(memo_id, '/');
    if (separator == NULL || strchr(separator + 1, '/') != NULL) {
        return 0;
    }
    parsed_kind_len = (size_t)(separator - memo_id);
    name_start = separator + 1;
    parsed_name_len = strlen(name_start);
    if (
        parsed_kind_len == 0
        || parsed_kind_len >= kind_len
        || parsed_name_len == 0
        || parsed_name_len >= entry_name_len
    ) {
        return 0;
    }
    memcpy(kind, memo_id, parsed_kind_len);
    kind[parsed_kind_len] = '\0';
    snprintf(entry_name, entry_name_len, "%s", name_start);
    if (strcmp(kind, "text") != 0 && strcmp(kind, "voice") != 0) {
        return 0;
    }
    return safe_voicemail_entry_name(entry_name);
}

int find_memo_audio(
    const struct voicemail_runtime *memos,
    const char *entry_name,
    char *path,
    size_t path_len,
    const char **content_type,
    long long *size
)
{
    static const char *filenames[] = {"audio.wav", "audio.mp3", "audio.ogg"};
    char memo_dir[C300X_MAX_PATH_LEN];
    char info_path[C300X_MAX_PATH_LEN];
    int is_symlink = 0;

    if (path_len > 0) {
        path[0] = '\0';
    }
    if (content_type != NULL) {
        *content_type = "application/octet-stream";
    }
    if (size != NULL) {
        *size = 0;
    }
    if (
        memos == NULL
        || !memos->enabled
        || memos->root[0] == '\0'
        || !safe_voicemail_entry_name(entry_name)
    ) {
        return 0;
    }
    if (!c300x_join_path(memo_dir, sizeof(memo_dir), memos->root, entry_name)) {
        return 0;
    }
    if (!path_is_symlink(memo_dir, &is_symlink) || is_symlink || !path_is_directory(memo_dir)) {
        return 0;
    }
    if (!c300x_join_suffix(info_path, sizeof(info_path), memo_dir, "/msg_info.ini") || !path_exists(info_path)) {
        return 0;
    }
    for (size_t index = 0; index < sizeof(filenames) / sizeof(filenames[0]); index++) {
        char candidate[C300X_MAX_PATH_LEN];
        long long candidate_size = 0;
        int file_is_symlink = 0;
        if (!c300x_join_path(candidate, sizeof(candidate), memo_dir, filenames[index])) {
            continue;
        }
        if (!regular_file_info(candidate, &candidate_size, &file_is_symlink) || file_is_symlink) {
            continue;
        }
        c300x_copy_string(path, path_len, candidate);
        if (content_type != NULL) {
            *content_type = audio_mime_type_for_name(filenames[index]);
        }
        if (size != NULL) {
            *size = candidate_size;
        }
        return 1;
    }
    return 0;
}

int entry_number_from_prefixed_name(const char *name, const char *prefix, int *number)
{
    const char *digits;
    char *endptr = NULL;
    long parsed;
    size_t prefix_len;

    if (number != NULL) {
        *number = 0;
    }
    if (name == NULL || prefix == NULL || number == NULL) {
        return 0;
    }
    prefix_len = strlen(prefix);
    if (strncmp(name, prefix, prefix_len) != 0 || name[prefix_len] == '\0') {
        return 0;
    }
    digits = name + prefix_len;
    errno = 0;
    parsed = strtol(digits, &endptr, 10);
    if (errno != 0 || endptr == digits || *endptr != '\0' || parsed <= 0 || parsed > INT_MAX) {
        return 0;
    }
    *number = (int)parsed;
    return 1;
}

static void iso_time_from_unix(long long unix_time, char *out, size_t out_len)
{
    time_t now;
    struct tm tm_value;

    if (out_len == 0) {
        return;
    }
    out[0] = '\0';
    if (unix_time <= 0) {
        return;
    }
    now = (time_t)unix_time;
    if (gmtime_r(&now, &tm_value) == NULL) {
        return;
    }
    strftime(out, out_len, "%Y-%m-%dT%H:%M:%SZ", &tm_value);
}

static void voicemail_insert_sorted(
    struct voicemail_snapshot *snapshot,
    const struct voicemail_message *message,
    int max_messages
)
{
    int position = snapshot->message_count;
    if (position < max_messages) {
        snapshot->message_count++;
    } else if (message->timestamp <= snapshot->messages[max_messages - 1].timestamp) {
        return;
    } else {
        position = max_messages - 1;
    }
    snapshot->messages[position] = *message;
    while (
        position > 0
        && snapshot->messages[position].timestamp > snapshot->messages[position - 1].timestamp
    ) {
        struct voicemail_message tmp = snapshot->messages[position - 1];
        snapshot->messages[position - 1] = snapshot->messages[position];
        snapshot->messages[position] = tmp;
        position--;
    }
}

void message_collection_read_snapshot(
    const struct voicemail_runtime *voicemail,
    const char *kind,
    struct voicemail_snapshot *snapshot
)
{
    DIR *root_dir;
    struct dirent *entry;
    int max_messages = voicemail->max_messages;

    memset(snapshot, 0, sizeof(*snapshot));
    snapshot->available = voicemail->enabled;
    if (!voicemail->enabled) {
        snprintf(snapshot->reason, sizeof(snapshot->reason), "disabled");
        return;
    }
    if (max_messages <= 0 || max_messages > C300X_MAX_VOICEMAIL_MESSAGES) {
        max_messages = C300X_MAX_VOICEMAIL_MESSAGES;
    }
    if (!path_is_directory(voicemail->root)) {
        snapshot->available = 0;
        snprintf(snapshot->reason, sizeof(snapshot->reason), "messages_dir_missing");
        return;
    }
    root_dir = opendir(voicemail->root);
    if (root_dir == NULL) {
        snapshot->available = 0;
        snprintf(snapshot->reason, sizeof(snapshot->reason), "messages_read_failed");
        return;
    }
    while ((entry = readdir(root_dir)) != NULL) {
        struct voicemail_message message;
        DIR *message_directory;
        char message_dir[C300X_MAX_PATH_LEN];
        char info_path[C300X_MAX_PATH_LEN];
        char thumbnail_path[C300X_MAX_PATH_LEN];
        char video_path[C300X_MAX_PATH_LEN];
        const char *video_mime_type = "application/octet-stream";
        long long video_size = 0;
        char audio_path[C300X_MAX_PATH_LEN];
        const char *audio_mime_type = "application/octet-stream";
        long long audio_size = 0;

        if (!safe_voicemail_entry_name(entry->d_name)) {
            continue;
        }
        if (!c300x_join_path(message_dir, sizeof(message_dir), voicemail->root, entry->d_name)) {
            continue;
        }
        message_directory = opendir(message_dir);
        if (message_directory == NULL) {
            continue;
        }
        closedir(message_directory);
        if (!c300x_join_suffix(info_path, sizeof(info_path), message_dir, "/msg_info.ini")) {
            continue;
        }
        if (!path_exists(info_path)) {
            continue;
        }
        memset(&message, 0, sizeof(message));
        {
            size_t entry_name_len = strlen(entry->d_name);
            if (entry_name_len >= sizeof(message.id)) {
                continue;
            }
            memcpy(message.id, entry->d_name, entry_name_len + 1);
        }
        c300x_copy_string(message.kind, sizeof(message.kind), kind);
        c300x_copy_string(message.dir_path, sizeof(message.dir_path), message_dir);
        c300x_read_voicemail_info(
            info_path,
            &message.read,
            message.date,
            sizeof(message.date),
            &message.unix_time
        );
        if (c300x_join_suffix(thumbnail_path, sizeof(thumbnail_path), message_dir, "/aswm.jpg")) {
            message.has_thumbnail = path_exists(thumbnail_path);
        }
        if (find_answering_message_video(
            voicemail,
            entry->d_name,
            video_path,
            sizeof(video_path),
            &video_mime_type,
            &video_size
        )) {
            message.has_video = 1;
            c300x_copy_string(message.video_mime_type, sizeof(message.video_mime_type), video_mime_type);
            message.video_size = video_size;
        }
        if (c300x_join_suffix(thumbnail_path, sizeof(thumbnail_path), message_dir, "/message.txt")) {
            message.has_text = path_exists(thumbnail_path);
            if (message.has_text && strcmp(message.kind, "text") == 0) {
                (void)read_bounded_text_file(
                    thumbnail_path,
                    message.text,
                    sizeof(message.text),
                    &message.text_truncated
                );
            }
        }
        if (
            strcmp(message.kind, "voice") == 0
            && find_memo_audio(
                voicemail,
                entry->d_name,
                audio_path,
                sizeof(audio_path),
                &audio_mime_type,
                &audio_size
            )
        ) {
            message.has_audio = 1;
            c300x_copy_string(message.audio_mime_type, sizeof(message.audio_mime_type), audio_mime_type);
            message.audio_size = audio_size;
        } else if (c300x_join_suffix(thumbnail_path, sizeof(thumbnail_path), message_dir, "/audio.wav")) {
            message.has_audio = path_exists(thumbnail_path);
            if (message.has_audio) {
                c300x_copy_string(message.audio_mime_type, sizeof(message.audio_mime_type), "audio/wav");
            }
        }
        message.timestamp = message.unix_time > 0 ? message.unix_time : 0;
        iso_time_from_unix(message.unix_time, message.iso_time, sizeof(message.iso_time));
        voicemail_insert_sorted(snapshot, &message, max_messages);
    }
    closedir(root_dir);

    snapshot->total = snapshot->message_count;
    for (int index = 0; index < snapshot->message_count; index++) {
        if (snapshot->messages[index].read == 0) {
            snapshot->unread++;
        } else if (snapshot->messages[index].read == 1) {
            snapshot->read++;
        }
        if (strcmp(snapshot->messages[index].kind, "text") == 0) {
            snapshot->text_total++;
        } else if (strcmp(snapshot->messages[index].kind, "voice") == 0) {
            snapshot->voice_total++;
        }
    }
    if (snapshot->message_count > 0) {
        if (snapshot->messages[0].iso_time[0] != '\0') {
            snprintf(snapshot->newest_at, sizeof(snapshot->newest_at), "%s", snapshot->messages[0].iso_time);
        } else if (snapshot->messages[0].date[0] != '\0') {
            snprintf(snapshot->newest_at, sizeof(snapshot->newest_at), "%s", snapshot->messages[0].date);
        }
    }
}

void voicemail_read_snapshot(
    const struct voicemail_runtime *voicemail,
    struct voicemail_snapshot *snapshot
)
{
    message_collection_read_snapshot(voicemail, "", snapshot);
}

static unsigned long long signature_hash_bytes(unsigned long long hash, const void *ptr, size_t len)
{
    const unsigned char *data = (const unsigned char *)ptr;
    for (size_t index = 0; index < len; index++) {
        hash ^= (unsigned long long)data[index];
        hash *= 1099511628211ULL;
    }
    return hash;
}

unsigned long long voicemail_signature(const struct voicemail_snapshot *snapshot)
{
    unsigned long long hash = 1469598103934665603ULL;
    hash = signature_hash_bytes(hash, &snapshot->total, sizeof(snapshot->total));
    hash = signature_hash_bytes(hash, &snapshot->unread, sizeof(snapshot->unread));
    hash = signature_hash_bytes(hash, &snapshot->read, sizeof(snapshot->read));
    hash = signature_hash_bytes(hash, snapshot->newest_at, strlen(snapshot->newest_at));
    for (int index = 0; index < snapshot->message_count; index++) {
        const struct voicemail_message *message = &snapshot->messages[index];
        hash = signature_hash_bytes(hash, message->id, strlen(message->id));
        hash = signature_hash_bytes(hash, &message->read, sizeof(message->read));
        hash = signature_hash_bytes(hash, &message->unix_time, sizeof(message->unix_time));
        hash = signature_hash_bytes(hash, &message->has_thumbnail, sizeof(message->has_thumbnail));
        hash = signature_hash_bytes(hash, &message->has_video, sizeof(message->has_video));
        hash = signature_hash_bytes(hash, message->video_mime_type, strlen(message->video_mime_type));
        hash = signature_hash_bytes(hash, &message->video_size, sizeof(message->video_size));
        hash = signature_hash_bytes(hash, &message->has_text, sizeof(message->has_text));
        hash = signature_hash_bytes(hash, &message->has_audio, sizeof(message->has_audio));
        hash = signature_hash_bytes(hash, message->audio_mime_type, strlen(message->audio_mime_type));
        hash = signature_hash_bytes(hash, &message->audio_size, sizeof(message->audio_size));
        hash = signature_hash_bytes(hash, &message->text_truncated, sizeof(message->text_truncated));
        hash = signature_hash_bytes(hash, message->text, strlen(message->text));
    }
    return hash;
}

void drain_inotify_events(int fd)
{
    char buffer[4096];

    if (fd < 0) {
        return;
    }
    for (;;) {
        ssize_t read_size = read(fd, buffer, sizeof(buffer));
        if (read_size > 0) {
            continue;
        }
        if (read_size < 0 && errno == EINTR) {
            continue;
        }
        if (read_size < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
            return;
        }
        return;
    }
}

int read_inotify_change_events(const struct voicemail_runtime *store, int *structure_changed)
{
    char buffer[4096];
    int changed = 0;
    const char *child = NULL;
    size_t child_len = 0;
    /* While the store is absent the only watch is its nearest existing
     * ancestor. Only the next path component can bring the store back. */
    if (store->watch_count == 1 && store->watches[0].is_root
        && strcmp(store->watches[0].path, store->root) != 0) {
        child = store->root + strlen(store->watches[0].path);
        child += strspn(child, "/");
        child_len = strcspn(child, "/");
    }
    *structure_changed = 0;
    for (;;) {
        ssize_t read_size = read(store->inotify_fd, buffer, sizeof(buffer));
        size_t offset = 0;

        if (read_size > 0) {
            while (offset + sizeof(struct inotify_event) <= (size_t)read_size) {
                const struct inotify_event *event = (const struct inotify_event *)(const void *)(buffer + offset);
                offset += sizeof(struct inotify_event) + event->len;
                if (event->mask & IN_IGNORED) continue; /* Our own watch removal. */
                if (child && event->len && (strlen(event->name) != child_len
                    || memcmp(child, event->name, child_len) != 0)) continue;
                changed = 1;
                if (child || (event->mask & (C300X_MESSAGE_STRUCTURE_MASK | IN_Q_OVERFLOW))) {
                    *structure_changed = 1;
                }
            }
            continue;
        }
        if (read_size < 0 && errno == EINTR) {
            continue;
        }
        if (read_size < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
            break;
        }
        break;
    }
    return changed;
}

static void voicemail_clear_watches(struct voicemail_runtime *voicemail)
{
    for (int index = 0; index < voicemail->watch_count; index++) {
        if (voicemail->watches[index].wd >= 0) {
            (void)inotify_rm_watch(voicemail->inotify_fd, voicemail->watches[index].wd);
        }
    }
    voicemail->watch_count = 0;
}

static void voicemail_add_watch(struct voicemail_runtime *voicemail, const char *path, int is_root)
{
    int wd;
    uint32_t mask;

    if (voicemail->inotify_fd < 0 || voicemail->watch_count >= C300X_MAX_VOICEMAIL_WATCHES) {
        return;
    }
    mask = is_root && strcmp(path, voicemail->root) != 0
        ? C300X_MESSAGE_STRUCTURE_MASK | IN_ATTRIB : C300X_MESSAGE_WATCH_MASK;
    wd = inotify_add_watch(voicemail->inotify_fd, path, mask);
    if (wd < 0) {
        return;
    }
    voicemail->watches[voicemail->watch_count].wd = wd;
    voicemail->watches[voicemail->watch_count].is_root = is_root;
    snprintf(voicemail->watches[voicemail->watch_count].path, sizeof(voicemail->watches[0].path), "%s", path);
    voicemail->watch_count++;
}

static void voicemail_add_entry_dir_watches(struct voicemail_runtime *voicemail)
{
    DIR *root_dir;
    struct dirent *entry;

    if (voicemail->inotify_fd < 0 || !path_is_directory(voicemail->root)) {
        return;
    }
    root_dir = opendir(voicemail->root);
    if (root_dir == NULL) {
        return;
    }
    while ((entry = readdir(root_dir)) != NULL) {
        char entry_dir[C300X_MAX_PATH_LEN];

        if (!safe_voicemail_entry_name(entry->d_name)) {
            continue;
        }
        if (!c300x_join_path(entry_dir, sizeof(entry_dir), voicemail->root, entry->d_name)) {
            continue;
        }
        if (!path_is_directory(entry_dir)) {
            continue;
        }
        voicemail_add_watch(voicemail, entry_dir, 0);
    }
    closedir(root_dir);
}

void voicemail_refresh_watches(struct voicemail_runtime *voicemail)
{
    char candidate[C300X_MAX_PATH_LEN];
    int root_available;

    if (voicemail->inotify_fd < 0) {
        return;
    }
    voicemail_clear_watches(voicemail);
    root_available = path_is_directory(voicemail->root);
    if (root_available) {
        voicemail_add_watch(voicemail, voicemail->root, 1);
    } else if (snprintf(candidate, sizeof(candidate), "%s", voicemail->root) < (int)sizeof(candidate)) {
        while (path_parent_inplace(candidate)) {
            if (path_is_directory(candidate)) {
                voicemail_add_watch(voicemail, candidate, 1);
                break;
            }
        }
    }
    if (!voicemail->watch_enabled || !root_available) {
        return;
    }
    voicemail_add_entry_dir_watches(voicemail);
    drain_inotify_events(voicemail->inotify_fd);
}

void voicemail_close(struct voicemail_runtime *voicemail)
{
    if (voicemail->inotify_fd < 0) {
        return;
    }
    voicemail_clear_watches(voicemail);
    close(voicemail->inotify_fd);
    voicemail->inotify_fd = -1;
}

void voicemail_runtime_init(
    struct voicemail_runtime *voicemail,
    int enabled,
    int watch_enabled,
    int max_messages,
    const char *root,
    const char *kind
)
{
    struct voicemail_snapshot *snapshot;

    memset(voicemail, 0, sizeof(*voicemail));
    voicemail->enabled = enabled;
    voicemail->watch_enabled = watch_enabled;
    voicemail->max_messages = max_messages;
    if (voicemail->max_messages <= 0 || voicemail->max_messages > C300X_MAX_VOICEMAIL_MESSAGES) {
        voicemail->max_messages = C300X_MAX_VOICEMAIL_MESSAGES;
    }
    snprintf(voicemail->root, sizeof(voicemail->root), "%s", root != NULL ? root : "");
    voicemail->inotify_fd = -1;

    snapshot = calloc(1, sizeof(*snapshot));
    if (snapshot != NULL) {
        message_collection_read_snapshot(voicemail, kind, snapshot);
        (void)c300x_setting_observe(
            &voicemail->content_state, snapshot->available, voicemail_signature(snapshot)
        );
        free(snapshot);
    }
    if (!voicemail->watch_enabled) {
        return;
    }
#ifdef IN_CLOEXEC
    voicemail->inotify_fd = inotify_init1(IN_NONBLOCK | IN_CLOEXEC);
#else
    voicemail->inotify_fd = inotify_init();
#endif
    if (voicemail->inotify_fd < 0) {
        return;
    }
#ifndef IN_CLOEXEC
    set_fd_nonblocking(voicemail->inotify_fd);
#endif
    voicemail_refresh_watches(voicemail);
}
