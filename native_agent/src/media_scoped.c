#include "media_scoped.h"

#include "camera_catalog.h"
#include "media_default_route.h"
#include "media_sip.h"
#include "outdoor_units.h"
#include "time_util.h"
#include "unit_media.h"
#include <arpa/inet.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <unistd.h>

#define UNITS "/outdoor-units/"
#define CAMERAS "/cameras/"

/* Reserve an exclusive loopback RTP/RTCP pair for this dialog. Neither
 * socket ever receives the fixed-port station relay used by generic RTSP. */
int c300x_scoped_ports(int *rtp, int *rtcp)
{
    for (int i = 0; i < 32; ++i) {
        struct sockaddr_in local = {.sin_family=AF_INET, .sin_addr.s_addr=htonl(INADDR_LOOPBACK)};
        socklen_t size = sizeof(local);
        int a = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0);
        int b = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0);
        if (a >= 0 && b >= 0 && !bind(a, (struct sockaddr *)&local, size)
            && !getsockname(a, (struct sockaddr *)&local, &size)) {
            int port = ntohs(local.sin_port);
            local.sin_port = htons((uint16_t)(port ^ 1));
            if (!bind(b, (struct sockaddr *)&local, size)) {
                *rtp = port & 1 ? b : a;
                *rtcp = port & 1 ? a : b;
                return port & ~1;
            }
        }
        if (a >= 0) close(a);
        if (b >= 0) close(b);
        if (a < 0 || b < 0) break;
    }
    return 0;
}

int c300x_scoped_talk_path(const char *path)
{
    return path && !strncmp(path, UNITS, sizeof(UNITS)-1);
}

int c300x_scoped_invite_reply(const char *response, const char *call_id)
{
    char id[160], seq[40];
    c300x_media_sip_header_value(response, "Call-ID:", id, sizeof(id));
    c300x_media_sip_header_value(response, "CSeq:", seq, sizeof(seq));
    return !strcmp(id, call_id) && !strcmp(seq, "21 INVITE");
}

/* Only the single offered policy, with its 30-byte key and no session
 * parameters. The key decoder separately validates the base64 bytes. */
static int scoped_sdes_selected(const char *section)
{
    int found = 0;
    const char *next;
    for (const char *line = section + 2; *line; line = next + 2) {
        if (line != section + 2 && !strncmp(line, "m=", 2)) break;
        next = strstr(line, "\r\n");
        if (!next) return 0;
        if (!strncasecmp(line, "a=crypto:", 9)) {
            if (found || (size_t)(next - line) != sizeof(C300X_SCOPED_SDES) - 1 + 40
                || strncmp(line, C300X_SCOPED_SDES, sizeof(C300X_SCOPED_SDES) - 1)) return 0;
            found = 1;
        }
    }
    return found;
}

int c300x_scoped_answer(const char *response)
{
    const char *audio = strstr(response, "\r\nm=audio ");
    const char *video = strstr(response, "\r\nm=video ");
    const char *end = video ? strstr(video+2, "\r\nm=") : NULL;
    int port = 0, used = 0;
    if (!audio || !scoped_sdes_selected(audio)
        || sscanf(audio, " m=audio %d RTP/SAVP%n", &port, &used) != 1
        || !used || audio[used] != ' ' || port <= 0 || port > 65535) return 0;
    /* liblinphone declines a stream the station did not enable with port 0. */
    if (!video || (sscanf(video, " m=video %d", &port) == 1 && port == 0)) return 2;
    used = 0;
    if (!scoped_sdes_selected(video) || sscanf(video, " m=video %d RTP/SAVP 98%n", &port, &used) != 1
        || !used || port <= 0 || port > 65535 || strncmp(video+used, "\r\n", 2)) return 0;
    const char *map = strstr(video, "\r\na=rtpmap:98 H264/90000\r\n");
    return map && (!end || map < end);
}

const char *c300x_scoped_path(const char *uri)
{
    const char *path = strncmp(uri, "rtsp://", 7) == 0 ? strchr(uri+7, '/') : uri;
    if (!path) return NULL;
    return strncmp(path, UNITS, sizeof(UNITS)-1) == 0 || strncmp(path, CAMERAS, sizeof(CAMERAS)-1) == 0
        || !strcmp(path, "/outdoor-units") || !strcmp(path, "/cameras") ? path : NULL;
}

/* *video: the unit's media (unit_media.h), 1 for a camera path; unit: its id. */
static int resolve(const struct c300x_config *config, const char *path, char *target, char *unit_dial, int *video,
                   char unit[C300X_UNIT_WHERE_LEN])
{
    unit_dial[0] = unit[0] = 0;
    *video = 1;
    int camera = !strncmp(path, CAMERAS, sizeof(CAMERAS)-1);
    if (!config || !config->video_enabled || (!camera && strncmp(path, UNITS, sizeof(UNITS)-1))) return 0;
    const char *id = path + (camera ? sizeof(CAMERAS)-1 : sizeof(UNITS)-1);
    const char *suffix = strchr(id, '/');
    if (!suffix || strcmp(suffix, "/video") || suffix == id || suffix-id >= C300X_MEDIA_TARGET_LEN) return 0;
    char key[C300X_MEDIA_TARGET_LEN];
    snprintf(key, sizeof(key), "%.*s", (int)(suffix-id), id);
    if (camera) {
        struct c300x_camera_catalog catalog = {0};
        if (!c300x_camera_firmware_supported() || !c300x_camera_catalog_refresh(&catalog, 1)) return 0;
        for (unsigned i = 0; i < catalog.count; i++) {
            if (!strcmp(key, catalog.items[i].id) && c300x_media_devaddr_valid(catalog.items[i].where)) {
                strcpy(target, key);
                return 1;
            }
        }
        return 0;
    }
    struct c300x_outdoor_units units = {0};
    char seen[C300X_UNIT_PATH_LEN];
    c300x_outdoor_units_load(&units, C300X_ARCHIVE_XML_PATH, C300X_CONF_XML_PATH,
                             config->video_sip_devaddr);
    c300x_unit_state_path(config, "outdoor-units-seen", seen, sizeof(seen));
    c300x_outdoor_units_load_seen(&units, seen);
    int i = c300x_outdoor_units_find_id(&units, key);
    const char *dial = c300x_unit_stream_dial(config, &units, i);
    if (!dial) return 0;
    c300x_unit_state_path(config, C300X_UNIT_MEDIA_FILE, seen, sizeof(seen));
    *video = c300x_unit_media_get(seen, units.items[i].id);
    strcpy(unit, units.items[i].id);
    strcpy(unit_dial, dial);
    strcpy(target, units.items[i].where);
    return 1;
}

int c300x_scoped_resolve(const struct c300x_config *config, const char *path, char *target, char *unit_dial)
{
    char unit[C300X_UNIT_WHERE_LEN];
    int video;
    return resolve(config, path, target, unit_dial, &video, unit);
}

/* A failed PLAY can trigger an immediate reconnect. Refuse DESCRIBE during
 * the pause so the client backs off before opening tracks or calling again.
 * Only a real start failure starts the clock, never a retry. */
static int retry_seconds(media_bridge_t *bridge, const char *path, bool failed)
{
    pthread_mutex_lock(&bridge->mutex);
    long long now = c300x_monotonic_ms(), left = 0;
    size_t slot = 0;
    for (size_t i = 0; i < sizeof(bridge->scoped_retry) / sizeof(bridge->scoped_retry[0]); ++i) {
        if (!strcmp(bridge->scoped_retry[i].path, path)) {
            slot = i;
            left = bridge->scoped_retry[i].until_ms - now;
            break;
        }
        if (bridge->scoped_retry[i].until_ms < bridge->scoped_retry[slot].until_ms) slot = i;
    }
    if (failed) {
        snprintf(bridge->scoped_retry[slot].path, sizeof(bridge->scoped_retry[slot].path), "%s", path);
        bridge->scoped_retry[slot].until_ms = now + 5000;
    }
    pthread_mutex_unlock(&bridge->mutex);
    return left > 0 ? (int)((left + 999) / 1000) : 0;
}

int c300x_scoped_request(struct c300x_scoped_view *v, media_bridge_t *bridge,
                         struct c300x_rtsp_writer *writer, int fd, const char *method,
                         const char *uri, const char *cseq, const char *transport,
                         int (*play)(struct c300x_scoped_view *, int, char *))
{
    const struct c300x_config *config = bridge->config;
    char reason[C300X_SCOPED_REASON_LEN] = "scoped_invalid_play";
    const char *path = c300x_scoped_path(uri);
    char headers[768] = "", target[C300X_MEDIA_TARGET_LEN], dial[C300X_MEDIA_DEVADDR_LEN], unit[C300X_UNIT_WHERE_LEN];
    const char *sdp = NULL;
    int code = 404, done = 0, retry = 0, video = 1;
    bool describe = path && !v->path[0] && !strcmp(method, "DESCRIBE");
    int wait = describe ? retry_seconds(bridge, path, false) : 0;
    if (wait) {
        snprintf(headers, sizeof(headers), "Retry-After: %d\r\n", wait);
        rtsp_note_describe_reject(bridge, "scoped_retry_wait");
        code = 503;
    } else if (describe && resolve(config, path, v->target, v->unit_dial, &video, v->unit)) {
        strcpy(v->path, path); /* resolve bounds the id and requires the exact suffix. */
        snprintf(headers, sizeof(headers), "Content-Type: application/sdp\r\nContent-Base: %s/\r\n", uri);
        /* Unknown is offered with video: the station's answer tells, and the view then goes on without. */
        v->audio_only = video == 0 && c300x_scoped_talk_path(path);
        sdp = v->audio_only ? C300X_SCOPED_AUDIO_TALK_SDP
            : c300x_scoped_talk_path(path) ? C300X_SCOPED_TALK_SDP : C300X_SCOPED_SDP;
        code = 200;
    } else if (path && v->path[0] && !strncmp(v->path, path, strlen(v->path))) {
        const char *tail = path + strlen(v->path);
        int aggregate = !*tail || !strcmp(tail, "/");
        int track = !strcmp(tail, "/streamid=1") && !v->audio_only ? 1 : !strcmp(tail, "/streamid=0") ? 2
            : !strcmp(tail, "/streamid=2") && c300x_scoped_talk_path(v->path) ? 4 : 0;
        if (!strcmp(method, "SETUP") && track && !(v->setup & track) && !v->playing) {
            code = 461;
            int channel = parse_interleaved_channel(transport), apart = 1;
            int *channels[] = {&v->channel, &v->audio_channel, &v->back_channel};
            for (int i = 0; i < 3; ++i)
                if ((v->setup & (1 << i)) && abs(channel - *channels[i]) < 2) apart = 0;
            if (strstr(transport, "RTP/AVP/TCP") && channel >= 0 && channel <= 254 && apart) {
                snprintf(headers, sizeof(headers), "Transport: RTP/AVP/TCP;unicast;interleaved=%d-%d\r\n"
                         "Session: u%lu;timeout=60\r\n", channel, channel+1, v->owner);
                v->setup |= track;
                *channels[track >> 1] = channel;
                code = 200;
            }
            /* ffmpeg (HomeKit) asks for UDP first and, refused, again over TCP on this connection. */
            retry = !strstr(transport, "RTP/AVP/TCP");
        } else if (aggregate && v->setup) {
            snprintf(headers, sizeof(headers), "Session: u%lu\r\n", v->owner);
            bool receive_track = (v->setup & 1) || (v->unit[0] && (v->setup & 2));
            if (!strcmp(method, "PLAY") && !v->playing && receive_track) {
                if (resolve(config, v->path, target, dial, &video, unit) && !strcmp(target, v->target) && !strcmp(dial, v->unit_dial))
                    code = play(v, fd, reason) ? 200 : 503;
                else strcpy(reason, "scoped_source_unavailable");
            } else if (!strcmp(method, "GET_PARAMETER")) code = 200;
            else if (!strcmp(method, "TEARDOWN")) {
                c300x_rtsp_writer_end_media(writer);
                done = 1;
                code = 200;
            }
        }
    }
    if (code != 200 && !strcmp(method, "PLAY")) {
        if (!strncmp(reason, "scoped_sip_", 11) || !strcmp(reason, "scoped_sdp_unusable"))
            retry_seconds(bridge, v->path, true);
        rtsp_note_play_failure(bridge, reason);
    }
    send_rtsp_response(writer, fd, code, cseq, headers, sdp);
    return (code == 200 || retry) && !done;
}

bool c300x_scoped_mark_played(const struct c300x_scoped_view *v, media_bridge_t *b, int slot_index, int fd)
{
    pthread_mutex_lock(&b->mutex);
    rtsp_client_slot_t *s = c300x_rtsp_client_slot_for_fd(b->rtsp_clients, slot_index, fd);
    bool ok = s && !s->parked && v->owner == b->scoped_owner && v->generation == b->media_generation;
    if (ok) {
        s->video_interleaved_channel = v->setup & 1 ? v->channel : -1;
        s->audio_interleaved_channel = v->audio_channel;
        s->scoped_audio = (v->setup & 2) != 0;
        /* The view's owner talks like a station path client; interleaved frames are read only after this. */
        s->transport_tcp = true;
        s->backchannel_enabled = (v->setup & 4) != 0;
        s->backchannel_interleaved_channel = s->backchannel_enabled ? v->back_channel : -1;
        s->played = true;
    }
    pthread_mutex_unlock(&b->mutex);
    return ok;
}
