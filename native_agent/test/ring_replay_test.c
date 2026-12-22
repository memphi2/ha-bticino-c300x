/* Exercise the agent event loop and media bridge with a loopback SIP peer. */
#include <assert.h>
#include <dlfcn.h>
#include <stdatomic.h>
#include "../src/view_start_failure.h"
#include "../src/http.c"
#include "../src/device_media.h"
#include "../src/device_user.h"
#include "../src/media_sip.h"
#include "../src/media_sip_io.h"
#include "../src/media_gop_cache.h"
#include "../src/media_rtsp_io.h"
#include "../src/media_unit.h"
#include "../src/media_view_source.h"
#include "../src/media_srtp_abi.h"
#include "../src/call_keepalive.h"
#include "call_json_test.h"

#define SIP_BUFFER_SIZE 8192

#define WAIT_MS 4000

/* The agent's ring leg waits AGENT_RING_REPLY_SECONDS for the 200 to its
 * REGISTER and tries again AGENT_RING_RETRY_SECONDS later; the build passes both
 * from media_bridge.c. A loaded host can miss the first answer, so the start
 * waits for one lost attempt, the pause and the next attempt's answer. */
#if !defined(AGENT_RING_REPLY_SECONDS) || !defined(AGENT_RING_RETRY_SECONDS)
#error "build with the agent's -DAGENT_RING_REPLY_SECONDS and -DAGENT_RING_RETRY_SECONDS"
#endif
#define RING_REGISTERED_WAIT_MS ((AGENT_RING_REPLY_SECONDS + AGENT_RING_RETRY_SECONDS) * 1000 + WAIT_MS)

/* ---- stubs for device-only functions (linked with --wrap) ---- */

static int route_gate_replay;
static atomic_uint route_revision, route_reads, route_ticks;
static atomic_bool route_opt_in;
unsigned __wrap_c300x_device_user_route_revision(void) { return atomic_load(&route_revision); }
int __wrap_c300x_device_user_smartphone_ring_ha(void) {
    atomic_fetch_add(&route_reads, 1);
    return atomic_load(&route_opt_in);
}

int __wrap_c300x_device_user_media_identity(const char *hint, struct c300x_device_user_identity *identity) {
    (void)hint;
    memset(identity, 0, sizeof(*identity));
    snprintf(identity->domain, sizeof(identity->domain), "test.local");
    snprintf(identity->from_user, sizeof(identity->from_user), "homeassistant");
    snprintf(identity->from_aor, sizeof(identity->from_aor), "homeassistant@test.local");
    snprintf(identity->to_aor, sizeof(identity->to_aor), "c300x@test.local");
    return 1;
}
/* The station branch each media command of the station-camera view used. */
static atomic_int takeover_quality = -1, renew_quality = -1, stop_quality = -1, renewals, media_stops;
bool __wrap_c300x_device_media_takeover(const struct c300x_config *config, int quality, c300x_device_media_video_wait_fn wait, void *context) {
    (void)config; (void)wait; (void)context;
    atomic_store(&takeover_quality, quality);
    return true;
}
bool __wrap_c300x_device_media_start(const struct c300x_config *config, int quality) {
    (void)config;
    atomic_store(&renew_quality, quality);
    atomic_fetch_add(&renewals, 1);
    return true;
}
void __wrap_c300x_device_media_stop(const struct c300x_config *config, int quality) {
    (void)config;
    atomic_store(&stop_quality, quality);
    atomic_fetch_add(&media_stops, 1);
}
/* The station's talk codec: PCMU, or Speex (the default one) where a case asks for it. */
static int device_pcmu = 1;
int __wrap_c300x_audio_codec_device_is_pcmu(void) { return device_pcmu; }

static atomic_llong clock_offset;
/* Above zero: the agent's clock stands at this instant and only clock_offset
 * moves it. Otherwise the real clock runs, this much behind. */
static atomic_llong idle_clock;
long long __real_c300x_monotonic_ms(void);
long long __wrap_c300x_monotonic_ms(void) {
    long long idle = atomic_load(&idle_clock);
    return (idle > 0 ? idle : __real_c300x_monotonic_ms() + idle) + atomic_load(&clock_offset);
}
/* A case that looks into a window of the agent's clock lets the clock stand
 * and steps it with clock_offset: the window is then as long as the case
 * says, however slow the host. clock_runs() lets it go on from there. */
static void clock_stands(void) {
    long long idle = atomic_load(&idle_clock);
    if (idle <= 0) atomic_store(&idle_clock, __real_c300x_monotonic_ms() + idle);
}
static void clock_runs(void) {
    long long idle = atomic_load(&idle_clock);
    if (idle > 0) atomic_store(&idle_clock, idle - __real_c300x_monotonic_ms());
}

/* The idle ring leg in simulated time: while idle_budget_ms lasts, a wait
 * that would find nothing to read passes at once and moves the clock by its
 * timeout. Nothing else moves the clock in that phase, so the instants the
 * leg sees do not depend on how long the host takes; the clock runs again,
 * from where the simulation left it, once the budget is used up. Counts the
 * leg's wake-ups and when it sent its keepalives. */
#define IDLE_KEEPALIVES 40
static atomic_llong idle_budget_ms;
static atomic_int idle_wakeups, idle_longest_wait_ms, long_wait_active;
/* How the leg's last wait of several seconds ended, and the timeout of the
 * wait that brought it the first INVITE. */
static atomic_int long_wait_result, invite_wait_ms;
static atomic_int idle_keepalives;
static long long idle_keepalive_at[IDLE_KEEPALIVES];
static atomic_int idle_registers;
static long long idle_register_at[8];
int __real_c300x_media_sip_poll_message(int fd, char *buffer, size_t capacity, int timeout_ms);
int __wrap_c300x_media_sip_poll_message(int fd, char *buffer, size_t capacity, int timeout_ms) {
    struct pollfd waiting = {.fd = fd, .events = POLLIN};
    int result;
    if (atomic_load(&idle_budget_ms) > 0 && poll(&waiting, 1, 0) == 0) {
        atomic_fetch_add(&idle_wakeups, 1);
        if (timeout_ms > atomic_load(&idle_longest_wait_ms)) atomic_store(&idle_longest_wait_ms, timeout_ms);
        atomic_fetch_add(&clock_offset, timeout_ms);
        if (atomic_load(&idle_budget_ms) <= timeout_ms) clock_runs();
        atomic_fetch_sub(&idle_budget_ms, timeout_ms);
        buffer[0] = '\0';
        return 0;
    }
    if (timeout_ms > 1000) atomic_store(&long_wait_active, 1);
    result = __real_c300x_media_sip_poll_message(fd, buffer, capacity, timeout_ms);
    if (result > 0 && strncmp(buffer, "INVITE ", 7) == 0) {
        int unset = 0;
        atomic_compare_exchange_strong(&invite_wait_ms, &unset, timeout_ms);
    }
    if (timeout_ms > 1000) {
        atomic_store(&long_wait_result, result);
        atomic_store(&long_wait_active, 0);
    }
    return result;
}
ssize_t __real_c300x_media_sip_send_all(int fd, const char *data, size_t size);
ssize_t __wrap_c300x_media_sip_send_all(int fd, const char *data, size_t size) {
    if (atomic_load(&idle_budget_ms) > 0) {
        if (size == 4 && memcmp(data, "\r\n\r\n", 4) == 0) {
            int index = atomic_fetch_add(&idle_keepalives, 1);
            if (index < IDLE_KEEPALIVES) idle_keepalive_at[index] = __wrap_c300x_monotonic_ms();
        } else if (size > 9 && memcmp(data, "REGISTER ", 9) == 0 && !strstr(data, "\r\nExpires: 0\r\n")) {
            int index = atomic_fetch_add(&idle_registers, 1);
            if (index < 8) idle_register_at[index] = __wrap_c300x_monotonic_ms();
        }
    }
    return __real_c300x_media_sip_send_all(fd, data, size);
}


/* libsrtp.so.1 is not on the build host: a pass-through SRTP. */
static int fake_srtp_ok(void) { return 0; }
static int fake_srtp_create(void **session, const void *policy) { (void)policy; *session = (void *)1; return 0; }
static int fake_srtp_dealloc(void *session) { (void)session; return 0; }
static int fake_srtp_packet(void *session, void *packet, int *len) { (void)session; (void)packet; (void)len; return 0; }
static int scoped_unprotect(void *session, void *packet, int *len) {
    (void)session;
    return *len >= 14 && ((unsigned char *)packet)[13] == 0xee ? 1 : 0;
}
static void fake_policy(void *policy) { (void)policy; }
static char fake_srtp_handle;
static const char *real_srtp;
void *__real_dlopen(const char *name, int flags);
void *__real_dlsym(void *handle, const char *name);
int __real_dlclose(void *handle);
void *__wrap_dlopen(const char *name, int flags) {
    extern void *__real_dlopen(const char *, int);
    if (name && strcmp(name, "libexpat.so.1") == 0) return __real_dlopen(name, flags);
    if (name != NULL && strcmp(name, "libsrtp.so.1") == 0)
        return real_srtp ? __real_dlopen(real_srtp, flags) : &fake_srtp_handle;
    (void)flags;
    return NULL;
}
void *__wrap_dlsym(void *handle, const char *name) {
    if (handle != &fake_srtp_handle) return __real_dlsym(handle, name);
    if (strcmp(name, "srtp_init") == 0) return (void *)fake_srtp_ok;
    if (strcmp(name, "srtp_create") == 0) return (void *)fake_srtp_create;
    if (strcmp(name, "srtp_dealloc") == 0) return (void *)fake_srtp_dealloc;
    if (strcmp(name, "srtp_unprotect") == 0) return (void *)scoped_unprotect;
    if (strncmp(name, "srtp_", 5) == 0) return (void *)fake_srtp_packet;
    if (strncmp(name, "crypto_policy_set_", 18) == 0) return (void *)fake_policy;
    return NULL;
}
int __wrap_dlclose(void *handle) { return handle == &fake_srtp_handle ? 0 : __real_dlclose(handle); }

/* Fixed RTP/RTCP/talkback ports would collide with parallel test runs. The
 * agent sets SO_REUSEADDR on them, and for a UDP socket with it the kernel's
 * choice of a free port includes the ports of other such sockets, of this
 * run or of one beside it: the socket bound last then takes the packets.
 * Without the option the port is this socket's alone. */
int __real_bind(int fd, const struct sockaddr *address, socklen_t length);
static uint16_t bound_port(int fd);
static atomic_int talkback_port;
static atomic_int ring_video_port, local_high_port, local_high_detached, ondemand_audio_port, relay_video_port;
static atomic_int ring_audio_port, home_audio_port, relay_audio_port;
int __wrap_bind(int fd, const struct sockaddr *address, socklen_t length) {
    int type = 0;
    socklen_t type_len = sizeof(type);
    if (address != NULL && address->sa_family == AF_INET && length >= (socklen_t)sizeof(struct sockaddr_in)
        && getsockopt(fd, SOL_SOCKET, SO_TYPE, &type, &type_len) == 0 && type == SOCK_DGRAM) {
        struct sockaddr_in any = *(const struct sockaddr_in *)address;
        int reuse = 0;
        socklen_t n = sizeof(reuse);
        if (!getsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &reuse, &n) && !reuse)
            return __real_bind(fd, address, length); /* Scoped session's real ephemeral pair. */
        any.sin_port = 0;
        reuse = 0;
        assert(setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &reuse, sizeof(reuse)) == 0);
        int result = __real_bind(fd, (const struct sockaddr *)&any, sizeof(any));
        if (!result && ntohs(((const struct sockaddr_in *)address)->sin_port) == C300X_TALKBACK_RTP_PORT)
            atomic_store(&talkback_port, bound_port(fd));
        if (!result && ntohs(((const struct sockaddr_in *)address)->sin_port) == 16718)
            atomic_store(&ring_video_port, bound_port(fd));
        if (!result && ntohs(((const struct sockaddr_in *)address)->sin_port) == 26986)
            atomic_store(&ondemand_audio_port, bound_port(fd));
        if (!result && ntohs(((const struct sockaddr_in *)address)->sin_port) == 17030)
            atomic_store(&ring_audio_port, bound_port(fd));
        if (!result && ntohs(((const struct sockaddr_in *)address)->sin_port) == 45544)
            atomic_store(&home_audio_port, bound_port(fd));
        if (!result && ntohs(((const struct sockaddr_in *)address)->sin_port) == 10002)
            atomic_store(&relay_video_port, bound_port(fd)); /* The station path's video relay. */
        if (!result && ntohs(((const struct sockaddr_in *)address)->sin_port) == 10000)
            atomic_store(&relay_audio_port, bound_port(fd)); /* The station path's audio relay. */
        return result;
    }
    return __real_bind(fd, address, length);
}

/* ---- published events (the HA webhook payloads) ---- */

#define MAX_EVENTS 64
static pthread_mutex_t events_mutex = PTHREAD_MUTEX_INITIALIZER;
static char event_types[MAX_EVENTS][64];
static char event_data[MAX_EVENTS][4096];
static int event_total;

void __wrap_c300x_mqtt_publish_event(struct c300x_mqtt *mqtt, const struct c300x_config *config,
                                     const char *type, const char *event_json, const char *data_json) {
    (void)mqtt; (void)config; (void)event_json;
    pthread_mutex_lock(&events_mutex);
    if (event_total < MAX_EVENTS) {
        snprintf(event_types[event_total], sizeof(event_types[0]), "%s", type);
        snprintf(event_data[event_total], sizeof(event_data[0]), "%s", data_json);
        event_total++;
    }
    pthread_mutex_unlock(&events_mutex);
}

static int count_events(const char *type) {
    int count = 0;
    pthread_mutex_lock(&events_mutex);
    for (int i = 0; i < event_total; i++) count += strcmp(event_types[i], type) == 0;
    pthread_mutex_unlock(&events_mutex);
    return count;
}

/* Waits for the n-th event of this type and returns a copy of its payload. */
static void wait_event(const char *type, int nth, char *data, size_t data_len) {
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    for (;;) {
        pthread_mutex_lock(&events_mutex);
        int seen = 0;
        for (int i = 0; i < event_total; i++) {
            if (strcmp(event_types[i], type) == 0 && ++seen == nth) {
                if (data) snprintf(data, data_len, "%s", event_data[i]);
                pthread_mutex_unlock(&events_mutex);
                return;
            }
        }
        pthread_mutex_unlock(&events_mutex);
        if (__real_c300x_monotonic_ms() > deadline) {
            fprintf(stderr, "timed out waiting for %s #%d\n", type, nth);
            abort();
        }
        usleep(5000);
    }
}

static bool payload_external(const char *data) {
    return strstr(data, "\"external_media_active\":true") != NULL;
}

/* ---- the fake station behind flexisip ---- */

static int sip_listen_fd = -1;
static atomic_int ring_fd = -1;
static atomic_int ring_registers;
static atomic_int ring_unregisters;
static atomic_int lose_ring_register;
static atomic_int ondemand_invites;
static atomic_int station_byes; /* BYEs the agent sent the station */
static atomic_int station_busy = 1;
static atomic_int hold_register;
static atomic_int scoped_bye_ack;
/* The call the station is busy with ends before its 486 answer, or right
 * after it while the agent still cleans up the failed start. */
static atomic_int end_before_486, end_after_486;
static void bus(const char *frame);
static pthread_mutex_t codes_mutex = PTHREAD_MUTEX_INITIALIZER;
/* In order: "I<DEVADDR>" per INVITE the station got, "B" per BYE the agent
 * sent, "G" per drop of the on-demand view's cached frames. */
static char station_log[512];

static void log_station(const char *entry) {
    pthread_mutex_lock(&codes_mutex);
    size_t used = strlen(station_log);
    snprintf(station_log + used, sizeof(station_log) - used, "%s%s", used ? " " : "", entry);
    pthread_mutex_unlock(&codes_mutex);
}

/* The BYE as the agent sends it: it does not wait for the station's answer,
 * which comes on another connection than the next INVITE. */
void __real_c300x_media_sip_send_bye(int fd, const char *from_aor, const char *to_aor, const char *local_ip,
                                     uint16_t local_port, const char *transport, const char *to_header,
                                     const char *from_tag, const char *call_id, const char *contact_uri);
void __wrap_c300x_media_sip_send_bye(int fd, const char *from_aor, const char *to_aor, const char *local_ip,
                                     uint16_t local_port, const char *transport, const char *to_header,
                                     const char *from_tag, const char *call_id, const char *contact_uri) {
    log_station("B");
    __real_c300x_media_sip_send_bye(fd, from_aor, to_aor, local_ip, local_port, transport, to_header, from_tag,
                                    call_id, contact_uri);
}

void __real_c300x_media_gop_reset(enum c300x_media_gop_source source);
void __wrap_c300x_media_gop_reset(enum c300x_media_gop_source source) {
    if (source == C300X_MEDIA_GOP_ONDEMAND) log_station("G");
    __real_c300x_media_gop_reset(source);
}
/* 1: the next PLAY answer waits after it is sent (2) until the case sets 0. */
static atomic_int hold_play;
/* 1: the next view start waits (2) after it shows as starting, until reset. */
static atomic_int hold_starting;
void __real_c300x_video_bridge_media_starting(struct c300x_video *video);
void __wrap_c300x_video_bridge_media_starting(struct c300x_video *video) {
    __real_c300x_video_bridge_media_starting(video);
    int armed = 1;
    if (!atomic_compare_exchange_strong(&hold_starting, &armed, 2)) return;
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    while (atomic_load(&hold_starting) == 2 && __real_c300x_monotonic_ms() < deadline) usleep(5000);
}
static atomic_int disconnected;
void __real_c300x_video_bridge_client_disconnected(struct c300x_video *);
void __wrap_c300x_video_bridge_client_disconnected(struct c300x_video *video) {
    __real_c300x_video_bridge_client_disconnected(video);
    atomic_fetch_add(&disconnected, 1);
}
void __real_send_rtsp_response(struct c300x_rtsp_writer *writer, int fd, int status, const char *cseq,
                               const char *headers, const char *body);
static atomic_int attempted_503;
void __wrap_send_rtsp_response(struct c300x_rtsp_writer *writer, int fd, int status, const char *cseq,
                               const char *headers, const char *body) {
    if (status == 503) atomic_fetch_add(&attempted_503, 1);
    __real_send_rtsp_response(writer, fd, status, cseq, headers, body);
    int armed = 1;
    if (status != 200 || headers == NULL || (!strstr(headers, "RTP-Info:") && strncmp(headers, "Session: u", 10))
        || !atomic_compare_exchange_strong(&hold_play, &armed, 2)) return;
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    while (atomic_load(&hold_play) == 2 && __real_c300x_monotonic_ms() < deadline) usleep(5000);
}
static int ring_codes[64];
static int ring_code_count;
/* The ring leg's answers that carried an m=audio and an m=video line. */
static int ring_audio_answers, ring_video_answers;

static void header(const char *message, const char *name, char *out, size_t out_len) {
    const char *line = strstr(message, name);
    out[0] = '\0';
    if (line == NULL) return;
    line += strlen(name);
    while (*line == ' ') line++;
    size_t length = strcspn(line, "\r\n");
    snprintf(out, out_len, "%.*s", (int)(length < out_len ? length : out_len - 1), line);
}

static void reply(int fd, const char *request, int code, const char *reason, const char *sdp) {
    char via[256], from[256], to[256], call_id[128], cseq[64], message[4096];
    header(request, "Via:", via, sizeof(via));
    header(request, "From:", from, sizeof(from));
    header(request, "To:", to, sizeof(to));
    header(request, "Call-ID:", call_id, sizeof(call_id));
    header(request, "CSeq:", cseq, sizeof(cseq));
    int length = snprintf(message, sizeof(message),
        "SIP/2.0 %d %s\r\nVia: %s\r\nFrom: %s\r\nTo: %s%s\r\nCall-ID: %s\r\nCSeq: %s\r\n"
        "Contact: <sip:c300x@127.0.0.1:41110;transport=tcp>\r\n%sContent-Length: %zu\r\n\r\n%s",
        code, reason, via, from, to, strstr(to, "tag=") ? "" : ";tag=station", call_id, cseq,
        sdp ? "Content-Type: application/sdp\r\n" : "", sdp ? strlen(sdp) : 0, sdp ? sdp : "");
    assert(c300x_media_sip_send_all(fd, message, (size_t)length) > 0);
}

#define TEST_KEY "QUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFB"
static const char station_sdp[] =
    "v=0\r\no=c300x 1 1 IN IP4 127.0.0.1\r\ns=-\r\nc=IN IP4 127.0.0.1\r\nt=0 0\r\n"
    "m=audio 7078 RTP/SAVP 0\r\na=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:" TEST_KEY "\r\n"
    "m=video 9078 RTP/SAVP 96\r\na=rtpmap:96 H264/90000\r\n"
    "a=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:" TEST_KEY "\r\n";

static atomic_int scoped_port;
static atomic_int station_audio_port; /* Nonzero: the fixed view's answer names it for the station's audio. */
/* The dialog of the last view or call with the home the station answered,
 * and the BYE that ends it from the station's side. */
static atomic_int scoped_sip_fd;
static atomic_bool foreign_home_end;
static ssize_t station_send_to(int fd, const char *method, int cseq, const char *body);
static char scoped_peer_bye[1536];
static atomic_int station_key;
/* GENERIC_NO_VIDEO: the station's answer to the station path's view
 * declines the video (m=video 0), as for a unit without a camera. */
enum bad_sdp { BAD_AUDIO_SUITE = 1, BAD_VIDEO_SUITE, BAD_VIDEO_TAG, BAD_VIDEO_KEY, GENERIC_NO_VIDEO, HOME_NO_AUDIO_KEY };
static atomic_int bad_answer;
static atomic_int bad_dialog_closed;
static atomic_bool refuse_register, provisional_only, withhold_video;
static atomic_int withdrawn_invites;
static char unanswered_via[256];
/* The view's unit has no camera (a tester's C300X 1.7.x, unit 23): the
 * station names its mode 2 on the bus, then answers with the video declined
 * as the copy through its proxy reaches the agent (m=video 0, no
 * a=inactive), and sends audio only. */
static atomic_bool decline_video;
static atomic_bool default_address_test;
/* The address of the installation's only outdoor unit, 0 for any: the
 * station's view request to another address finds nobody, and its call
 * process declines the INVITE with 481 (C300X 1.7.19, unit at 21). */
static atomic_int only_unit;
static void check_scoped_offer(const char *request) {
    const char *audio = strstr(request, "\r\nm=audio ");
    const char *video = strstr(request, "\r\nm=video ");
    const char *attr = "\r\na=crypto:";
    const char *suite = "\r\na=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:";
    assert(audio && video && audio < video);
    const char *a = strstr(audio, attr), *v = strstr(video, attr);
    assert(a && a < video && v);
    assert(!strncmp(a, suite, strlen(suite)) && !strncmp(v, suite, strlen(suite)));
    assert(strstr(a+1, attr) == v && !strstr(v+1, attr));
    assert(strcspn(a+strlen(suite), "\r\n") == 40 && strcspn(v+strlen(suite), "\r\n") == 40);
}
static void send_rtp(int port, int pt, unsigned ts, const unsigned char *payload, size_t size, bool wrong_key,
                     int station) {
    /* Audio (PCMU) and video are streams of their own, each numbered on. */
    static atomic_uint seq[2];
    unsigned number = atomic_fetch_add(&seq[pt != 0], 1) + 1;
    unsigned char packet[128] = {0x80, (unsigned char)(0x80|pt), number>>8, number,
                                  ts>>24, ts>>16, ts>>8, ts, 0,0,0,1};
    assert(size <= sizeof(packet) - 32);
    memcpy(packet + 12, payload, size);
    int len = 12 + (int)size;
    if (real_srtp) {
        void *lib = __real_dlopen(real_srtp, RTLD_NOW);
        assert(lib);
        void (*rtp)(c300x_srtp_crypto_policy_t *) = __real_dlsym(lib, "crypto_policy_set_rtp_default");
        void (*rtcp)(c300x_srtp_crypto_policy_t *) = __real_dlsym(lib, "crypto_policy_set_rtcp_default");
        int (*create)(void **, c300x_srtp_policy_t *) = __real_dlsym(lib, "srtp_create");
        int (*protect)(void *, void *, int *) = __real_dlsym(lib, "srtp_protect");
        int (*destroy)(void *) = __real_dlsym(lib, "srtp_dealloc");
        unsigned char key[30];
        memset(key, wrong_key ? 'A' : station, sizeof(key));
        void *sender = NULL;
        c300x_srtp_policy_t policy = {.ssrc.type=3, .key=key, .window_size=128};
        rtp(&policy.rtp);
        rtcp(&policy.rtcp);
        assert(!create(&sender, &policy) && !protect(sender, packet, &len) && !destroy(sender));
        if (wrong_key && station == 'A') packet[len-1] ^= 1;
        __real_dlclose(lib);
    }
    struct sockaddr_in to = {.sin_family=AF_INET, .sin_port=htons(port), .sin_addr.s_addr=htonl(INADDR_LOOPBACK)};
    int fd = socket(AF_INET, SOCK_DGRAM, 0);
    assert(sendto(fd, packet, len, 0, (struct sockaddr *)&to, sizeof(to)) == len);
    close(fd);
}

static void send_video_payload(int port, int pt, unsigned ts, const unsigned char *payload, size_t size, bool wrong_key) {
    send_rtp(port, pt, ts, payload, size, wrong_key, atomic_load(&station_key));
}

static void send_video(int port, int pt, unsigned char value) {
    const unsigned char payload[] = {0x65,value};
    send_video_payload(port, pt, 1, payload, sizeof(payload), value == 0xee);
}

/* A red 16x16 x264 frame; STAP-A carries its SPS, PPS and one IDR. */
static const unsigned char red_idr[] = {
    0x78, 0,21, 0x67,0x42,0xc0,0x0a,0xda,0x7b,0x01,0x10,0,0,3,0,0x10,0,0,3,0,0x28,0xf1,0x22,0x6a,
    0,4, 0x68,0xce,0x0f,0xc8,
    0,19, 0x65,0x88,0x84,0x3a,0x11,0x8a,0,0x02,0x18,0xf1,0xc0,0,0x40,0xf6,0x38,0,0x08,0x79,0x60,
};

static void send_local_high_packet(int port, unsigned char sequence, const unsigned char *payload, size_t payload_len) {
    unsigned char packet[12 + sizeof(red_idr)] = {0x80, 0x80|96, 0, sequence, 0,0,0,sequence, 0,0,0,2};
    assert(payload_len <= sizeof(red_idr));
    memcpy(packet + 12, payload, payload_len);
    struct sockaddr_in to = {.sin_family=AF_INET, .sin_port=htons(port), .sin_addr.s_addr=htonl(INADDR_LOOPBACK)};
    int fd = socket(AF_INET, SOCK_DGRAM, 0);
    size_t len = 12 + payload_len;
    assert(sendto(fd, packet, len, 0, (struct sockaddr *)&to, sizeof(to)) == (ssize_t)len);
    close(fd);
}

static void send_local_high(int port, bool initial) {
    const unsigned char key[] = {0x78, 0,2,0x67,0x91, 0,2,0x68,0x92, 0,2,0x65,0xb0};
    const unsigned char video[] = {0x41,0xa0};
    send_local_high_packet(port, initial ? 1 : 2, initial ? key : video, initial ? sizeof(key) : sizeof(video));
}

bool __wrap_c300x_device_media_local_high(int port, bool attach) {
    if (attach) {
        assert(atomic_exchange(&local_high_port, port) == 0);
        send_local_high(port, true);
    } else {
        assert(atomic_exchange(&local_high_port, 0) == port);
        atomic_fetch_add(&local_high_detached, 1);
    }
    return true;
}

static void remember_dialog(int fd, const char *invite) {
    char to[256], from[256], id[128];
    header(invite, "To:", to, sizeof(to));
    header(invite, "From:", from, sizeof(from));
    header(invite, "Call-ID:", id, sizeof(id));
    snprintf(scoped_peer_bye, sizeof(scoped_peer_bye),
        "BYE sip:homeassistant@test.local SIP/2.0\r\nVia: SIP/2.0/TCP 127.0.0.1\r\n"
        "To: %s\r\nFrom: %s;tag=station\r\nCall-ID: %s\r\nCSeq: 22 BYE\r\nContent-Length: 0\r\n\r\n",
        from, to, id);
    atomic_store(&scoped_sip_fd, fd);
}

static void *station_connection(void *arg) {
    int fd = (int)(intptr_t)arg;
    char message[SIP_BUFFER_SIZE];
    bool ring = false;
    int rejecting = 0, cleanup_step = 0;
    char rejected_id[128], rejected_from[256];
    for (;;) {
        int n = c300x_media_sip_read_message(fd, message, sizeof(message), 30000);
        if (n <= 0) break;
        if (strncmp(message, "\r\n", 2) == 0) continue;
        if (strncmp(message, "REGISTER ", 9) == 0) {
            bool ring_register = strstr(message, "Call-ID: ha-ring-register") != NULL;
            if (ring_register && strstr(message, "\r\nExpires: 0\r\n")) {
                assert(strstr(message, "Contact: <sip:homeassistant@test.local;transport=tcp>;expires=0;+sip.instance="));
                atomic_fetch_add(&ring_unregisters, 1);
                continue; /* A stop must complete even without the registrar's final reply. */
            }
            int armed = 1;
            if (!ring_register && atomic_compare_exchange_strong(&hold_register, &armed, 2)) {
                long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
                while (atomic_load(&hold_register) == 2) {
                    assert(__real_c300x_monotonic_ms() < deadline);
                    usleep(1000);
                }
                char byte;
                if (recv(fd, &byte, 1, MSG_DONTWAIT|MSG_PEEK) == 0) break;
            }
            if (ring_register) atomic_fetch_add(&ring_registers, 1);
            if (ring_register && atomic_exchange(&lose_ring_register, 0)) continue;
            if (ring_register && !ring) {
                ring = true;
                atomic_store(&ring_fd, fd);
            }
            if (!ring_register && atomic_load(&refuse_register)) {
                reply(fd, message, 403, "Private station detail", NULL);
                continue;
            }
            reply(fd, message, 200, "Registration successful", NULL);
        } else if (strncmp(message, "CANCEL ", 7) == 0 && unanswered_via[0]) {
            char via[256];
            header(message, "Via:", via, sizeof(via));
            assert(!strcmp(via, unanswered_via) && strstr(message, "\r\nCSeq: 21 CANCEL\r\n"));
            atomic_fetch_add(&withdrawn_invites, 1);
        } else if (strncmp(message, "INVITE ", 7) == 0) {
            char devaddr[32], entry[40];
            header(message, "a=DEVADDR:", devaddr, sizeof(devaddr));
            snprintf(entry, sizeof(entry), "I%s%s", devaddr, strstr(message, "\r\na=TVCC:1\r\n") ? "T" : "");
            log_station(entry);
            atomic_fetch_add(&ondemand_invites, 1);
            if (atomic_exchange(&end_before_486, 0)) {
                bus("*8*3#1#4*411##");
                usleep(100000);
            }
            if (atomic_load(&provisional_only)) {
                reply(fd, message, 180, "Ringing", NULL);
                /* No final reply follows; the caller then withdraws this INVITE. */
                assert(!shutdown(fd, SHUT_WR));
                header(message, "Via:", unanswered_via, sizeof(unanswered_via));
                continue;
            }
            if (atomic_load(&station_busy)) reply(fd, message, 486, "Busy here", NULL);
            else if (atomic_load(&only_unit) && atoi(devaddr) != atomic_load(&only_unit))
                reply(fd, message, 481, "Call/Transaction Does Not Exist", NULL);
            else if (atomic_load(&default_address_test) && !strcmp(devaddr, "20#2"))
                reply(fd, message, 481, "No dialog", NULL);
            else if (strstr(message, " RTP/SAVP 98\r\n")) {
                int port = c300x_media_sip_parse_sdp_media_port(message, "\r\nm=video ", 0);
                assert(port > 0 && port != 28772);
                atomic_store(&scoped_port, port);
                remember_dialog(fd, message);
                char sdp[sizeof(station_sdp) + 8];
                strcpy(sdp, station_sdp);
                if (atomic_load(&station_audio_port)) {
                    char *at = strstr(sdp, "7078"), rest[sizeof(station_sdp)];
                    strcpy(rest, at + 4);
                    snprintf(at, sizeof(sdp) - (size_t)(at - sdp), "%d%s", atomic_load(&station_audio_port), rest);
                }
                memcpy(strstr(sdp, "SAVP 96")+5, "98", 2);
                memcpy(strstr(sdp, "rtpmap:96")+7, "98", 2);
                int key = !strcmp(devaddr, "20") ? 'B' : 'A';
                atomic_store(&station_key, key);
                if (key == 'B') memcpy(strstr(strstr(sdp, "m=video"), TEST_KEY), "QkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJC", 40);
                if ((rejecting = atomic_exchange(&bad_answer, 0))) {
                    header(message, "Call-ID:", rejected_id, sizeof(rejected_id));
                    header(message, "From:", rejected_from, sizeof(rejected_from));
                    char *media = strstr(sdp, rejecting == BAD_AUDIO_SUITE ? "m=audio " : "m=video ");
                    if (rejecting == BAD_VIDEO_TAG) {
                        strstr(media, "crypto:1")[7] = '9';
                        /* A delayed REGISTER 200 is not an accepted INVITE. */
                        char stale[512];
                        snprintf(stale, sizeof(stale), "SIP/2.0 200 OK\r\nCall-ID: %s\r\n"
                                 "CSeq: 20 REGISTER\r\nTo: <sip:register@test.local>;tag=old\r\n"
                                 "Content-Length: 0\r\n\r\n", rejected_id);
                        assert(c300x_media_sip_send_all(fd, stale, strlen(stale)) > 0);
                    } else if (rejecting == BAD_VIDEO_KEY) {
                        strstr(media, "inline:")[7] = '!';
                    } else {
                        const char aead[] = "AEAD_AES_128_GCM inline:QUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQQ==";
                        char *at = strstr(media, "AES_CM"), *end = strstr(at, "\r\n");
                        assert((size_t)(end-at) >= strlen(aead));
                        memmove(at + strlen(aead), end, strlen(end) + 1);
                        memcpy(at, aead, strlen(aead));
                    }
                } else {
                    check_scoped_offer(message);
                }
                if (atomic_load(&decline_video)) {
                    bus("*8*1#5#2#23*112##");
                    bus("*8*9#5#2*23##");
                    strcpy(strstr(sdp, "m=video "), "m=video 0 RTP/SAVP 0\r\n");
                }
                reply(fd, message, 200, "Ok", sdp);
                if (!atomic_load(&withhold_video) && !atomic_load(&decline_video)) send_video(port, 98, 1);
            } else if (atomic_load(&station_audio_port)) { /* A call with the home, to the stand-in's audio port. */
                remember_dialog(fd, message);
                char sdp[sizeof(station_sdp) + 8];
                const char *at = strstr(station_sdp, "7078");
                snprintf(sdp, sizeof(sdp), "%.*s%d%s", (int)(at - station_sdp), station_sdp,
                         atomic_load(&station_audio_port), at + 4);
                if (atomic_load(&bad_answer) == HOME_NO_AUDIO_KEY) {
                    rejecting = atomic_exchange(&bad_answer, 0);
                    header(message, "Call-ID:", rejected_id, sizeof(rejected_id));
                    header(message, "From:", rejected_from, sizeof(rejected_from));
                    char *key = strstr(sdp, "a=crypto:");
                    char *video = strstr(sdp, "m=video ");
                    assert(key && video && key < video);
                    memmove(key, video, strlen(video) + 1);
                }
                if (atomic_load(&foreign_home_end)) {
                    assert(station_send_to(fd, "CANCEL", 1, NULL) > 0);
                }
                reply(fd, message, 200, "Ok", sdp);
            } else if (atomic_load(&bad_answer) == GENERIC_NO_VIDEO) {
                rejecting = atomic_exchange(&bad_answer, 0);
                header(message, "Call-ID:", rejected_id, sizeof(rejected_id));
                header(message, "From:", rejected_from, sizeof(rejected_from));
                char sdp[sizeof(station_sdp)];
                snprintf(sdp, sizeof(sdp), "%.*sm=video 0 RTP/SAVP 0\r\na=inactive\r\n",
                         (int)(strstr(station_sdp, "m=video ") - station_sdp), station_sdp);
                reply(fd, message, 200, "Ok", sdp);
            } else {
                remember_dialog(fd, message);
                reply(fd, message, 200, "Ok", station_sdp);
            }
        } else if (rejecting) {
            const char *method = cleanup_step == 0 ? "ACK " : "BYE ";
            char id[128], from[256], seq[32];
            header(message, "Call-ID:", id, sizeof(id));
            header(message, "From:", from, sizeof(from));
            header(message, "CSeq:", seq, sizeof(seq));
            assert(cleanup_step < 2 && !strncmp(message, method, 4));
            assert(!strcmp(id, rejected_id) && !strcmp(from, rejected_from));
            assert(strstr(message, "To: <sip:c300x@test.local>;tag=station\r\n"));
            assert(strstr(message+4, "sip:c300x@127.0.0.1:41110;transport=tcp SIP/2.0\r\n") == message+4);
            assert(!strcmp(seq, cleanup_step == 0 ? "21 ACK" : "22 BYE"));
            ++cleanup_step;
        } else if (strncmp(message, "BYE ", 4) == 0) {
            atomic_fetch_add(&station_byes, 1);
            reply(fd, message, 200, "Ok", NULL);
        } else if (strstr(message, "Call-ID: ring-call-10\r\n") || strstr(message, "Call-ID: Ring-call-1\r\n")
                   || (!ring && strstr(message, "Call-ID: ring-call-1\r\n"))) {
            assert(c300x_media_sip_status_code(message) != 200);
        } else if (!ring && !strncmp(message, "SIP/2.0 200 ", 12) && strstr(message, "CSeq: 22 BYE")) {
            atomic_store(&scoped_bye_ack, 1);
        } else if (strncmp(message, "SIP/2.0 ", 8) == 0 && ring) {
            pthread_mutex_lock(&codes_mutex);
            if (ring_code_count < 64) ring_codes[ring_code_count++] = c300x_media_sip_status_code(message);
            ring_audio_answers += strstr(message, "\r\nm=audio ") != NULL;
            ring_video_answers += strstr(message, "\r\nm=video ") != NULL;
            pthread_mutex_unlock(&codes_mutex);
        }
    }
    if (ring) atomic_store(&ring_fd, -1);
    if (rejecting) {
        assert(cleanup_step == 2);
        atomic_store(&bad_dialog_closed, 1);
    }
    close(fd);
    return NULL;
}

static void *station_accept(void *arg) {
    (void)arg;
    for (;;) {
        int fd = accept(sip_listen_fd, NULL, NULL);
        if (fd < 0) return NULL;
        pthread_t thread;
        assert(pthread_create(&thread, NULL, station_connection, (void *)(intptr_t)fd) == 0);
        pthread_detach(thread);
    }
}

static int ring_code_seen(int code) {
    int count = 0;
    pthread_mutex_lock(&codes_mutex);
    for (int i = 0; i < ring_code_count; i++) count += ring_codes[i] == code;
    pthread_mutex_unlock(&codes_mutex);
    return count;
}

static void wait_ring_code(int code, int nth) {
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    while (ring_code_seen(code) < nth) {
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(5000);
    }
}

static ssize_t station_send_id(int fd, const char *method, int cseq, const char *body, const char *id) {
    char message[4096];
    assert(fd >= 0);
    int length = snprintf(message, sizeof(message),
        "%s sip:homeassistant@127.0.0.1:5060;transport=tcp SIP/2.0\r\n"
        "Via: SIP/2.0/TCP 127.0.0.1:5060;branch=z9hG4bKring%d\r\n"
        "From: <sip:c300x@test.local>;tag=station-ring\r\nTo: <sip:alluser@test.local>\r\n"
        "Call-ID: %s\r\nCSeq: %d %s\r\nContact: <sip:c300x@127.0.0.1:41110;transport=tcp>\r\n"
        "%sContent-Length: %zu\r\n\r\n%s",
        method, cseq, id, cseq, method, body ? "Content-Type: application/sdp\r\n" : "",
        body ? strlen(body) : 0, body ? body : "");
    return c300x_media_sip_send_all(fd, message, (size_t)length);
}

static ssize_t station_send_to(int fd, const char *method, int cseq, const char *body) {
    return station_send_id(fd, method, cseq, body, "ring-call-1");
}

static void station_send(const char *method, int cseq, const char *body) {
    assert(station_send_to(atomic_load(&ring_fd), method, cseq, body) > 0);
}

void __real_c300x_video_bridge_station_busy(struct c300x_video *video);
void __wrap_c300x_video_bridge_station_busy(struct c300x_video *video) {
    __real_c300x_video_bridge_station_busy(video);
    if (atomic_exchange(&end_after_486, 0)) {
        bus("*8*3#1#4*411##");
        usleep(100000);
    }
}

/* ---- the agent's own event loop, as in the running agent ---- */

static struct agent_runtime *runtime;
static int udp_fd = -1;
static uint16_t udp_port;
static atomic_bool loop_stop;

static void *agent_loop(void *arg) {
    (void)arg;
    while (!atomic_load(&loop_stop)) {
        struct pollfd fds[2] = {{.fd = udp_fd, .events = POLLIN}};
        int video_count = c300x_video_pollfds(runtime->video, &fds[1], 1);
        int ready = poll(fds, (nfds_t)(1 + video_count), 20);
        c300x_call_hub_tick(&runtime->calls);
        if (route_gate_replay) {
            sync_ring_receiver_for_forwarding(runtime);
            atomic_fetch_add(&route_ticks, 1);
        }
        if (ready <= 0) continue;
        if (fds[0].revents & POLLIN) handle_udp_event(udp_fd, runtime->config, runtime);
        if (video_count) c300x_video_handle_pollfds(runtime->video, &fds[1], video_count);
    }
    return NULL;
}

/* A frame on one channel of the station's multicast: OPEN, or aswm. */
static void bus_on(const char *channel, const char *frame) {
    unsigned char payload[256] = {0};
    size_t length = 8 + 5 + 12;
    memcpy(payload + 8, channel, 4);
    memcpy(payload + length, frame, strlen(frame));
    length += strlen(frame) + 1;
    int fd = socket(AF_INET, SOCK_DGRAM, 0);
    struct sockaddr_in to = {.sin_family = AF_INET, .sin_port = htons(udp_port)};
    to.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    assert(sendto(fd, payload, length, 0, (struct sockaddr *)&to, sizeof(to)) == (ssize_t)length);
    close(fd);
    usleep(30000);
}

static void bus(const char *frame) { bus_on("OPEN", frame); }

/* ---- RTSP consumer (HA's go2rtc) ---- */

static uint16_t rtsp_port;

static char rtsp_response[8192];
static int rtsp_request(int fd, const char *method, const char *path, const char *headers) {
    char message[1024], *response = rtsp_response;
    const size_t response_size = sizeof(rtsp_response);
    static int cseq;
    int length = snprintf(message, sizeof(message), "%s rtsp://127.0.0.1:%u%s RTSP/1.0\r\nCSeq: %d\r\n%s\r\n",
                          method, rtsp_port, path, ++cseq, headers);
    if (c300x_media_sip_send_all(fd, message, (size_t)length) <= 0) return -1;
    size_t used = 0;
    for (;;) {
        ssize_t n = recv(fd, response + used, response_size - used - 1, 0);
        if (n <= 0) return -1;
        used += (size_t)n;
        response[used] = '\0';
        char *end = strstr(response, "\r\n\r\n");
        if (end && used >= (size_t)(end + 4 - response) + (size_t)c300x_media_sip_content_length(response)) break;
    }
    int status = 0;
    assert(sscanf(response, "RTSP/1.0 %d", &status) == 1);
    return status;
}

static int rtsp_open(void) {
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    struct sockaddr_in to = {.sin_family = AF_INET, .sin_port = htons(rtsp_port)};
    to.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    while (connect(fd, (struct sockaddr *)&to, sizeof(to)) != 0) {
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(10000);
    }
    struct timeval timeout = {10, 0};
    assert(setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) == 0);
    return fd;
}

/* DESCRIBE, SETUP and PLAY; returns the PLAY status, -1 when the agent closed. */
static int rtsp_play(int fd, const char *path) {
    if (rtsp_request(fd, "DESCRIBE", path, "Accept: application/sdp\r\n") != 200) return -1;
    if (rtsp_request(fd, "SETUP", path, "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n") != 200) return -1;
    return rtsp_request(fd, "PLAY", path, "Range: npt=0.000-\r\n");
}

static void status(struct c300x_video_status *out) { c300x_video_status(runtime->video, out); }

/* The agent drops a closed client when that client's thread reads the end
 * of its socket, which takes longer under load. A client opened before
 * then still meets the old one: another path or both slots taken, and the
 * answer is not the one the case is about. */
static void wait_clients(int count) {
    struct c300x_video_status current;
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    for (;;) {
        status(&current);
        if (current.clients <= count) return;
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(5000);
    }
}

/* The agent answers PLAY and then counts the client as playing, on that
 * client's thread. A packet forwarded in between goes to the keyframe cache
 * only and reaches the client with the next packet, which a case that waits
 * for the first one never sends. The answer to a further request on the same
 * connection comes after that step. */
static void rtsp_playing(int fd, const char *path) {
    assert(rtsp_request(fd, "GET_PARAMETER", path, "") == 200);
}

static long long ring_progress_ms; /* From the station's INVITE to the agent's 183. */
static void ring_starts(int *preview) {
    char ring_sdp[1024];
    snprintf(ring_sdp, sizeof(ring_sdp), "%s", station_sdp);
    bus("*8*1#1#4#21*11##");
    long long sent = __real_c300x_monotonic_ms();
    station_send("INVITE", 1, ring_sdp);
    wait_ring_code(183, 1);
    ring_progress_ms = __real_c300x_monotonic_ms() - sent;
    wait_event("doorbell.pressed", 1, NULL, 0);
    /* HA's ring preview pulls the stream while it rings. */
    *preview = rtsp_open();
    assert(rtsp_play(*preview, "/doorbell-video") == 200);
    rtsp_playing(*preview, "/doorbell-video");
}

/* A Stream press: activate plus one go2rtc PLAY, both refused. */
static void stream_press_refused(const char *reason) {
    struct c300x_video_status current;
    assert(!c300x_video_activate(runtime->video, 1, NULL));
    status(&current);
    assert(strcmp(current.last_error, reason) == 0);
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 503);
    close(fd);
    wait_clients(0);
}

/* The keep-alive frames the agent sent the station's OpenWebNet server. */
static atomic_int keep_frames;
static atomic_int keep_refused = -1; /* The station refuses the frame of this index. */
static char keep_frame[4][32];
int __real_c300x_openwebnet_send(const struct c300x_config *config, const char *command, char *reply,
                                 size_t reply_len, char *error, size_t error_len);
int __wrap_c300x_openwebnet_send(const struct c300x_config *config, const char *command, char *reply,
                                 size_t reply_len, char *error, size_t error_len) {
    if (strncmp(command, "*8*67*", 6) != 0) {
        return __real_c300x_openwebnet_send(config, command, reply, reply_len, error, error_len);
    }
    int index = atomic_load(&keep_frames);
    assert(index < 4);
    snprintf(keep_frame[index], sizeof(keep_frame[0]), "%s", command);
    snprintf(reply, reply_len, "%s", index == atomic_load(&keep_refused) ? "*#*0##" : "*#*1##");
    atomic_store(&keep_frames, index + 1);
    return 1;
}
/* The agent's loop saw this instant of its clock: no frame beyond count. */
static void keep_frames_stay(int count) {
    usleep(250000);
    assert(atomic_load(&keep_frames) == count);
}
static void wait_keep_frame(int count, const char *frame) {
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    while (atomic_load(&keep_frames) < count) {
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(5000);
    }
    assert(atomic_load(&keep_frames) == count && !strcmp(keep_frame[count - 1], frame));
}

/* A display answer cancels the agent leg, not the display call. */
static void display_answer(bool end_frame_lost) {
    char data[4096];
    int preview;
    ring_starts(&preview);
    bus("*8*84*11##");
    bus("*8*85*11##");
    station_send("CANCEL", 1, NULL);
    wait_ring_code(200, 1);
    usleep(300000);
    bus("*8*2#1#4*11##");
    wait_event("doorbell.view_requested", 1, data, sizeof(data));
    assert(payload_external(data));
    /* The ring leg's close still reports the display's media. */
    wait_event("doorbell.media.closed", 1, data, sizeof(data));
    assert(payload_external(data));
    close(preview);
    wait_clients(0);
    struct c300x_video_status current;
    status(&current);
    assert(current.external_media_active);
    assert(strcmp(current.media_owner, "external_media") == 0);

    /* HA's Stream press during the display call. */
    assert(!c300x_video_activate(runtime->video, 1, NULL));
    status(&current);
    assert(strcmp(current.last_error, "external_session_active") == 0);
    assert(atomic_load(&ondemand_invites) == 0);
    /* Exercise repeated on-demand connections. */
    for (int i = 0; i < 5; i++) {
        int fd = rtsp_open();
        assert(rtsp_play(fd, "/doorbell") == 503);
        close(fd);
        wait_clients(0);
    }
    assert(atomic_load(&ondemand_invites) == 0);
    status(&current);
    assert(current.external_media_active);

    /* bt_vct holds a display call for up to 60 s (TCONV): a press at
     * second 45 still meets the display call, not the station. */
    atomic_store(&clock_offset, 45000);
    stream_press_refused("external_session_active");
    status(&current);
    assert(current.external_media_active);
    assert(strcmp(current.media_owner, "external_media") == 0);
    assert(atomic_load(&ondemand_invites) == 0);

    if (end_frame_lost) {
        /* No end frame reached the agent: the guard runs out at 65 s and
         * the (free) station takes the next start. */
        atomic_store(&clock_offset, 66000);
        status(&current);
        assert(!current.external_media_active);
        assert(strcmp(current.media_owner, "idle") == 0);
        atomic_store(&station_busy, 0);
        assert(c300x_video_activate(runtime->video, 1, NULL));
        int fd = rtsp_open();
        assert(rtsp_play(fd, "/doorbell") == 200);
        assert(atomic_load(&ondemand_invites) == 1);
        close(fd);
        wait_clients(0);
        assert(count_events("doorbell.media.closed") == 1);
        return;
    }

    /* The display call ends at its 60 s limit. */
    atomic_store(&clock_offset, 60000);
    bus("*8*3#1#4*411##");
    wait_event("doorbell.media.closed", 2, data, sizeof(data));
    assert(!payload_external(data));
    usleep(300000);
    assert(count_events("doorbell.media.closed") == 2);
    status(&current);
    assert(!current.external_media_active);
    assert(strcmp(current.media_owner, "idle") == 0);
    assert(atomic_load(&ondemand_invites) == 0);
}

/* (b) Nobody answers: the station cancels at its timeout. */
static void unanswered(void) {
    char data[4096];
    int preview;
    ring_starts(&preview);
    station_send("CANCEL", 1, NULL);
    wait_ring_code(200, 1);
    wait_event("doorbell.media.closed", 1, data, sizeof(data));
    assert(!payload_external(data));
    close(preview);
    wait_clients(0);
    usleep(300000);
    assert(count_events("doorbell.media.closed") == 1);
    struct c300x_video_status current;
    status(&current);
    assert(!current.external_media_active && current.clients == 0);
    assert(strcmp(current.media_owner, "idle") == 0);
    assert(atomic_load(&ondemand_invites) == 0);
}

/* (c) HA answers: the station ends its display ring (bus *8*3), the call
 * goes on until the station's BYE. */
static void ha_answer(void) {
    char data[4096];
    int preview;
    ring_starts(&preview);
    assert(c300x_video_doorbell_call_answer(runtime->video));
    wait_ring_code(200, 1);
    wait_event("doorbell.view_requested", 1, data, sizeof(data));
    assert(!payload_external(data));
    bus("*8*3#1#4*411##");
    usleep(300000);
    assert(count_events("doorbell.media.closed") == 0);
    struct c300x_video_status current;
    status(&current);
    assert(current.ring_answered && strcmp(current.media_owner, "ring") == 0);
    station_send("BYE", 2, NULL);
    wait_event("doorbell.media.closed", 1, data, sizeof(data));
    assert(!payload_external(data));
    close(preview);
    wait_clients(0);
    usleep(300000);
    assert(count_events("doorbell.media.closed") == 1);
    status(&current);
    assert(strcmp(current.media_owner, "idle") == 0 && !current.external_media_active);
    assert(atomic_load(&ondemand_invites) == 0);
}

static void wait_invites(int count);
static void wait_disconnects(int count);
static void expect_log(const char *expected);

/* An API request to the call routes; returns the HTTP status. */
static int calls_api_with_auth(const char *method, const char *path, const char *body, char *out, size_t out_len,
                               bool auth) {
    int fds[2];
    static struct request request;
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, fds) == 0);
    memset(&request, 0, sizeof(request));
    snprintf(request.method, sizeof(request.method), "%s", method);
    snprintf(request.path, sizeof(request.path), "%s", path);
    snprintf(request.body, sizeof(request.body), "%s", body);
    if (auth) snprintf(request.headers, sizeof(request.headers), "Authorization: %s %s\r\n", "Bearer", "snapshot-test");
    request.body_len = strlen(request.body);
    struct c300x_call_routes routes = {&runtime->calls, &runtime->video_control, runtime->video, NULL};
    assert(c300x_http_calls_route(fds[0], &routes, &request));
    close(fds[0]);
    ssize_t n = recv(fds[1], out, out_len - 1, 0);
    close(fds[1]);
    assert(n > 0);
    out[n] = '\0';
    int code = 0;
    assert(sscanf(out, "HTTP/1.1 %d", &code) == 1);
    return code;
}

static int calls_api(const char *method, const char *path, const char *body, char *out, size_t out_len) {
    return calls_api_with_auth(method, path, body, out, out_len, true);
}

/* Two units ring within a second (frames of a three-unit installation):
 * the station has one ring session, so there is one call; each caller
 * frame names the unit of that call, the last one counts. */
static void two_units(bool scoped_preview) {
    char data[4096], id[32], path[96];
    int preview;
    ring_starts(&preview);
    wait_event("doorbell.pressed", 1, data, sizeof(data));
    assert(strstr(data, "\"press_seq\":1"));
    bus("*8*9#1#4*21##");
    wait_event("call.caller_identified", 1, data, sizeof(data));
    assert(strstr(data, "\"press_seq\":1"));
    assert(strstr(data, "\"unit\":\"21\"") && strstr(data, "\"attribution\":\"caller_frame\""));
    sscanf(strstr(data, "\"call_id\":\"") + 11, "%31[^\"]", id);
    /* No intercom call from Home Assistant during a ring. */
    char refusal[1024];
    assert(calls_api("POST", "/api/v1/intercom/actions/call", "{\"peer\":\"18\"}", refusal, sizeof(refusal)) == 409);
    assert(strstr(refusal, "{\"ok\":false,\"error\":\"station_busy\"}"));
    if (scoped_preview) {
        snprintf(path, sizeof(path), "/ring-preview/%s/22", id);
        int wrong = rtsp_open();
        assert(rtsp_request(wrong, "DESCRIBE", path, "") == 404);
        close(wrong);
        snprintf(path, sizeof(path), "/ring-preview/%s/21", id);
        int matching = rtsp_open();
        assert(rtsp_request(matching, "DESCRIBE", path, "") == 200);
        char track[120], aggregate[120];
        snprintf(track, sizeof(track), "%s/streamid=1", path);
        snprintf(aggregate, sizeof(aggregate), "%s/", path);
        assert(rtsp_request(matching, "SETUP", track, "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n") == 200);
        assert(rtsp_request(matching, "PLAY", aggregate, "") == 200);
        bus("*8*1#1#4#21*11##");
        bus("*8*9#1#4*22##");
        wait_event("call.caller_identified", 2, NULL, 0);
        wait_clients(1);
        char stale;
        assert(recv(matching, &stale, 1, MSG_PEEK | MSG_DONTWAIT) < 0 &&
               (errno == EAGAIN || errno == EWOULDBLOCK));
        assert(rtsp_request(matching, "TEARDOWN", aggregate, "") == 200);
        close(matching);
        snprintf(path, sizeof(path), "/ring-preview/%s/22", id);
        int ambiguous = rtsp_open();
        assert(rtsp_request(ambiguous, "DESCRIBE", path, "") == 404);
        close(ambiguous);
        station_send("CANCEL", 1, NULL);
        wait_ring_code(200, 1);
        close(preview);
        return;
    }
    bus("*8*1#1#4#21*11##");
    bus("*8*9#1#4*22##");
    wait_event("call.caller_identified", 2, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"unit\":\"22\""));
    assert(count_events("doorbell.pressed") == 1);
    assert(count_events("outdoor_units.changed") == 2);

    assert(calls_api("POST", "/api/v1/calls/0badc0de-1/actions/answer", "", data, sizeof(data)) == 409);
    assert(strstr(data, "\"error\":\"call_not_current\"") && strstr(data, id));
    assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
    assert(strstr(data, "\"id\":\"21\",\"where\":\"21\"") && strstr(data, "\"source\":\"seen\""));
    /* The station can show the ring, but a pinned entrance must match its caller. */
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{\"unit\":\"21\"}", data, sizeof(data)) == 409);
    assert(strstr(data, "\"error\":\"call_not_current\""));
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{\"unit\":\"22\"}", data, sizeof(data)) == 200);
    assert(strstr(data, "\"ring_active\":true"));
    snprintf(path, sizeof(path), "{\"call_id\":\"%s\"}", id);
    assert(calls_api("POST", "/api/v1/outdoor-units/21/actions/unlock", path, data, sizeof(data)) == 409);

    bus("*8*19*22##");
    wait_event("door_unlock.started", 1, data, sizeof(data));
    assert(strstr(data, "\"unit\":\"22\"") && strstr(data, id));
    bus("*8*100#1#4*21##");
    usleep(100000);
    assert(count_events("call.ended") == 0);
    station_send("CANCEL", 1, NULL);
    wait_ring_code(200, 1);
    wait_event("call.ended", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"reason\":\"media_closed\""));
    close(preview);
    assert(atomic_load(&ondemand_invites) == 0);
}

/* Call lifecycle: caller and view frames identify the unit, not the answer. */

static void current_call(char *id, size_t id_len) {
    char data[4096];
    assert(calls_api("GET", "/api/v1/calls", "", data, sizeof(data)) == 200);
    const char *at = strstr(data, "\"current_call_id\":");
    assert(at != NULL);
    at += strlen("\"current_call_id\":");
    id[0] = '\0';
    if (*at == '"') sscanf(at + 1, "%31[^\"]", id);
    (void)id_len;
}

static void assert_current(const char *expected) {
    char id[32];
    current_call(id, sizeof(id));
    if (strcmp(id, expected) != 0) {
        fprintf(stderr, "current call %s, expected %s\n", id, expected);
        abort();
    }
}

static void call_id_of(const char *data, char *id) {
    const char *at = strstr(data, "\"call_id\":\"");
    assert(at != NULL);
    sscanf(at + 11, "%31[^\"]", id);
}

static void ring_with_caller(char *id, int *preview) {
    char data[4096];
    ring_starts(preview);
    bus("*8*9#1#4*20##");
    wait_event("call.caller_identified", 1, data, sizeof(data));
    assert(strstr(data, "\"unit\":\"20\"") && strstr(data, "\"attribution\":\"caller_frame\""));
    call_id_of(data, id);
    assert_current(id);
}

static void call_api_action(const char *id, const char *action, int expected) {
    char path[96], data[4096];
    snprintf(path, sizeof(path), "/api/v1/calls/%s/actions/%s", id, action);
    int code = calls_api("POST", path, "", data, sizeof(data));
    if (code != expected) {
        fprintf(stderr, "%s: %d %s\n", path, code, data);
        abort();
    }
}

static void wait_byes(int count) {
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    while (atomic_load(&station_byes) < count) {
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(5000);
    }
}

/* Media close ends an unanswered call. */
static void lifecycle_unanswered(void) {
    char data[4096], id[32];
    int preview;
    ring_with_caller(id, &preview);
    atomic_store(&clock_offset, 29600);
    assert_current(id);
    bus("*8*3#1#4*411##");
    station_send("CANCEL", 1, NULL);
    wait_ring_code(200, 1);
    wait_event("call.ended", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"reason\":\"media_closed\""));
    close(preview);
    assert_current("");
    assert(count_events("call.answered") == 0);
}

/* HA answers and hangs up. */
static void lifecycle_ha_answer_ha_hangup(void) {
    char data[4096], id[32];
    int preview;
    ring_with_caller(id, &preview);
    atomic_store(&clock_offset, 13000);
    call_api_action(id, "answer", 200);
    wait_ring_code(200, 1);
    wait_event("call.answered", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"answered_by\":\"ha\""));
    bus("*8*2#1#4*11##");
    bus("*8*3#1#4*411##");
    bus("*8*100#1#4*20##");
    bus("*8*2#1#4*11##");
    bus("*8*100#1#4*20##");
    usleep(300000);
    assert(count_events("call.ended") == 0 && count_events("call.answered") == 1);
    assert_current(id);
    atomic_store(&clock_offset, 19900);
    call_api_action(id, "hangup", 200);
    wait_byes(1);
    wait_event("call.ended", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"reason\":\"hangup\""));
    close(preview);
    assert_current("");
}

/* Advance the clock through the keep-alive window and check its expiry. */
static void ha_answered_call_kept(void) {
    char data[4096], id[32];
    int preview;
    ring_with_caller(id, &preview);
    bus("*#8**35*2*0*0##");
    clock_stands();
    atomic_fetch_add(&clock_offset, 15000);
    keep_frames_stay(0);
    call_api_action(id, "answer", 200);
    wait_ring_code(200, 1);
    wait_event("call.answered", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"answered_by\":\"ha\""));
    bus("*8*2#1#4*11##");
    bus("*#8**35*6*0*0##");
    bus("*8*100#1#4*20##");
    atomic_fetch_add(&clock_offset, C300X_CALL_KEEP_CALL_MS - 1000);
    keep_frames_stay(0);
    /* The loop sleeps until the frame is due. */
    assert(c300x_call_hub_timeout_ms(&runtime->calls) == 1000);
    atomic_fetch_add(&clock_offset, 1000);
    wait_keep_frame(1, "*8*67*20##");
    bus("*8*40#1#4*20##");
    /* A frame the station refuses is counted as that and changes no time. */
    atomic_store(&keep_refused, 1);
    atomic_fetch_add(&clock_offset, C300X_CALL_KEEP_CALL_MS - 1000);
    keep_frames_stay(1);
    atomic_fetch_add(&clock_offset, 1000);
    wait_keep_frame(2, "*8*67*20##");
    atomic_fetch_add(&clock_offset, 18000);
    wait_keep_frame(3, "*8*67*20##");
    assert_current(id);
    assert(calls_api("GET", "/api/v1/calls", "", data, sizeof(data)) == 200);
    assert(strstr(data, "\"keepalives\":2,\"keepalive_errors\":1}"));
    atomic_fetch_add(&clock_offset, C300X_CALL_KEEP_STATION_MS - 1000);
    keep_frames_stay(3);
    assert_current(id);
    /* The station's timer ends the call. */
    bus("*8*3#1#4*411##");
    station_send("BYE", 2, NULL);
    wait_event("call.ended", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"reason\":\"media_closed\""));
    bus("*#8**35*0*0*0##");
    atomic_fetch_add(&clock_offset, 2 * C300X_CALL_KEEP_CALL_MS);
    keep_frames_stay(3);
    close(preview);
    assert_current("");
    assert(atomic_load(&station_byes) == 0);
}

static void ring_answer_three_rtsp_clients(void) {
    int preview;
    char id[32];
    struct c300x_video_status current;
    ring_with_caller(id, &preview);
    call_api_action(id, "answer", 200);
    wait_ring_code(200, 1);
    wait_event("call.answered", 1, NULL, 0);

    /* Keep the original video-only preview while the two answered offers
     * attach to the shared audio/video source. */
    int answer = rtsp_open();
    assert(rtsp_play(answer, "/doorbell") == 200);
    int replacement = rtsp_open();
    int code = rtsp_request(replacement, "DESCRIBE", "/doorbell", "");
    if (code != 200) fprintf(stderr, "third RTSP client DESCRIBE: %d\n", code);
    assert(code == 200);
    assert(rtsp_play(replacement, "/doorbell") == 200);
    status(&current);
    assert(current.clients == 3);
    assert_current(id);

    int extra = rtsp_open();
    assert(rtsp_request(extra, "DESCRIBE", "/doorbell", "") == 453);
    c300x_media_bridge_status(runtime->video, &current);
    assert(!strcmp(current.last_rtsp_reject_reason, "client_capacity"));
    close(extra);

    close(preview);
    wait_clients(2);
    assert_current(id);
    assert(rtsp_request(answer, "OPTIONS", "/doorbell", "") == 200);
    assert(rtsp_request(replacement, "OPTIONS", "/doorbell", "") == 200);

    int wrong_path = rtsp_open();
    assert(rtsp_request(wrong_path, "DESCRIBE", "/doorbell-video", "") == 453);
    c300x_media_bridge_status(runtime->video, &current);
    assert(!strcmp(current.last_rtsp_reject_reason, "incompatible_path"));
    close(wrong_path);
    wait_clients(2);

    call_api_action(id, "hangup", 200);
    wait_byes(1);
    wait_event("call.ended", 1, NULL, 0);
    close(answer);
    close(replacement);
    wait_clients(0);
    assert_current("");
}

/* Three clients watch a ring, one of them the entrance's preview. The answer
 * retires that one, and the recording of the answered call takes its place.
 * The agent's loop looks at the call before it sends the answer's reply
 * (c300x_call_hub_tick before c300x_video_control_tick); this case calls
 * the route itself, so it waits for that look. */
static void ring_answer_takes_the_entrance_preview_place(void) {
    int preview;
    char id[32], path[96], track[120];
    struct c300x_video_status current;
    ring_with_caller(id, &preview);
    int second = rtsp_open();
    assert(rtsp_play(second, "/doorbell-video") == 200);
    status(&current);
    assert(current.clients == 2 && current.ring_preview_clients == 0 && current.max_clients == 3);
    snprintf(path, sizeof(path), "/ring-preview/%s/20", id);
    snprintf(track, sizeof(track), "%s/streamid=1", path);
    int entrance = rtsp_open();
    assert(rtsp_request(entrance, "DESCRIBE", path, "") == 200);
    assert(rtsp_request(entrance, "SETUP", track, "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n") == 200);
    assert(rtsp_request(entrance, "PLAY", path, "") == 200);
    status(&current);
    assert(current.clients == 3 && current.ring_preview_clients == 1 && current.max_clients == 3);
    int extra = rtsp_open();
    assert(rtsp_request(extra, "DESCRIBE", "/doorbell-video", "") == 453);
    close(extra);

    call_api_action(id, "answer", 200);
    wait_clients(2);
    status(&current);
    assert(current.clients == 2 && current.ring_preview_clients == 0 && current.max_clients == 3);
    /* Retired, not gone: its connection still holds its place when the recording comes. */
    int recording = rtsp_open();
    int code = rtsp_play(recording, "/doorbell");
    if (code != 200) {
        c300x_media_bridge_status(runtime->video, &current);
        fprintf(stderr, "recording after the answer: %d %s\n", code, current.last_rtsp_reject_reason);
    }
    assert(code == 200);
    status(&current);
    assert(current.clients == 3 && current.ring_preview_clients == 0);
    /* The picture-only previews of the station path stay. */
    assert(rtsp_request(preview, "OPTIONS", "/doorbell-video", "") == 200);
    assert(rtsp_request(second, "OPTIONS", "/doorbell-video", "") == 200);
    wait_ring_code(200, 1);
    wait_event("call.answered", 1, NULL, 0);

    call_api_action(id, "hangup", 200);
    wait_byes(1);
    wait_event("call.ended", 1, NULL, 0);
    close(recording);
    close(entrance);
    close(second);
    close(preview);
    wait_clients(0);
    assert_current("");
}

/* A cancelled agent leg does not end a display call. */
static void lifecycle_station_answer_station_hangup(void) {
    char data[4096], id[32], path[96];
    int preview;
    ring_with_caller(id, &preview);
    bus("*8*84*11##");
    bus("*8*85*11##");
    station_send("CANCEL", 1, NULL);
    wait_ring_code(200, 1);
    usleep(300000);
    bus("*8*2#1#4*11##");
    wait_event("call.answered", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"answered_by\":\"station\""));
    wait_event("doorbell.media.closed", 1, data, sizeof(data));
    assert(payload_external(data));
    snprintf(path, sizeof(path), "{\"kind\":\"ring\",\"call_id\":\"%s\",", id);
    assert(strncmp(data, path, strlen(path)) == 0);
    close(preview);
    bus("*8*100#1#4*20##");
    usleep(300000);
    assert(count_events("call.ended") == 0);
    assert_current(id);
    atomic_store(&clock_offset, 60000);
    bus("*8*3#1#4*411##");
    wait_event("call.ended", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"reason\":\"media_closed\""));
    assert_current("");
    assert(atomic_load(&station_byes) == 0);
    /* The display call's bus end frame is the ring's close. */
    wait_event("doorbell.media.closed", 2, data, sizeof(data));
    snprintf(path, sizeof(path), "{\"raw\":\"*8*3#1#4*411##\",\"kind\":\"ring\",\"call_id\":\"%s\",", id);
    assert(strncmp(data, path, strlen(path)) == 0);
}

/* The station ends the answered call. */
static void lifecycle_ha_answer_station_hangup(void) {
    char data[4096], id[32];
    int preview;
    ring_with_caller(id, &preview);
    atomic_store(&clock_offset, 17100);
    call_api_action(id, "answer", 200);
    wait_ring_code(200, 1);
    bus("*8*2#1#4*11##");
    bus("*8*3#1#4*411##");
    bus("*8*100#1#4*20##");
    usleep(300000);
    assert_current(id);
    atomic_store(&clock_offset, 77400);
    bus("*8*3#1#4*411##");
    usleep(300000);
    assert_current(id);
    station_send("BYE", 2, NULL);
    wait_event("call.ended", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"reason\":\"media_closed\""));
    close(preview);
    assert_current("");
    assert(atomic_load(&station_byes) == 0);
}

/* Status changes during a view must not stop it. */
static void lifecycle_ondemand_view(void) {
    char data[4096], id[32];
    atomic_store(&station_busy, 0);
    assert(c300x_video_activate(runtime->video, 1, NULL));
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 200);
    bus("*8*1#5#4#20*11##");
    wait_event("call.view_started", 1, data, sizeof(data));
    assert(strstr(data, "\"unit\":\"20\""));
    call_id_of(data, id);
    bus("*8*9#5#4*20##");
    bus("*8*2#5#4*11##");
    bus("*8*3#5#4*411##");
    bus("*8*100#5#4*20##");
    usleep(300000);
    assert(count_events("call.ended") == 0 && count_events("call.answered") == 0);
    assert(calls_api("GET", "/api/v1/calls", "", data, sizeof(data)) == 200);
    assert(strstr(data, "\"state\":\"viewing\""));
    assert_current(id);
    /* Stopped elsewhere (HA's stop button): the view's media closes. */
    c300x_video_stop(runtime->video);
    wait_byes(1);
    wait_event("call.ended", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"kind\":\"view\",\"reason\":\"media_closed\""));
    close(fd);
    assert_current("");
}

/* Live view changed from High to Low while the station camera is open: the
 * 20 s renew and the stop keep the branch the view started on, so the
 * station never streams both branches to one port or keeps the old one. */
static void live_quality_kept(void) {
    char data[4096];
    atomic_store(&station_busy, 0);
    assert(c300x_video_activate(runtime->video, 1, NULL));
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 200);
    bus("*8*1#5#4#20*11##");
    wait_event("call.view_started", 1, data, sizeof(data));
    assert(atomic_load(&takeover_quality) == 0);
    __atomic_store_n(&runtime->config->video_av_high_resolution, 0, __ATOMIC_RELAXED);
    atomic_store(&clock_offset, 21000);
    for (int i = 0; i < 300 && atomic_load(&renewals) == 0; ++i) usleep(10000);
    assert(atomic_load(&renewals) > 0 && atomic_load(&renew_quality) == 0);
    c300x_video_stop(runtime->video);
    wait_byes(1);
    for (int i = 0; i < 300 && atomic_load(&media_stops) == 0; ++i) usleep(10000);
    assert(atomic_load(&media_stops) == 1 && atomic_load(&stop_quality) == 0);
    close(fd);
}

/* A ring with no RTSP client on the ring preview. */
static void ring_without_preview(char *id, int nth) {
    char data[4096];
    bus("*8*1#1#4#21*11##");
    station_send("INVITE", nth, station_sdp);
    wait_ring_code(183, nth);
    wait_event("doorbell.pressed", nth, data, sizeof(data));
    call_id_of(data, id);
}

/* The display answers while no preview client holds the ring leg: the
 * leg's close comes before the answer frame. */
static void display_answer_without_preview(void) {
    char data[4096], id[32];
    ring_without_preview(id, 1);
    bus("*8*9#1#4*20##");
    wait_event("call.caller_identified", 1, NULL, 0);
    station_send("CANCEL", 1, NULL);
    wait_ring_code(200, 1);
    wait_event("doorbell.media.closed", 1, data, sizeof(data));
    assert(!payload_external(data));
    usleep(300000);
    bus("*8*2#1#4*11##");
    wait_event("call.answered", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"answered_by\":\"station\""));
    usleep(2000000);
    assert(count_events("call.ended") == 0);
    assert_current(id);
    atomic_store(&clock_offset, 60000);
    bus("*8*3#1#4*411##");
    wait_event("call.ended", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"reason\":\"media_closed\""));
    assert_current("");
}

/* Accept the app answer after ringing ends. */
static void app_answer_end_frame_first(void) {
    char data[4096], id[32];
    int preview;
    ring_with_caller(id, &preview);
    bus("*8*3#1#4*411##");
    bus("*8*2#1#4*11##");
    wait_event("call.answered", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"answered_by\":\"station\""));
    station_send("CANCEL", 1, NULL);
    wait_ring_code(200, 1);
    close(preview);
    usleep(2000000);
    assert(count_events("call.ended") == 0);
    assert_current(id);
    /* No end frame reaches the agent: the display call's 60 s limit and
     * the agent's guard end the call. */
    atomic_store(&clock_offset, 66000);
    wait_event("call.ended", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"reason\":\"media_closed\""));
    assert_current("");
}

/* The display answers and its end frame is lost: after the agent's 65 s
 * display guard the call is over and HA can answer the next ring. */
static void display_answer_end_lost_call(void) {
    char data[4096], id[32], next[32];
    int preview;
    ring_with_caller(id, &preview);
    bus("*8*84*11##");
    bus("*8*85*11##");
    station_send("CANCEL", 1, NULL);
    wait_ring_code(200, 1);
    usleep(300000);
    bus("*8*2#1#4*11##");
    wait_event("call.answered", 1, data, sizeof(data));
    assert(strstr(data, "\"answered_by\":\"station\""));
    wait_event("doorbell.media.closed", 1, data, sizeof(data));
    assert(payload_external(data));
    close(preview);
    usleep(300000);
    assert(count_events("call.ended") == 0);
    atomic_store(&clock_offset, 66000);
    wait_event("call.ended", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"reason\":\"media_closed\""));
    assert_current("");
    ring_without_preview(next, 2);
    assert(strcmp(next, id) != 0);
    assert_current(next);
    call_api_action(next, "answer", 200);
    wait_event("call.answered", 2, data, sizeof(data));
    assert(strstr(data, next) && strstr(data, "\"answered_by\":\"ha\""));
}

/* Duplicate rings and late caller identification belong to one call. */
static void answer_before_caller(void) {
    char data[4096], id[32];
    int preview;
    ring_starts(&preview);
    wait_event("doorbell.pressed", 1, data, sizeof(data));
    call_id_of(data, id);
    call_api_action(id, "answer", 200);
    wait_ring_code(200, 1);
    wait_event("call.answered", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"answered_by\":\"ha\""));
    bus("*8*9#1#4*20##");
    bus("*8*1#1#4#21*11##");
    bus("*8*1#1#4#21*11##");
    bus("*8*9#1#4*20##");
    wait_event("call.caller_identified", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"unit\":\"20\"") && strstr(data, "\"attribution\":\"caller_frame\""));
    usleep(1300000);
    assert(count_events("doorbell.pressed") == 1);
    assert(count_events("call.caller_identified") == 1);
    assert(calls_api("GET", "/api/v1/calls", "", data, sizeof(data)) == 200);
    assert(strstr(data, "-2\"") == NULL);
    assert_current(id);
    close(preview);
}

/* HA's answer waits for the media worker and its caller leaves before it
 * runs; the display then answers: that answer is the station's. */
static void abandoned_answer_then_station(void) {
    static struct c300x_request_queue queue;
    static struct request request;
    char data[4096], id[32];
    int preview, fds[2];
    ring_with_caller(id, &preview);
    assert(c300x_video_control_init(&runtime->video_control, &queue));
    runtime->video_control.worker.owner_fd = 4242;
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, fds) == 0);
    memset(&request, 0, sizeof(request));
    snprintf(request.method, sizeof(request.method), "POST");
    snprintf(request.path, sizeof(request.path), "/api/v1/calls/%s/actions/answer", id);
    struct c300x_call_routes routes = {&runtime->calls, &runtime->video_control, runtime->video, NULL};
    c300x_video_control_begin(&runtime->video_control, fds[0]);
    assert(c300x_http_calls_route(fds[0], &routes, &request));
    assert(c300x_video_control_deferred(&runtime->video_control));
    c300x_video_control_end(&runtime->video_control, 1);
    c300x_video_control_abandon(&runtime->video_control, fds[0]);
    close(fds[0]);
    close(fds[1]);
    runtime->video_control.worker.owner_fd = C300X_REQUEST_WORKER_FREE;
    runtime->video_control.worker.armed_fd = -1;
    bus("*8*84*11##");
    bus("*8*85*11##");
    station_send("CANCEL", 1, NULL);
    wait_ring_code(200, 1);
    usleep(300000);
    bus("*8*2#1#4*11##");
    wait_event("call.answered", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"answered_by\":\"station\""));
    close(preview);
}

/* HA's on-demand view is the current call; the card ends it with the
 * call's hang-up. */
static void view_is_current(void) {
    char data[4096], id[32];
    atomic_store(&station_busy, 0);
    assert(c300x_video_activate(runtime->video, 1, NULL));
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 200);
    bus("*8*1#5#4#20*11##");
    wait_event("call.view_started", 1, data, sizeof(data));
    call_id_of(data, id);
    assert(calls_api("GET", "/api/v1/calls", "", data, sizeof(data)) == 200);
    assert(strstr(data, "\"state\":\"viewing\""));
    assert_current(id);
    call_api_action(id, "hangup", 200);
    wait_byes(1);
    wait_event("call.ended", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"kind\":\"view\",\"reason\":\"hangup\""));
    close(fd);
    assert_current("");
}

/* HA's answer is refused (the agent has no ring leg: only the bus rang);
 * the display then answers: that answer is the station's, not HA's. */
static void refused_answer_then_station(void) {
    char data[4096], id[32];
    bus("*8*1#1#4#21*11##");
    wait_event("doorbell.pressed", 1, NULL, 0);
    bus("*8*9#1#4*20##");
    wait_event("call.caller_identified", 1, data, sizeof(data));
    call_id_of(data, id);
    call_api_action(id, "answer", 409);
    bus("*8*2#1#4*11##");
    wait_event("call.answered", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"answered_by\":\"station\""));
}

/* Smartphone forwarding on or blocked: only the bus rings, the agent has no
 * ring leg. HA's live view during the ring answers nothing: the station
 * still rings. The agent's answer of its own ring leg is HA's. */
static void view_during_bus_ring(void) {
    char data[4096], id[32];
    atomic_store(&station_busy, 0);
    bus("*8*1#1#4#21*11##");
    bus("*8*9#1#4*20##");
    wait_event("call.caller_identified", 1, data, sizeof(data));
    call_id_of(data, id);
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{}", data, sizeof(data)) == 200);
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 200);
    wait_event("doorbell.view_requested", 1, data, sizeof(data));
    assert(strstr(data, "\"media\"") == NULL);
    usleep(300000);
    assert(count_events("call.answered") == 0);
    assert(calls_api("GET", "/api/v1/calls", "", data, sizeof(data)) == 200);
    assert(strstr(data, "\"kind\":\"ring\",\"state\":\"ringing\""));
    assert_current(id);
    c300x_video_stop(runtime->video);
    wait_byes(1);
    close(fd);
}

/* GET /api/v1/calls: whether a view frame since the call started showed
 * anything but the call's unit. */
static bool display_other_in_calls(const char *id) {
    char data[4096], key[64];
    assert(calls_api("GET", "/api/v1/calls", "", data, sizeof(data)) == 200);
    snprintf(key, sizeof(key), "{\"call_id\":\"%s\"", id);
    const char *at = strstr(data, key);
    assert(at != NULL);
    at = strstr(at, "\"display_other\":");
    assert(at != NULL);
    return strncmp(at + 16, "true", 4) == 0;
}

/* A view of another unit invalidates the association. */
static void display_other_mid_ring(void) {
    char data[4096], id[32];
    atomic_store(&station_busy, 0);
    bus("*8*1#1#4#21*11##");
    bus("*8*9#1#4*20##");
    wait_event("call.caller_identified", 1, data, sizeof(data));
    call_id_of(data, id);
    assert(!display_other_in_calls(id));
    bus("*8*1#5#4#20*11##");
    wait_event("doorbell.view_requested", 1, NULL, 0);
    assert(!display_other_in_calls(id));
    bus("*8*1#5#4#22*11##");
    wait_event("doorbell.view_requested", 2, NULL, 0);
    assert(display_other_in_calls(id));
    bus("*8*1#5#4#20*11##");
    wait_event("doorbell.view_requested", 3, NULL, 0);
    assert(display_other_in_calls(id));
    assert_current(id);
}

/* The ringing unit's caller frame, then another unit's in the same press
 * (its own press fell in the duplicate window): the call moves to 21 and
 * no longer proves one unit. */
static void caller_changes_mid_press(void) {
    char data[4096], id[32];
    atomic_store(&station_busy, 0);
    bus("*8*1#1#4#21*11##");
    bus("*8*9#1#4*20##");
    wait_event("call.caller_identified", 1, data, sizeof(data));
    call_id_of(data, id);
    assert(!display_other_in_calls(id));
    bus("*8*9#1#4*21##");
    wait_event("call.caller_identified", 2, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"unit\":\"21\"") && strstr(data, "\"press_seq\":1"));
    assert(display_other_in_calls(id));
}

/* An on-demand view does not count as a display answer. */
static void view_state6_during_bus_ring(void) {
    char data[4096], id[32];
    atomic_store(&station_busy, 0);
    bus("*8*1#1#4#21*11##");
    bus("*#8**35*1*0*0##");
    bus("*8*9#1#4*21##");
    wait_event("call.caller_identified", 1, data, sizeof(data));
    call_id_of(data, id);
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{}", data, sizeof(data)) == 200);
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 200);
    wait_event("doorbell.view_requested", 1, NULL, 0);
    bus("*8*1#5#4#21*11##");
    bus("*#8**35*3*0*0##");
    bus("*8*2#5#4*11##");
    bus("*#8**35*6*0*0##");
    wait_event("station.call_state", 3, data, sizeof(data));
    assert(strstr(data, "\"code\":6"));
    usleep(300000);
    assert(count_events("call.answered") == 0);
    assert(calls_api("GET", "/api/v1/calls", "", data, sizeof(data)) == 200);
    assert(strstr(data, "\"kind\":\"ring\",\"state\":\"ringing\""));
    assert_current(id);
    /* After the view's start transition (3.5 s), in which an answer frame is
     * taken for the view's own. */
    atomic_store(&clock_offset, 4000);
    bus("*8*2#1#4*11##");
    wait_event("call.answered", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"answered_by\":\"station\""));
    c300x_video_stop(runtime->video);
    wait_byes(1);
    close(fd);
}

/* HA views, a visitor rings (bus only), HA stops its view: the view call
 * ends, the ring call rings on until its own end (here the station's idle). */
static void view_close_keeps_ring(void) {
    char data[4096], id[32], view[32], fields[96];
    atomic_store(&station_busy, 0);
    assert(c300x_video_activate(runtime->video, 1, NULL));
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 200);
    bus("*8*1#5#4#20*11##");
    wait_event("call.view_started", 1, data, sizeof(data));
    call_id_of(data, view);
    bus("*8*1#1#4#21*11##");
    bus("*8*9#1#4*21##");
    wait_event("call.caller_identified", 1, data, sizeof(data));
    call_id_of(data, id);
    c300x_video_stop(runtime->video);
    wait_byes(1);
    wait_event("call.ended", 1, data, sizeof(data));
    assert(strstr(data, "\"kind\":\"view\"") && strstr(data, id) == NULL);
    /* The close names its media and its call: the view's, not the ring's. */
    wait_event("doorbell.media.closed", 1, data, sizeof(data));
    snprintf(fields, sizeof(fields), "{\"kind\":\"view\",\"call_id\":\"%s\",", view);
    assert(strstr(data, "\"media\"") == NULL && strncmp(data, fields, strlen(fields)) == 0);
    usleep(2000000);
    assert(count_events("call.ended") == 1 && count_events("call.answered") == 0);
    assert_current(id);
    bus("*#8**35*0*0*0##");
    wait_event("call.ended", 2, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"reason\":\"station_idle\""));
    close(fd);
}

/* A live view runs when a visitor rings, and a second viewer opens the ring.
 * The one who started the view leaves first. The second viewer did not start
 * it, but the station's camera must still close once nobody watches: with the
 * ring's end while the viewer is connected, by the viewer's own TEARDOWN after
 * it, or at the ring's end when the viewer left during the ring. A connection
 * that takes the ring over meanwhile stays connected. */
enum last_viewer {STAYS, TEARS_DOWN, LEFT_BEFORE, REPLACED};
static void view_left_during_ring(enum last_viewer last) {
    struct c300x_video_status current;
    atomic_store(&station_busy, 0);
    assert(c300x_video_activate(runtime->video, 1, NULL));
    int viewer = rtsp_open();
    assert(rtsp_play(viewer, "/doorbell-video") == 200);
    wait_event("doorbell.view_requested", 1, NULL, 0);
    int second;
    ring_starts(&second);
    close(viewer);
    wait_clients(1);
    if (last == LEFT_BEFORE || last == REPLACED) {
        close(second);
        wait_clients(0);
    }
    if (last == REPLACED) {
        second = rtsp_open();
        assert(rtsp_play(second, "/doorbell-video") == 200);
        usleep(1500000);
        assert(rtsp_request(second, "OPTIONS", "/doorbell-video", "") == 200);
    }
    assert(atomic_load(&station_byes) == 0 && atomic_load(&media_stops) == 0);
    station_send("CANCEL", 1, NULL);
    wait_ring_code(200, 1);
    if (last == TEARS_DOWN) {
        do {
            usleep(1000);
            status(&current);
        } while (current.ring_call_active);
        assert(rtsp_request(second, "TEARDOWN", "/doorbell-video", "") == 200);
    }
    wait_byes(1);
    for (int i = 0; i < 300 && atomic_load(&media_stops) == 0; ++i) usleep(10000);
    usleep(300000);
    status(&current);
    assert(atomic_load(&media_stops) == 1 && atomic_load(&station_byes) == 1);
    assert(!current.bridge_media_active && current.clients == 0);
    if (last != LEFT_BEFORE) close(second);
}

/* The station hangs up the live view while a visitor rings: the ring's
 * preview stays connected. */
static void view_bye_keeps_ring_preview(void) {
    atomic_store(&station_busy, 0);
    assert(c300x_video_activate(runtime->video, 1, NULL));
    int viewer = rtsp_open();
    assert(rtsp_play(viewer, "/doorbell-video") == 200);
    wait_event("doorbell.view_requested", 1, NULL, 0);
    int preview;
    ring_starts(&preview);
    assert(c300x_media_sip_send_all(atomic_load(&scoped_sip_fd), scoped_peer_bye, strlen(scoped_peer_bye)) > 0);
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    while (!atomic_load(&scoped_bye_ack)) {
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(1000);
    }
    usleep(300000);
    assert(rtsp_request(preview, "OPTIONS", "/doorbell-video", "") == 200);
    station_send("CANCEL", 1, NULL);
    wait_ring_code(200, 1);
    close(viewer);
    close(preview);
    wait_clients(0);
}

/* The station hangs up the live view during a ring that is then answered:
 * the ring's end also closes the viewer of the view that already ended. */
static void view_bye_then_answered_ring(void) {
    atomic_store(&station_busy, 0);
    assert(c300x_video_activate(runtime->video, 1, NULL));
    int viewer = rtsp_open();
    assert(rtsp_play(viewer, "/doorbell-video") == 200);
    wait_event("doorbell.view_requested", 1, NULL, 0);
    int preview;
    ring_starts(&preview);
    assert(c300x_media_sip_send_all(atomic_load(&scoped_sip_fd), scoped_peer_bye, strlen(scoped_peer_bye)) > 0);
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    while (!atomic_load(&scoped_bye_ack)) {
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(1000);
    }
    assert(c300x_video_doorbell_call_answer(runtime->video));
    wait_ring_code(200, 1);
    station_send("BYE", 2, NULL);
    wait_clients(0);
    close(viewer);
    close(preview);
}

/* The viewer leaves during a ring while another connection has set up but
 * not played: the ring's end still closes the view nobody watches. */
static void view_left_unplayed(void) {
    struct c300x_video_status current;
    char id[32];
    atomic_store(&station_busy, 0);
    assert(c300x_video_activate(runtime->video, 1, NULL));
    int viewer = rtsp_open();
    assert(rtsp_play(viewer, "/doorbell-video") == 200);
    wait_event("doorbell.view_requested", 1, NULL, 0);
    ring_without_preview(id, 1);
    int waiting = rtsp_open();
    assert(rtsp_request(waiting, "DESCRIBE", "/doorbell-video", "") == 200);
    assert(rtsp_request(waiting, "SETUP", "/doorbell-video", "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n") == 200);
    close(viewer);
    wait_clients(1);
    assert(atomic_load(&media_stops) == 0);
    station_send("CANCEL", 1, NULL);
    wait_ring_code(200, 1);
    wait_byes(1);
    for (int i = 0; i < 300 && atomic_load(&media_stops) == 0; ++i) usleep(10000);
    status(&current);
    assert(atomic_load(&media_stops) == 1 && !current.bridge_media_active);
    close(waiting);
}

/* The only viewer closes the live view while a visitor rings: the ring
 * keeps the shared talkback, so HA's answer can still speak to the door. */
static void view_close_keeps_ring_talkback(void) {
    atomic_store(&station_busy, 0);
    assert(c300x_video_activate(runtime->video, 1, NULL));
    int viewer = rtsp_open();
    assert(rtsp_play(viewer, "/doorbell") == 200);
    wait_event("doorbell.view_requested", 1, NULL, 0);
    char id[32];
    ring_without_preview(id, 1);
    close(viewer);
    wait_clients(0);
    for (int i = 0; i < 300 && atomic_load(&media_stops) == 0; ++i) usleep(10000);
    assert(atomic_load(&media_stops) == 1);
    int preview = rtsp_open();
    assert(rtsp_play(preview, "/doorbell-video") == 200);
    rtsp_playing(preview, "/doorbell-video");
    assert(c300x_video_doorbell_call_answer(runtime->video));
    wait_ring_code(200, 1);
    assert(c300x_media_ring_talkback_peer_ready(runtime->video, preview));
    station_send("BYE", 2, NULL);
    close(preview);
}

/* The display views unit 20, unit 21 rings: the display's view end ends
 * the view call only. */
static void display_view_end_keeps_ring(void) {
    char data[4096], id[32];
    bus("*8*1#5#4#20*11##");
    wait_event("call.view_started", 1, NULL, 0);
    bus("*8*1#1#4#21*11##");
    bus("*8*9#1#4*21##");
    wait_event("call.caller_identified", 1, data, sizeof(data));
    call_id_of(data, id);
    bus("*8*3#5#4*411##");
    wait_event("call.ended", 1, data, sizeof(data));
    assert(strstr(data, "\"unit\":\"20\",\"kind\":\"view\""));
    usleep(2000000);
    assert(count_events("call.ended") == 1 && count_events("call.answered") == 0);
    assert_current(id);
}

/* The display views unit 20, unit 21 rings (bus only), the view ends,
 * then the ring ends unanswered with its bus end frame. The agent has no
 * media of that ring, so the frame is no media close and ends nothing; the
 * station's idle ends the ring call. */
static void unanswered_bus_ring_end_frame(void) {
    char data[4096], id[32];
    bus("*8*1#5#4#20*11##");
    wait_event("call.view_started", 1, NULL, 0);
    bus("*8*1#1#4#21*11##");
    bus("*8*9#1#4*21##");
    wait_event("call.caller_identified", 1, data, sizeof(data));
    call_id_of(data, id);
    bus("*8*3#5#4*411##");
    wait_event("call.ended", 1, data, sizeof(data));
    assert(strstr(data, "\"kind\":\"view\""));
    bus("*8*3#1#4*411##");
    usleep(2000000);
    assert(count_events("doorbell.media.closed") == 1 && count_events("call.ended") == 1);
    assert_current(id);
    bus("*#8**35*0*0*0##");
    wait_event("call.ended", 2, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"reason\":\"station_idle\""));
    assert_current("");
}

/* The display views unit 20: the agent cannot end that view. HA's hang-up
 * is refused (409 station_busy), nothing reaches the station, the view
 * call goes on. HA's own view still ends with its hang-up (view_is_current). */
static void display_view_hangup(void) {
    char data[4096], id[32], path[96];
    struct c300x_video_status current;
    bus("*8*1#5#4#20*11##");
    wait_event("call.view_started", 1, data, sizeof(data));
    call_id_of(data, id);
    snprintf(path, sizeof(path), "/api/v1/calls/%s/actions/hangup", id);
    assert(calls_api("POST", path, "", data, sizeof(data)) == 409);
    assert(strstr(data, "{\"ok\":false,\"error\":\"station_busy\"}"));
    usleep(300000);
    assert(count_events("call.ended") == 0 && count_events("doorbell.media.closed") == 0);
    assert_current(id);
    status(&current);
    assert(current.external_media_active);
    assert(atomic_load(&station_byes) == 0);
}

/* The display answers the ring (the agent's leg is cancelled): the agent
 * holds no leg of the call. HA's hang-up is refused (409 station_busy),
 * nothing reaches the station, the call goes on until the display ends it. */
static void display_answered_hangup(void) {
    char data[4096], id[32], path[96];
    int preview;
    ring_starts(&preview);
    bus("*8*9#1#4*21##");
    wait_event("call.caller_identified", 1, data, sizeof(data));
    call_id_of(data, id);
    assert(calls_api("GET", "/api/v1/calls", "", data, sizeof(data)) == 200);
    assert(strstr(data, "\"state\":\"ringing\""));
    expect_call_hangup(strstr(data, "\r\n\r\n") + 4, id, 1);
    bus("*8*84*11##");
    bus("*8*85*11##");
    station_send("CANCEL", 1, NULL);
    wait_ring_code(200, 1);
    usleep(300000);
    bus("*8*2#1#4*11##");
    wait_event("call.answered", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"answered_by\":\"station\""));
    close(preview);
    wait_clients(0);
    assert(calls_api("GET", "/api/v1/calls", "", data, sizeof(data)) == 200);
    assert(strstr(data, "\"state\":\"answered\""));
    expect_call_hangup(strstr(data, "\r\n\r\n") + 4, id, 0);
    snprintf(path, sizeof(path), "/api/v1/calls/%s/actions/hangup", id);
    assert(calls_api("POST", path, "", data, sizeof(data)) == 409);
    assert(strstr(data, "{\"ok\":false,\"error\":\"station_busy\"}"));
    usleep(300000);
    assert(count_events("call.ended") == 0 && atomic_load(&station_byes) == 0);
    assert_current(id);
    atomic_store(&clock_offset, 60000);
    bus("*8*3#1#4*411##");
    wait_event("call.ended", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"reason\":\"media_closed\""));
}

/* Only the bus rings (no ring leg of the agent) while HA's live view runs:
 * HA's hang-up of the ring call is refused (409 ring_call_not_active) and
 * stops nothing, the view neither; the ring call stays current, the
 * display still answers it. */
static void bus_ring_hangup_during_view(void) {
    char data[4096], id[32], path[96];
    struct c300x_video_status current;
    atomic_store(&station_busy, 0);
    bus("*8*1#1#4#21*11##");
    bus("*8*9#1#4*21##");
    wait_event("call.caller_identified", 1, data, sizeof(data));
    call_id_of(data, id);
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{}", data, sizeof(data)) == 200);
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 200);
    wait_event("doorbell.view_requested", 1, NULL, 0);
    assert(calls_api("GET", "/api/v1/calls", "", data, sizeof(data)) == 200);
    assert(strstr(data, "\"kind\":\"ring\",\"state\":\"ringing\""));
    expect_call_hangup(strstr(data, "\r\n\r\n") + 4, id, 0);
    snprintf(path, sizeof(path), "/api/v1/calls/%s/actions/hangup", id);
    assert(calls_api("POST", path, "", data, sizeof(data)) == 409);
    assert(strstr(data, "{\"ok\":false,\"error\":\"ring_call_not_active\"}"));
    /* The media layer's ring hang-up stops no view either. */
    c300x_video_doorbell_call_hangup(runtime->video);
    usleep(300000);
    status(&current);
    assert(current.call_active && current.clients == 1);
    assert(atomic_load(&station_byes) == 0);
    assert(count_events("call.ended") == 0 && count_events("doorbell.media.closed") == 0);
    assert_current(id);
    /* After the view's start transition (3.5 s), in which an answer frame is
     * taken for the view's own. */
    atomic_store(&clock_offset, 4000);
    bus("*8*2#1#4*11##");
    wait_event("call.answered", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"answered_by\":\"station\""));
    c300x_video_stop(runtime->video);
    wait_byes(1);
    close(fd);
}

static void ring_preview_teardown_after_cancel(void) {
    char id[32], path[96], track[120];
    int station_preview;
    ring_with_caller(id, &station_preview);
    snprintf(path, sizeof(path), "/ring-preview/%s/20", id);
    snprintf(track, sizeof(track), "%s/streamid=1", path);
    int preview = rtsp_open();
    assert(rtsp_request(preview, "DESCRIBE", path, "") == 200);
    assert(rtsp_request(preview, "SETUP", track, "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n") == 200);
    assert(rtsp_request(preview, "PLAY", path, "") == 200);
    station_send("CANCEL", 1, NULL);
    wait_ring_code(200, 1);
    wait_event("call.ended", 1, NULL, 0);
    assert(rtsp_request(preview, "TEARDOWN", path, "") == 200);
    close(preview);
    close(station_preview);
}

static void capture_without_caller_frame(void) {
    char data[4096], id[32], path[96];
    int preview;
    ring_starts(&preview);
    wait_event("doorbell.pressed", 1, data, sizeof(data));
    call_id_of(data, id);
    snprintf(path, sizeof(path), "/api/v1/calls/%s/actions/answer-capture", id);
    assert(calls_api("POST", path, "{\"unit\":\"20\",\"press_seq\":1}", data, sizeof(data)) == 409);
    assert(calls_api("POST", path, "{\"press_seq\":2}", data, sizeof(data)) == 409);
    assert(calls_api("POST", path, "{\"press_seq\":1}", data, sizeof(data)) == 200);
    wait_event("call.answered", 1, data, sizeof(data));
    snprintf(path, sizeof(path), "/api/v1/calls/%s/actions/hangup-capture", id);
    assert(calls_api("POST", path, "{\"press_seq\":1}", data, sizeof(data)) == 200);
    wait_event("call.ended", 1, data, sizeof(data));
    close(preview);
}

static void capture_answer_checks_press(void) {
    char data[4096], id[32], path[96];
    int preview;
    ring_with_caller(id, &preview);
    snprintf(path, sizeof(path), "/api/v1/calls/%s/actions/answer-capture", id);
    assert(calls_api("POST", path, "{\"unit\":\"21\",\"press_seq\":1}", data, sizeof(data)) == 409);
    assert(calls_api("POST", path, "{\"unit\":\"20\",\"press_seq\":2}", data, sizeof(data)) == 409);
    assert(count_events("call.answered") == 0);
    assert(calls_api("POST", path, "{\"unit\":\"20\",\"press_seq\":1}", data, sizeof(data)) == 200);
    wait_event("call.answered", 1, data, sizeof(data));
    /* A delayed automation must not claim an already answered conversation. */
    assert(calls_api("POST", path, "{\"unit\":\"20\",\"press_seq\":1}", data, sizeof(data)) == 409);
    assert(count_events("call.answered") == 1);
    snprintf(path, sizeof(path), "/api/v1/calls/%s/actions/hangup-capture", id);
    assert(calls_api("POST", path, "{\"unit\":\"20\",\"press_seq\":2}", data, sizeof(data)) == 409);
    assert(calls_api("POST", path, "{\"unit\":\"20\",\"press_seq\":1}", data, sizeof(data)) == 200);
    wait_event("call.ended", 1, data, sizeof(data));
    close(preview);
}

static void agent_answer_is_ha(void) {
    char data[4096], id[32];
    int preview;
    ring_with_caller(id, &preview);
    assert(c300x_video_doorbell_call_answer(runtime->video));
    wait_ring_code(200, 1);
    wait_event("call.answered", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"answered_by\":\"ha\""));
    wait_event("doorbell.view_requested", 1, data, sizeof(data));
    assert(strstr(data, "\"media\"") == NULL && strstr(data, id));
    /* A delayed live-view stop must not end the conversation that replaced it. */
    int result = 0;
    const char *error = NULL;
    struct c300x_video_status current;
    assert(c300x_video_control_run(&runtime->video_control, runtime->video, C300X_VIDEO_CONTROL_STOP,
                                   0, NULL, &result, &error) == C300X_VIDEO_CONTROL_DONE);
    status(&current);
    assert(current.ring_call_active && current.ring_answered && !current.ring_hangup_requested);
    close(preview);
}

/* The agent's own event of its ring leg's answer is Home Assistant's
 * answer by itself, also when the leg's answer state is gone by the time
 * the event is read: here no ring leg reports one. */
static void own_ring_answer_is_ha(void) {
    char data[4096], id[32];
    struct c300x_video_status current;
    bus("*8*1#1#4#21*11##");
    bus("*8*9#1#4*21##");
    wait_event("call.caller_identified", 1, data, sizeof(data));
    call_id_of(data, id);
    status(&current);
    assert(!current.ring_answered && !current.ring_answer_requested);
    dispatch_video_event(runtime, "doorbell.view_requested", C300X_VIDEO_EVENT_RING, 0);
    wait_event("call.answered", 1, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"answered_by\":\"ha\""));
}

/* A bus ring without the agent's ring leg: until the caller frame names
 * its unit, video of the current call has none (409 call_unit_pending, no
 * view of the default unit); then the view is the caller's. */
static void pending_unit_video(void) {
    char data[4096];
    atomic_store(&station_busy, 0);
    /* The caller wait is a second of the agent's clock, which stands at the
     * press while the case asks inside it. */
    clock_stands();
    bus("*8*1#1#4#21*11##");
    wait_event("doorbell.pressed", 1, NULL, 0);
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{}", data, sizeof(data)) == 409);
    assert(strstr(data, "\"error\":\"call_unit_pending\"") && strstr(data, "\"retry_after_ms\":1000}"));
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{\"unit\":\"current\"}", data,
                     sizeof(data)) == 409);
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{\"unit\":\"20\"}", data,
                     sizeof(data)) == 409);
    bus("*8*9#1#4*21##");
    wait_event("call.caller_identified", 1, NULL, 0);
    atomic_fetch_add(&clock_offset, 4000);
    bus("*8*1#1#4#21*11##");
    wait_event("doorbell.pressed", 2, NULL, 0);
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{\"unit\":\"21\"}", data,
                     sizeof(data)) == 409);
    clock_runs();
    bus("*8*9#1#4*21##");
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{\"unit\":\"21\"}", data,
                     sizeof(data)) == 200);
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{}", data, sizeof(data)) == 200);
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 200);
    wait_invites(1);
    expect_log("I21");
    c300x_video_stop(runtime->video);
    wait_byes(1);
    close(fd);
}

static void pending_unit_repeat_press(void) {
    char data[4096], id[32], repeated[32];
    int retry;
    atomic_store(&station_busy, 0);
    /* The agent's clock stands and the case steps it: the repeated press is
     * at one instant, the questions are at chosen ones after it. */
    clock_stands();
    bus("*8*1#1#4#20*11##");
    bus("*8*9#1#4*20##");
    wait_event("call.caller_identified", 1, data, sizeof(data));
    call_id_of(data, id);

    /* The original caller window has expired, but the ring itself is live. */
    atomic_fetch_add(&clock_offset, 4 * C300X_CALLER_WAIT_MS);
    bus("*8*1#1#4#21*11##");
    wait_event("doorbell.pressed", 2, data, sizeof(data));
    call_id_of(data, repeated);
    assert(!strcmp(id, repeated));
    atomic_fetch_add(&clock_offset, C300X_CALLER_WAIT_MS / 2);

    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{}", data, sizeof(data)) == 409);
    assert(strstr(data, "\"error\":\"call_unit_pending\""));
    call_id_of(data, repeated);
    assert(!strcmp(id, repeated));
    const char *body = strstr(data, "\r\n\r\n");
    assert(body != NULL && c300x_json_int_field_checked(body + 4, "retry_after_ms", &retry) == 1);
    assert(retry == C300X_CALLER_WAIT_MS / 2);
    /* The last millisecond of the wait, then its end: the default unit
     * stands in for the caller frame that did not come. */
    atomic_fetch_add(&clock_offset, retry - 1);
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{}", data, sizeof(data)) == 409);
    assert(strstr(data, "\"error\":\"call_unit_pending\"") && strstr(data, "\"retry_after_ms\":1}"));
    assert(count_events("call.caller_identified") == 1);
    atomic_fetch_add(&clock_offset, 1);
    wait_event("call.caller_identified", 2, data, sizeof(data));
    assert(strstr(data, id) && strstr(data, "\"attribution\":\"default_fallback\""));
    clock_runs();
    assert(atomic_load(&ondemand_invites) == 0);
}

/* Call ids up to 32 characters are well formed: an unknown one is not
 * current (409); only an empty or longer one is a bad request (400). */
static void call_id_lengths(void) {
    char data[4096], id[40], path[128], body[96];
    for (size_t length = 23; length <= 33; length++) {
        memset(id, 'a', length);
        id[length] = '\0';
        int expected = length <= 32 ? 409 : 400;
        snprintf(path, sizeof(path), "/api/v1/calls/%s/actions/hangup", id);
        assert(calls_api("POST", path, "", data, sizeof(data)) == expected);
        snprintf(path, sizeof(path), "/api/v1/calls/%s/actions/answer", id);
        assert(calls_api("POST", path, "", data, sizeof(data)) == expected);
        snprintf(body, sizeof(body), "{\"call_id\":\"%s\"}", id);
        assert(calls_api("POST", "/api/v1/outdoor-units/20/actions/unlock", body, data, sizeof(data)) == expected);
        assert(strstr(data, expected == 409 ? "call_not_current" : "invalid_call_id"));
    }
}

/* The boot id exists from the start: before the first call a restart of
 * the agent already shows as a new boot id. */
static void boot_id_at_start(void) {
    char data[4096], boot[16] = "", id[32];
    int preview;
    assert(calls_api("GET", "/api/v1/calls", "", data, sizeof(data)) == 200);
    assert(sscanf(strstr(data, "\"boot_id\":\"") + 11, "%15[0-9a-f]", boot) == 1 && strlen(boot) == 8);
    ring_with_caller(id, &preview);
    assert(strncmp(id, boot, 8) == 0 && id[8] == '-');
    close(preview);
}


/* (d) The station answers 486 Busy with no external marker (here: no bus
 * frame announced the call). One INVITE, then no SIP until it is free. */
static void station_busy_case(bool freed_by_bus) {
    struct c300x_video_status current;
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 500);
    close(fd);
    wait_clients(0);
    assert(atomic_load(&ondemand_invites) == 1);
    status(&current);
    assert(strcmp(current.last_error, "ondemand_sip_setup_failed:answer_486") == 0);
    for (int i = 0; i < 5; i++) {
        fd = rtsp_open();
        assert(rtsp_play(fd, "/doorbell") == 503);
        close(fd);
        wait_clients(0);
    }
    assert(!c300x_video_activate(runtime->video, 1, NULL));
    status(&current);
    assert(strcmp(current.last_error, "station_busy") == 0);
    assert(!current.external_media_active && strcmp(current.media_owner, "idle") == 0);
    assert(atomic_load(&ondemand_invites) == 1);
    /* Still inside the longest display call the 486 may stand for. */
    atomic_store(&clock_offset, 45000);
    stream_press_refused("station_busy");
    assert(atomic_load(&ondemand_invites) == 1);

    atomic_store(&station_busy, 0);
    if (freed_by_bus) {
        bus("*8*3#1#4*411##");
    } else {
        atomic_store(&clock_offset, 66000);
    }
    assert(c300x_video_activate(runtime->video, 1, NULL));
    fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 200);
    assert(atomic_load(&ondemand_invites) == 2);
    status(&current);
    assert(strcmp(current.media_owner, "agent") == 0);
    close(fd);
    wait_clients(0);
}

/* (e) The call the station was busy with ends while the failed start still
 * counts as starting: its end frame is filtered as a start transition, yet
 * the station is free, so the next start calls it at once. */
static void station_freed_during_start(bool before_486) {
    struct c300x_video_status current;
    atomic_store(before_486 ? &end_before_486 : &end_after_486, 1);
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 500);
    close(fd);
    wait_clients(0);
    assert(atomic_load(&ondemand_invites) == 1);
    assert(!atomic_load(&end_before_486) && !atomic_load(&end_after_486));
    usleep(100000);
    assert(count_events("doorbell.media.closed") == 0);
    atomic_store(&station_busy, 0);
    assert(c300x_video_activate(runtime->video, 1, NULL));
    fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 200);
    assert(atomic_load(&ondemand_invites) == 2);
    status(&current);
    assert(strcmp(current.media_owner, "agent") == 0);
    close(fd);
    wait_clients(0);
}

static void start_json(char *json, size_t len) { assert(c300x_view_start_json(runtime->config, json, len)); }

/* archive.xml lists only 21, the default entrance is 20 and answers: the
 * station path shows the default unit, as it always did. The archive has
 * the units someone added to the display, not all there are. */
static void station_unit_default_answers(void) {
    char data[4096], json[C300X_VIEW_START_JSON_SIZE];
    struct c300x_video_status current;
    atomic_store(&station_busy, 0);
    assert(c300x_video_activate(runtime->video, 1, NULL));
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 200);
    wait_invites(1);
    expect_log("I20");
    status(&current);
    assert(current.view_running && !strcmp(current.view.dial, "20") && !current.view_fixed);
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{}", data, sizeof(data)) == 200);
    usleep(300000);
    expect_log("I20");
    start_json(json, sizeof(json));
    assert(strstr(json, "\"station_dial\":\"20\",\"station_default\":\"20\",\"station_fallback\":null,") == json);
    c300x_video_stop(runtime->video);
    wait_byes(1);
    close(fd);
    wait_disconnects(1);
}

/* The default entrance 20 does not answer and the station knows 21 (heard:
 * from a ring, not from the archive): the next start shows 21 at once, not
 * after the guard for 20, and later starts stay there. The default unit
 * named explicitly is still dialed itself. */
static void station_fallback(bool heard) {
    char data[4096], json[C300X_VIEW_START_JSON_SIZE];
    struct c300x_video_status current;
    int closed = 0;
    atomic_store(&station_busy, 0);
    atomic_store(&only_unit, 21);
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 500);
    close(fd);
    wait_disconnects(++closed);
    start_json(json, sizeof(json));
    assert(strstr(json, "\"station_dial\":\"21\",\"station_default\":\"20\",\"station_fallback\":\"21\",") == json);
    assert(strstr(json, "\"station\":{\"code\":\"view_unit_no_answer:20\""));
    assert(strstr(json, "\"address\":\"20\"},\"fixed\":null}"));

    assert(c300x_video_activate(runtime->video, 1, NULL));
    fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 200);
    assert(atomic_load(&ondemand_invites) == 2);
    status(&current);
    assert(current.view_running && !strcmp(current.view.dial, "21"));
    start_json(json, sizeof(json));
    assert(strstr(json, "\"station_fallback\":\"21\",\"last_start_failure\":{\"station\":null,"));
    c300x_video_stop(runtime->video);
    wait_byes(1);
    close(fd);
    wait_disconnects(++closed);
    if (heard) {
        FILE *file = fopen("station-view-fallback", "r");
        assert(file && fgets(data, sizeof(data), file) && !strcmp(data, "20 21\n"));
        fclose(file);
    }

    /* The default unit's own activation: 20, held back while it is silent. */
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{\"unit\":\"20\"}", data, sizeof(data)) == 503);
    assert(strstr(data, "\"last_error\":\"view_unit_retry_wait\""));
    atomic_store(&clock_offset, 66000);
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{\"unit\":\"20\"}", data, sizeof(data)) == 200);
    fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 500);
    close(fd);
    wait_disconnects(++closed);
    assert(atomic_load(&ondemand_invites) == 3);
    /* A start that names no unit: the fallback again. */
    assert(c300x_video_activate(runtime->video, 1, NULL));
    fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 200);
    assert(atomic_load(&ondemand_invites) == 4);
    expect_log("I20 G I21 B G I20 G I21");
    c300x_video_stop(runtime->video);
    close(fd);
    wait_disconnects(++closed);
}

/* Neither the default entrance nor the other unit answers: the second
 * failure ends the fallback, the next start waits, and the record names
 * what was dialed last. */
static void station_unit_fallback_fails(void) {
    char json[C300X_VIEW_START_JSON_SIZE];
    int closed = 0;
    atomic_store(&station_busy, 0);
    atomic_store(&only_unit, 22);
    for (int i = 0; i < 2; i++) {
        int fd = rtsp_open();
        assert(rtsp_play(fd, "/doorbell") == 500);
        close(fd);
        wait_disconnects(++closed);
    }
    expect_log("I20 G I21 G");
    start_json(json, sizeof(json));
    assert(strstr(json, "\"station_dial\":\"20\",\"station_default\":\"20\",\"station_fallback\":null,") == json);
    assert(strstr(json, "\"station\":{\"code\":\"view_unit_no_answer:21\""));
    assert(strstr(json, "\"address\":\"21\"},\"fixed\":null}"));
    stream_press_refused("view_unit_retry_wait");
    wait_disconnects(++closed);
    assert(atomic_load(&ondemand_invites) == 2);
}

/* A unit is known at the default entrance 20 (rang: only 21 is listed and
 * 20 rang before; else archive.xml lists it) and does not answer: it is
 * busy with another call, not missing. The station path waits and stays
 * there; the other entrance never stands in. */
static void station_default_known(bool rang) {
    char json[C300X_VIEW_START_JSON_SIZE];
    atomic_store(&station_busy, 0);
    atomic_store(&only_unit, 21);
    if (rang) bus("*8*9#1#4*20##");
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 500);
    close(fd);
    wait_disconnects(1);
    start_json(json, sizeof(json));
    assert(strstr(json, "\"station_dial\":\"20\",\"station_default\":\"20\",\"station_fallback\":null,") == json);
    assert(strstr(json, "\"station\":{\"code\":\"view_unit_no_answer:20\""));
    stream_press_refused("view_unit_retry_wait");
    wait_disconnects(2);
    assert(atomic_load(&ondemand_invites) == 1);
    assert(access("station-view-fallback", F_OK) != 0);
}

/* 21 stands in for a default entrance 20 that did not answer. Then 20
 * rings: it is there, the fallback ends and the next start dials 20. */
static void station_unit_ring_ends_fallback(void) {
    char json[C300X_VIEW_START_JSON_SIZE];
    struct c300x_video_status current;
    int closed = 0;
    atomic_store(&station_busy, 0);
    atomic_store(&only_unit, 21);
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 500);
    close(fd);
    wait_disconnects(++closed);
    assert(c300x_video_activate(runtime->video, 1, NULL));
    fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 200);
    status(&current);
    assert(current.view_running && !strcmp(current.view.dial, "21"));
    c300x_video_stop(runtime->video);
    wait_byes(1);
    close(fd);
    wait_disconnects(++closed);
    assert(access("station-view-fallback", F_OK) == 0);

    bus("*8*9#1#4*20##");
    for (int i = 0; i < 100 && access("station-view-fallback", F_OK) == 0; i++) usleep(20000);
    assert(access("station-view-fallback", F_OK) != 0 && access("station-view-default-known", F_OK) == 0);
    start_json(json, sizeof(json));
    assert(strstr(json, "\"station_dial\":\"20\",\"station_default\":\"20\",\"station_fallback\":null,") == json);
    atomic_store(&clock_offset, 66000);
    atomic_store(&only_unit, 20);
    assert(c300x_video_activate(runtime->video, 1, NULL));
    fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 200);
    status(&current);
    assert(current.view_running && !strcmp(current.view.dial, "20"));
    assert(atomic_load(&ondemand_invites) == 3);
    c300x_video_stop(runtime->video);
    close(fd);
    wait_disconnects(++closed);
}

/* conf.xml names 21 as the default entrance and the archive is empty: the
 * station path dials it, as the default unit's fixed path does. */
static void station_unit_conf_default(void) {
    atomic_store(&station_busy, 0);
    atomic_store(&only_unit, 21);
    assert(c300x_video_activate(runtime->video, 1, NULL));
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 200);
    expect_log("I21");
    c300x_video_stop(runtime->video);
    wait_byes(1);
    close(fd);
    wait_disconnects(1);
}

/* A ring while the station path waits for a unit that did not answer: the
 * ring's preview and Home Assistant's answer are not held back. */
static void view_wait_ring(void) {
    char data[4096];
    struct c300x_video_status current;
    int preview;
    atomic_store(&station_busy, 0);
    atomic_store(&only_unit, 21);
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 500);
    close(fd);
    wait_disconnects(1);
    stream_press_refused("view_unit_retry_wait");
    wait_disconnects(2);
    ring_starts(&preview);
    assert(c300x_video_doorbell_call_answer(runtime->video));
    wait_ring_code(200, 1);
    wait_event("doorbell.view_requested", 1, data, sizeof(data));
    status(&current);
    assert(current.ring_answered && strcmp(current.media_owner, "ring") == 0);
    station_send("BYE", 2, NULL);
    wait_event("doorbell.media.closed", 1, data, sizeof(data));
    close(preview);
    wait_disconnects(3);
    assert(atomic_load(&ondemand_invites) == 1);
}

/* The station path dials an address without an outdoor unit: the station
 * declines with 481, and the code names that and the address. */
static void view_unit_no_answer(void) {
    int closed = 0;
    struct c300x_video_status current;
    atomic_store(&station_busy, 0);
    atomic_store(&only_unit, 21);
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 500);
    close(fd);
    wait_disconnects(++closed);
    expect_log("I20 G");
    status(&current);
    assert(strcmp(current.last_error, "view_unit_no_answer:20") == 0);
    assert(current.last_error_at[0] != '\0');
    /* An address behind an apartment interface, as a unit's id spells it. */
    assert(c300x_video_activate(runtime->video, 1, "22#3"));
    fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 500);
    close(fd);
    wait_disconnects(++closed);
    expect_log("I20 G I22#3 G");
    status(&current);
    assert(strcmp(current.last_error, "view_unit_no_answer:22_3") == 0);
}

/* After a unit did not answer, an open card redials every 2 s: nothing more
 * reaches the station for that target until the window is over. Another
 * unit is not held back. */
static void view_unit_retry_wait(void) {
    int closed = 0;
    struct c300x_video_status current;
    atomic_store(&station_busy, 0);
    atomic_store(&only_unit, 21);
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 500);
    close(fd);
    wait_disconnects(++closed);
    assert(atomic_load(&ondemand_invites) == 1);
    for (int i = 0; i < 5; i++) {
        fd = rtsp_open();
        assert(rtsp_play(fd, "/doorbell") == 503);
        close(fd);
        wait_disconnects(++closed);
    }
    stream_press_refused("view_unit_retry_wait");
    wait_disconnects(++closed);
    status(&current);
    assert(strcmp(current.last_block_reason, "view_unit_retry_wait") == 0);
    assert(!current.external_media_active && strcmp(current.media_owner, "idle") == 0);
    assert(atomic_load(&ondemand_invites) == 1);

    assert(c300x_video_activate(runtime->video, 1, "21"));
    fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 200);
    assert(atomic_load(&ondemand_invites) == 2);
    c300x_video_stop(runtime->video);
    wait_byes(1);
    close(fd);
    wait_disconnects(++closed);

    atomic_store(&clock_offset, 60000);
    assert(!c300x_video_activate(runtime->video, 1, NULL));
    status(&current);
    assert(strcmp(current.last_error, "view_unit_retry_wait") == 0);
    assert(atomic_load(&ondemand_invites) == 2);
    atomic_store(&clock_offset, 66000);
    assert(c300x_video_activate(runtime->video, 1, NULL));
    fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 500);
    close(fd);
    wait_disconnects(++closed);
    assert(atomic_load(&ondemand_invites) == 3);
    expect_log("I20 G I21 B G I20 G");
}

static uint16_t bound_port(int fd) {
    struct sockaddr_in address;
    socklen_t length = sizeof(address);
    assert(getsockname(fd, (struct sockaddr *)&address, &length) == 0);
    return ntohs(address.sin_port);
}

static void wait_invites(int count) {
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    while (atomic_load(&ondemand_invites) < count) {
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(5000);
    }
}

/* Appends one word; a word that does not fit ends the text at the buffer's end. */
static void seen_add(char *seen, size_t size, size_t *used, const char *word) {
    int length = snprintf(seen + *used, size - *used, "%s%s", *used ? " " : "", word);
    assert(length >= 0);
    *used = (size_t)length < size - *used ? *used + (size_t)length : size - 1;
}

/* Between two INVITEs only the count of BYEs and cache drops is compared ("B G"). */
static void expect_log(const char *expected) {
    char seen[sizeof(station_log)], *save = NULL;
    size_t used = 0;
    int byes = 0, drops = 0;
    pthread_mutex_lock(&codes_mutex);
    char copy[sizeof(station_log)];
    snprintf(copy, sizeof(copy), "%s", station_log);
    pthread_mutex_unlock(&codes_mutex);
    seen[0] = '\0';
    for (char *token = strtok_r(copy, " ", &save);; token = strtok_r(NULL, " ", &save)) {
        if (token == NULL || token[0] == 'I') {
            for (; byes > 0; byes--) seen_add(seen, sizeof(seen), &used, "B");
            for (; drops > 0; drops--) seen_add(seen, sizeof(seen), &used, "G");
            if (token == NULL) break;
            seen_add(seen, sizeof(seen), &used, token);
        } else if (token[0] == 'B') {
            byes++;
        } else {
            drops++;
        }
    }
    if (strcmp(seen, expected) != 0) fprintf(stderr, "station saw \"%s\", expected \"%s\"\n", seen, expected);
    assert(strcmp(seen, expected) == 0);
}

/* On-demand views of several units (three-unit installation: 20#2 behind
 * an apartment interface, 21, 22). Each INVITE names its unit in
 * a=DEVADDR, verbatim; a view of another unit ends the running one first
 * (BYE, its cached frames dropped), then the parked client gets the new
 * unit's view. The view frame names the unit of the view call. */
static void camera_archive_reappears(void) {
    char data[4096];
    assert(rename("cameras.xml", "cameras.next") == 0);
    bus("*8*1#5#4#20*11##");
    wait_event("call.view_started", 1, data, sizeof(data));
    assert(strstr(data, "\"unit\":\"20\""));
    bus("*8*1#5#4#26*11##");
    assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
    assert(!strstr(data, "\"id\":\"26\""));
    assert(calls_api("POST", "/api/v1/outdoor-units/current/actions/unlock", "{}", data, sizeof(data)) == 409);
    assert(rename("cameras.next", "cameras.xml") == 0);
    bus("*8*1#5#4#21#2*11##");
    assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
    assert(!strstr(data, "\"id\":\"21_2\""));
    assert(count_events("call.view_started") == 1);
    assert(rename("cameras.xml", "cameras.next") == 0);
    bus("*8*1#1#4#20*11##");
    bus("*8*9#1#4*26##");
    wait_event("call.caller_identified", 1, data, sizeof(data));
    assert(strstr(data, "\"unit\":\"26\"") && strstr(data, "\"attribution\":\"caller_frame\""));
    assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
    assert(strstr(data, "\"id\":\"26\""));
    assert(rename("cameras.next", "cameras.xml") == 0);
}

static void named_camera(void) {
    char data[4096];
    atomic_store(&station_busy, 0);
    assert(calls_api("GET", "/api/v1/cameras", "", data, sizeof(data)) == 200);
    assert(strstr(data, "\"id\":\"tvcc_21_2\"") && strstr(data, "Side & rear") && strstr(data, "vde_camera_24"));
    assert(!strstr(data, "tvcc_23") && !strstr(data, "tvcc_29\""));
    assert(calls_api("POST", "/api/v1/cameras/tvcc_23/actions/activate", "{}", data, sizeof(data)) == 404);
    assert(calls_api("POST", "/api/v1/cameras/tvcc_296/actions/activate", "{}", data, sizeof(data)) == 409);
    assert(calls_api("POST", "/api/v1/cameras/tvcc_21_2/actions/activate", "{}", data, sizeof(data)) == 200);
    assert(strstr(data, "\"source_id\":\"tvcc_21_2\""));
    struct c300x_video_status s;
    status(&s);
    assert(!s.source_id[0]);
    assert(calls_api("POST", "/api/v1/cameras/vde_camera_24/actions/activate", "{}", data, sizeof(data)) == 409);
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{}", data, sizeof(data)) == 200);
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 200);
    wait_invites(1);
    expect_log("I21#2T");
    wait_clients(1);
    status(&s);
    assert(strcmp(s.source_id, "tvcc_21_2") == 0 && strcmp(s.media_owner, "agent") == 0);
    assert(calls_api("POST", "/api/v1/cameras/vde_camera_24/actions/activate", "{}", data, sizeof(data)) == 409);
    bus("*8*1#5#4#21#2*11##");
    assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
    assert(!strstr(data, "\"id\":\"21_2\""));
    assert(calls_api("POST", "/api/v1/outdoor-units/current/actions/unlock", "{}", data, sizeof(data)) == 409);
    c300x_video_stop(runtime->video);
    status(&s);
    assert(!s.source_id[0]);
    wait_byes(1);
    close(fd);
    /* Multicast may trail the SIP teardown, with or without a qualifier. */
    assert(rename("cameras.xml", "cameras.next") == 0);
    assert(calls_api("GET", "/api/v1/cameras", "", data, sizeof(data)) == 200);
    assert(!strstr(data, "tvcc_21_2"));
    assert(calls_api("POST", "/api/v1/cameras/tvcc_21_2/actions/activate", "{}", data, sizeof(data)) == 404);
    bus("*8*1#5#4#21#2*11##");
    bus("*8*1#5#4#21*11##");
    assert(rename("cameras.next", "cameras.xml") == 0);
    assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
    assert(!strstr(data, "\"id\":\"21_2\"") && !strstr(data, "\"id\":\"21\""));
    assert(calls_api("POST", "/api/v1/outdoor-units/current/actions/unlock", "{}", data, sizeof(data)) == 409);
    bus("*8*1#5#4#22*11##");
    wait_event("call.view_started", 1, data, sizeof(data));
    assert(strstr(data, "\"unit\":\"22\""));
    /* A station-side inventory edit need not be followed by an HA list request. */
    assert(rename("cameras.xml", "cameras.next") == 0);
    FILE *edited = fopen("cameras.xml", "w");
    assert(edited);
    fputs("<archive><obj id='10061' cid='10061' dev='2'><ist uii='1' where='5' descr='New'/></obj></archive>", edited);
    assert(fclose(edited) == 0);
    bus("*8*1#5#4#25*11##");
    assert(rename("cameras.next", "cameras.xml") == 0);
    assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
    assert(!strstr(data, "\"id\":\"25\""));
    /* A view frame's event names what the display shows, as the agent
     * resolved the frame: Home Assistant does not resolve it again. */
    int views = count_events("doorbell.view_requested");
    bus("*8*1#5#4#21#2*11##");
    wait_event("doorbell.view_requested", views + 1, data, sizeof(data));
    assert(strstr(data, "\"shows\":\"camera\"") && !strstr(data, "shows_unit"));
    bus("*8*1#5#4#22*11##");
    wait_event("doorbell.view_requested", views + 2, data, sizeof(data));
    assert(strstr(data, "\"shows\":\"unit\",\"shows_unit\":\"22\""));
    assert(strstr(data, "\"unit\":\"22\""));
}

static void ondemand_units(void) {
    char data[4096];
    atomic_store(&station_busy, 0);
    assert(c300x_media_devaddr_valid("21") && c300x_media_devaddr_valid("20#2") && c300x_media_devaddr_valid("29#15"));
    assert(!c300x_media_devaddr_valid("11") && !c300x_media_devaddr_valid("31#2"));
    assert(!c300x_media_devaddr_valid("") && !c300x_media_devaddr_valid(NULL) && !c300x_media_devaddr_valid("2a"));
    /* The station's rule: the unit's address after the leading 2 is below
     * 96 (210: unit 10, 295: unit 95); a 2 alone names no unit. */
    assert(c300x_media_devaddr_valid("210") && c300x_media_devaddr_valid("295") && c300x_media_devaddr_valid("295#1"));
    assert(!c300x_media_devaddr_valid("296") && !c300x_media_devaddr_valid("2") && !c300x_media_devaddr_valid("2#1"));

    /* The default unit, as before: the configured DEVADDR. */
    assert(c300x_video_activate(runtime->video, 1, NULL));
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 200);
    wait_invites(1);
    expect_log("I20");

    /* Another unit: the running view ends before its INVITE. */
    bus("*8*66*21##");
    wait_event("door.opened", 1, NULL, 0);
    assert(c300x_video_activate(runtime->video, 1, "21"));
    wait_invites(2);
    expect_log("I20 B G I21");
    bus("*8*1#5#4#21*11##");
    wait_event("call.view_started", 1, data, sizeof(data));
    assert(strstr(data, "\"unit\":\"21\""));

    /* The same unit again, through the route: the view goes on. */
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{\"unit\":\"21\"}", data, sizeof(data)) == 200);
    usleep(300000);
    expect_log("I20 B G I21");

    /* A unit behind an apartment interface: its full address. */
    assert(c300x_video_activate(runtime->video, 1, "20#2"));
    wait_invites(3);
    expect_log("I20 B G I21 B G I20#2");
    wait_event("call.ended", 1, data, sizeof(data));
    assert(strstr(data, "\"kind\":\"view\",\"reason\":\"media_closed\""));

    /* Unqualified warmup keeps the selected address even before the bus
     * identifies the view. Only an explicit selection changes the source. */
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{}", data, sizeof(data)) == 200);
    usleep(300000);
    expect_log("I20 B G I21 B G I20#2");
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{\"unit\":\"20\"}", data, sizeof(data)) == 200);
    wait_invites(4);
    expect_log("I20 B G I21 B G I20#2 B G I20");
    c300x_video_stop(runtime->video);
    wait_byes(4);
    close(fd);
}

/* During a view of 21 a unit the station cannot view (31) is refused, as
 * without a view: the view of 21 goes on, no view of the default unit. */
static void unviewable_unit_during_view(void) {
    char data[4096];
    atomic_store(&station_busy, 0);
    bus("*8*66*21##");
    bus("*8*66*31##");
    wait_event("door.opened", 2, NULL, 0);
    assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
    char *valid = strstr(data, "\"id\":\"21\""), *unsupported = strstr(data, "\"id\":\"31\"");
    assert(valid && unsupported && valid < unsupported);
    assert(strstr(unsupported, "\"on_demand_supported\":false"));
    *unsupported = 0;
    assert(strstr(valid, "\"on_demand_supported\":true"));
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{\"unit\":\"31\"}", data,
                     sizeof(data)) == 409);
    assert(strstr(data, "\"error\":\"unit_video_unsupported\""));
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{\"unit\":\"21\"}", data,
                     sizeof(data)) == 200);
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{}", data, sizeof(data)) == 200);
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 200);
    wait_invites(1);
    bus("*8*1#5#4#21*11##");
    wait_event("call.view_started", 1, data, sizeof(data));
    assert(strstr(data, "\"unit\":\"21\""));
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{\"unit\":\"31\"}", data,
                     sizeof(data)) == 409);
    assert(strstr(data, "\"error\":\"unit_video_unsupported\""));
    usleep(300000);
    expect_log("I21");
    assert(count_events("call.ended") == 0);
    c300x_video_stop(runtime->video);
    wait_byes(1);
    close(fd);
}

/* HA switches the unit while the agent still answers the view's PLAY: the
 * switch parks the client before it counts as played. It gets the new
 * unit's view instead of a view that never starts. */
static void unit_switch_during_play(void) {
    struct c300x_video_status current;
    atomic_store(&station_busy, 0);
    assert(c300x_video_activate(runtime->video, 1, NULL));
    atomic_store(&hold_play, 1);
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 200);
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    while (atomic_load(&hold_play) != 2) {
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(5000);
    }
    assert(c300x_video_activate(runtime->video, 1, "21"));
    atomic_store(&hold_play, 0);
    wait_invites(2);
    expect_log("I20 B G I21");
    deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    for (status(&current); current.clients != 1 || !current.call_active; status(&current)) {
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(5000);
    }
    c300x_video_stop(runtime->video);
    wait_byes(2);
    close(fd);
}

/* The station's frames of a view of an outdoor unit without a camera carry
 * mode 2 where a unit with one has 4 (C300X 1.7.x, unit "Scala A" at 23):
 * they are the view's start and end like those. Mode 2 of the display's own
 * channel (kind 6) stays no view. */
static void audio_unit_frames(void) {
    bus("*8*3#6#2*411##");
    bus("*8*1#5#2#23*112##");
    wait_event("doorbell.view_requested", 1, NULL, 0);
    bus("*8*3#5#2*4112##");
    wait_event("doorbell.media.closed", 1, NULL, 0);
    bus("*8*2#1#2*11##");
    wait_event("doorbell.view_requested", 2, NULL, 0);
    bus("*8*3#1#2*11##");
    wait_event("doorbell.media.closed", 2, NULL, 0);
    bus("*8*80#6#2*11##");
    bus("*8*1#15#2*11##");
    bus("*8*1#5#3#23*112##");
    bus("*8*1#5#4#20*112##");
    wait_event("doorbell.view_requested", 3, NULL, 0);
    assert(count_events("doorbell.view_requested") == 3 && count_events("doorbell.media.closed") == 2);
}

static void ignored_caller_units(void) {
    char data[4096];
    bus("*8*9#1#2*25##");
    bus("*8*9#1#4*26#2##");
    bus("*8*9#1#4*20##"); /* Even the known default gets no capability from an ignored caller. */
    bus("*#8**35*1*0*0##");
    wait_event("station.call_state", 1, NULL, 0);
    assert(calls_api("GET", "/api/v1/calls", "", data, sizeof(data)) == 200);
    assert(strstr(data, "\"caller_frames_ignored\":3") && strstr(data, "\"current_call_id\":null"));
    assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
    assert(!strstr(data, "\"id\":\"25\"") && !strstr(data, "\"id\":\"26_2\""));
    assert(strstr(data, "\"default\":true,\"video\":null"));
    assert(count_events("outdoor_units.changed") == 0 && count_events("call.caller_identified") == 0);
    assert(access("outdoor-units-seen", F_OK) != 0 && access("outdoor-units-media", F_OK) != 0);
    assert(calls_api("POST", "/api/v1/outdoor-units/26_2/actions/unlock", "{}", data, sizeof(data)) == 404);
    assert(strstr(data, "\"error\":\"unknown_unit\""));

    bus("*8*1#1#2#21*11##");
    wait_event("doorbell.pressed", 1, NULL, 0);
    bus("*8*9#1#2*26#2##");
    wait_event("call.caller_identified", 1, data, sizeof(data));
    assert(strstr(data, "\"unit\":\"26_2\",\"where\":\"26#2\""));
    wait_event("outdoor_units.changed", 2, NULL, 0);
    assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
    const char *unit = strstr(data, "\"id\":\"26_2\"");
    assert(unit && strstr(unit, "\"source\":\"seen\"") && strstr(unit, "\"video\":false"));
    assert(access("outdoor-units-seen", F_OK) == 0 && access("outdoor-units-media", F_OK) == 0);
}

/* Door contact frames of bt_vct (*8*66 opened, *8*65 closed) on the
 * multicast: per unit, repeats change nothing; the first frame of a unit
 * gives it a contact (outdoor_units.changed). A frame with the qualified
 * address of the default unit is that unit. */
static void door_contacts(void) {
    char data[4096];

    assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
    assert(strstr(data, "\"id\":\"20\"") && strstr(data, "\"door\":null"));
    bus("*8*66*20##");
    wait_event("door.opened", 1, data, sizeof(data));
    assert(strcmp(data, "{\"unit\":\"20\",\"where\":\"20\",\"raw\":\"*8*66*20##\"}") == 0);
    assert(count_events("outdoor_units.changed") == 1);
    bus("*8*66*20##");
    bus("*8*65*20#2##");
    wait_event("door.closed", 1, data, sizeof(data));
    assert(strstr(data, "\"unit\":\"20\",\"where\":\"20#2\""));
    assert(count_events("door.opened") == 1);
    bus("*8*66*21##");
    wait_event("door.opened", 2, data, sizeof(data));
    assert(strstr(data, "\"unit\":\"21\",\"where\":\"21\""));
    assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
    assert(strstr(data, "\"id\":\"20\",\"where\":\"20#2\""));
    assert(strstr(data, "\"default\":true,\"video\":null,\"door\":{\"state\":\"closed\",\"age_ms\":"));
    const char *side = strstr(data, "\"id\":\"21\",\"where\":\"21\"");
    assert(side != NULL && strstr(side, "\"source\":\"seen\",\"unit_stream_supported\":true,\"on_demand_supported\":true,\"default\":false,\"video\":null,\"door\":{\"state\":\"open\""));
    assert(count_events("door.closed") == 1 && count_events("call.caller_identified") == 0);
}

/* Intercom calls of a station at where 11: an incoming call of unit 12 and
 * an outgoing one the display starts (its frame on the aswm channel). They
 * are reported as intercom.call and are no door call: no ring, no call in
 * the table, no media. The frames that go with every app call, the home
 * call and every other aswm frame start nothing. */
static void intercom_calls(void) {
    char data[4096], boot[16] = "", expected[256];
    struct c300x_video_status video;

    assert(calls_api("GET", "/api/v1/calls", "", data, sizeof(data)) == 200);
    assert(strstr(data, "\"calls\":[],\"intercom\":null}"));
    const char *at = strstr(data, "\"boot_id\":\"");
    assert(at && sscanf(at + strlen("\"boot_id\":\""), "%15[0-9a-f]", boot) == 1 && strlen(boot) == 8);
    bus("*8*80#6#2*11##");
    bus("*8*3#6#2*411##");
    bus("*8*1#15#2*11##");
    bus("*8*2#15#2*11##");
    bus("*8*3#15#2*411##");
    bus_on("aswm", "*8*1#1#4#21*11##");
    bus_on("aswm", "*8*9#1#4*20##");
    bus_on("aswm", "*8*19*20##");
    bus_on("aswm", "*8*66*20##");
    bus_on("aswm", "*#8**35*2*0*0##");
    bus_on("aswm", "*8*1#6#2#125*11##");
    bus("*8*1#6#2#125*12##"); /* same bus, other station */
    bus("*8*1#7#2#13*11##");  /* not the incoming placeholder */
    assert(count_events("intercom.call") == 0 && count_events("station.call_state") == 0);

    bus("*8*1#6#2#125*11##");
    wait_event("intercom.call", 1, data, sizeof(data));
    assert(strstr(data, "\"phase\":\"ringing\",\"direction\":\"incoming\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":null,\"call_seq\":1"));
    bus("*#8**35*1*0*0##");
    bus("*#8**35*2*0*0##");
    bus("*8*9#6#2*12##");
    wait_event("intercom.call", 2, data, sizeof(data));
    snprintf(expected, sizeof(expected), "\"phase\":\"ringing\",\"direction\":\"incoming\",\"kind\":\"internal\","
             "\"requested_kind\":null,\"peer\":\"12\",\"call_seq\":1,\"intercom_call_id\":\"%s-1\",\"answered\":false,\"update\":true", boot);
    assert(strstr(data, expected));
    /* No call from Home Assistant while one rings, before any bus command. */
    assert(calls_api("POST", "/api/v1/intercom/actions/call", "{\"peer\":\"12\"}", data, sizeof(data)) == 409);
    assert(strstr(data, "{\"ok\":false,\"error\":\"station_busy\"}"));
    bus("*#8**35*6*0*0##");
    bus("*8*2#6#2*11##");
    wait_event("intercom.call", 3, data, sizeof(data));
    assert(strstr(data, "\"phase\":\"answered\",\"direction\":\"incoming\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"12\""));
    assert(calls_api("GET", "/api/v1/calls", "", data, sizeof(data)) == 200);
    assert(strstr(data, "\"current_call_id\":null") && strstr(data, "\"state\":\"conversation\""));
    snprintf(expected, sizeof(expected), "\"calls\":[],\"intercom\":{\"phase\":\"answered\",\"direction\":\"incoming\","
             "\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"12\",\"call_seq\":1,\"intercom_call_id\":\"%s-1\","
             "\"answered\":true,\"reason\":null,\"age_ms\":", boot);
    assert(strstr(data, expected));
    bus("*8*3#6#2*411##");
    bus("*#8**35*0*0*0##");
    wait_event("intercom.call", 4, data, sizeof(data));
    assert(strstr(data, "\"phase\":\"ended\",\"direction\":\"incoming\"") && strstr(data, "\"reason\":\"end_frame\""));

    bus_on("aswm", "*8*1#6#2#11*12##");
    wait_event("intercom.call", 5, data, sizeof(data));
    assert(strstr(data, "\"phase\":\"ringing\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"12\",\"call_seq\":2"));
    bus("*#8**35*5*0*0##");
    wait_event("station.call_state", 5, data, sizeof(data));
    assert(strstr(data, "\"code\":5,\"state\":\"calling\""));
    bus("*#8**35*0*0*0##");
    wait_event("intercom.call", 6, data, sizeof(data));
    assert(strstr(data, "\"phase\":\"ended\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"12\",\"call_seq\":2")
           && strstr(data, "\"reason\":\"station_idle\""));
    bus("*8*3#6#2*411##");
    /* The display's frame was not seen: the call state alone. */
    bus("*#8**35*5*0*0##");
    wait_event("intercom.call", 7, data, sizeof(data));
    assert(strstr(data, "\"phase\":\"ringing\",\"direction\":\"outgoing\",\"kind\":null,\"requested_kind\":null,\"peer\":null,\"call_seq\":3"));
    bus("*#8**35*0*0*0##");
    wait_event("intercom.call", 8, NULL, 0);

    assert(count_events("intercom.call") == 8);
    assert(count_events("doorbell.pressed") == 0 && count_events("doorbell.view_requested") == 0
           && count_events("doorbell.media.closed") == 0 && count_events("video.view_changed") == 0);
    assert(count_events("call.caller_identified") == 0 && count_events("call.answered") == 0
           && count_events("call.view_started") == 0 && count_events("call.ended") == 0);
    assert(count_events("door_unlock.started") == 0 && count_events("door.opened") == 0
           && count_events("outdoor_units.changed") == 0);
    status(&video);
    assert(!video.ring_call_active && !video.call_active && !video.bridge_media_active && !video.media_starting);
    assert(calls_api("GET", "/api/v1/calls", "", data, sizeof(data)) == 200);
    assert(strstr(data, "\"current_call_id\":null") && strstr(data, "\"calls\":[],\"intercom\":{\"phase\":\"ended\""));
}

/* The station never answers the first ring REGISTER, as on a loaded host
 * where the 200 comes too late: the agent registers on its retry and the
 * ring leg works. */
static void lost_first_register(void) {
    assert(atomic_load(&ring_registers) == 2);
    unanswered();
}

/* The idle ring leg sleeps until its next keepalive or REGISTER is due, not
 * second by second: over 250 idle seconds it wakes once per keepalive, keeps
 * both intervals, takes a ring in the middle of a long wait at once and
 * stops at once. */
#define IDLE_SECONDS 250
static void ring_leg_idle(void) {
    /* A renewal whose answer comes too late on a loaded host costs the leg
     * its reply wait and its retry pause, as a first REGISTER does. */
    long long deadline = __real_c300x_monotonic_ms() + RING_REGISTERED_WAIT_MS;
    while (atomic_load(&idle_budget_ms) > 0) {
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(2000);
    }
    int wakeups = atomic_load(&idle_wakeups), keepalives = atomic_load(&idle_keepalives);
    /* The clock stood still but for the leg's own waits, so every instant is
     * exact. A loaded host may have needed more than one attempt to register
     * or to renew: each attempt is at the start or at the renewal. */
    int registers = atomic_load(&idle_registers);
    assert(registers >= 2 && registers <= 8 && registers == atomic_load(&ring_registers));
    long long started = idle_register_at[0];
    long long registered = idle_register_at[registers - 1] - started;
    printf("idle_seconds=%d wakeups=%d keepalives=%d longest_wait_ms=%d register_after_ms=%lld\n", IDLE_SECONDS, wakeups,
           keepalives, atomic_load(&idle_longest_wait_ms), registered);
    fflush(stdout);
    assert(registered == 240000);
    for (int index = 1; index < registers; index++) {
        assert(idle_register_at[index] == started || idle_register_at[index] == started + 240000);
    }
    /* One keepalive every 10 s from the REGISTER's answer; the 25th is due
     * when the budget ends and is not counted. */
    assert(keepalives == IDLE_SECONDS / 10 - 1 && keepalives <= IDLE_KEEPALIVES);
    for (int index = 0; index < keepalives; index++) {
        assert(idle_keepalive_at[index] == started + 10000LL * (index + 1));
    }
    /* One wake-up per keepalive; the REGISTER shares the 24th. */
    assert(wakeups == IDLE_SECONDS / 10);
    assert(atomic_load(&idle_longest_wait_ms) == 10000);

    /* Real time from here: the leg is in a wait of several seconds. */
    deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    while (!atomic_load(&long_wait_active)) {
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(2000);
    }
    unanswered();
    /* The ring came out of a wait of several seconds, which a message ends
     * as it arrives: how long the 183 took after that measures the host. */
    printf("ring_progress_ms=%lld ring_wait_ms=%d\n", ring_progress_ms, atomic_load(&invite_wait_ms));
    fflush(stdout);
    assert(atomic_load(&invite_wait_ms) > 1000);

    deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    while (!atomic_load(&long_wait_active)) {
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(2000);
    }
    long long stop = __real_c300x_monotonic_ms();
    c300x_video_set_ring_receiver_enabled(runtime->video, 0);
    long long stop_ms = __real_c300x_monotonic_ms() - stop;
    struct c300x_video_status stopped;
    status(&stopped);
    printf("stop_ms=%lld stop_wait_result=%d\n", stop_ms, atomic_load(&long_wait_result));
    fflush(stdout);
    /* The stop ended the leg's wait (its socket was shut down), the wait's
     * timer did not. The one bound on real time that stays: the station does
     * not answer the leg's last REGISTER, so a stop that waited for that
     * answer takes the whole reply wait. */
    assert(!stopped.ring_registered && atomic_load(&long_wait_result) < 0);
    assert(stop_ms < AGENT_RING_REPLY_SECONDS * 1000);
}

static void wait_receiver(int enabled) {
    long long due = __real_c300x_monotonic_ms() + WAIT_MS;
    struct c300x_video_status s;
    do {
        status(&s);
        if (s.ring_registered == enabled && s.ring_receiver_running == enabled
            && (atomic_load(&ring_fd) >= 0) == enabled) return;
        usleep(1000);
    } while (__real_c300x_monotonic_ms() < due);
    assert(!"ring receiver did not follow forwarding policy");
}

static void smartphone_ring_route(void) {
    bus("*#8**37*0##"); /* Stock Smartphone alone. */
    wait_receiver(0);
    atomic_store(&route_opt_in, true);
    atomic_fetch_add(&route_revision, 1);
    wait_receiver(1); /* Provisioning changed without another mode frame. */
    unsigned reads = atomic_load(&route_reads), ticks = atomic_load(&route_ticks);
    bus("*#8**37*0##");
    long long due = __real_c300x_monotonic_ms() + WAIT_MS;
    while (atomic_load(&route_ticks) < ticks + 4) {
        assert(__real_c300x_monotonic_ms() < due);
        usleep(1000);
    }
    assert(atomic_load(&route_reads) == reads && reads >= 2);

    station_send("INVITE", 1, station_sdp);
    wait_ring_code(183, 1);
    int stale = dup(atomic_load(&ring_fd));
    assert(stale >= 0);
    int removes = atomic_load(&ring_unregisters), registers = atomic_load(&ring_registers);
    atomic_store(&route_opt_in, false);
    atomic_fetch_add(&route_revision, 1);
    wait_receiver(0);
    assert(atomic_load(&ring_unregisters) == removes + 1);
    /* A registrar which retained the static recipient can still try its old flow. */
    (void)station_send_to(stale, "INVITE", 1, station_sdp);
    close(stale);
    bus("*8*1#1#4#20*11##");
    wait_event("doorbell.pressed", 1, NULL, 0);
    wait_receiver(0);
    struct c300x_video_status stopped;
    status(&stopped);
    assert(!stopped.ring_call_active && !stopped.ring_media_active);
    assert(ring_code_seen(183) == 1 && atomic_load(&ring_registers) == registers);

    bus("*#8**37*1##"); /* Dedicated HA mode needs no external opt-in. */
    wait_receiver(1);
    atomic_store(&route_opt_in, true);
    bus("*#8**37*2##");
    wait_receiver(0);
    bus("*#8**37*3##");
    wait_receiver(0);
    bus("*#8**37*0##");
    wait_receiver(1);
}

static void scoped_unknown(void) {
    const char *paths[] = {"/outdoor-units/299/video", "/outdoor-units/21/video?audio=1",
                           "/cameras/tvcc_299/video", "/cameras/tvcc_21/video"};
    for (unsigned i = 0; i < sizeof(paths)/sizeof(*paths); ++i) {
        int fd = rtsp_open();
        assert(rtsp_request(fd, "DESCRIBE", paths[i], "") == 404);
        close(fd);
        wait_clients(0); /* Test resolution, not concurrent scoped admission. */
    }
}

static void scoped_auth(void) {
    const char *path = "/outdoor-units/20/video";
    const char *auth = "Authorization: Basic dXNlcjpwYXNz\r\n";
    int fd = rtsp_open();
    assert(rtsp_request(fd, "DESCRIBE", path, "") == 401);
    assert(rtsp_request(fd, "DESCRIBE", path, auth) == 200);
    assert(rtsp_request(fd, "PLAY", path, "") == 401);
    struct c300x_video_status s;
    status(&s);
    assert(!s.rtsp_play_requests && !s.rtsp_play_failures);
    int second = rtsp_open();
    assert(rtsp_request(second, "PLAY", path, auth) == 453);
    close(second);
    status(&s);
    assert(s.rtsp_play_requests == 1 && s.rtsp_play_failures == 1 && !strcmp(s.last_rtsp_reject_reason, "scoped_busy"));
    assert(rtsp_request(fd, "PLAY", "/doorbell-video", auth) == 404);
    close(fd);
    wait_clients(0);
    fd = rtsp_open();
    assert(rtsp_request(fd, "DESCRIBE", "/doorbell-video", auth) == 200);
    assert(rtsp_request(fd, "PLAY", path, auth) == 404);
    status(&s);
    assert(s.rtsp_play_requests == 3 && s.rtsp_play_failures == 3 && !strcmp(s.last_rtsp_reject_reason, "scoped_invalid_play"));
    close(fd);
}

static int scoped_open(const char *path) {
    int fd = rtsp_open();
    int code = rtsp_request(fd, "DESCRIBE", path, "");
    if (code != 200) fprintf(stderr, "DESCRIBE %s: %d\n", path, code);
    assert(code == 200);
    char track[128];
    snprintf(track, sizeof(track), "%s/streamid=1", path);
    assert(rtsp_request(fd, "SETUP", track, "Transport: RTP/AVP/TCP;unicast;interleaved=4-5\r\n") == 200);
    return fd;
}

static void expect_play_failure(const char *reason) {
    struct c300x_video_status s;
    status(&s);
    assert(s.rtsp_play_requests == 1 && s.rtsp_play_failures == 1);
    assert(!strcmp(s.last_rtsp_reject_reason, reason));
}

/* A ring at 20 nobody answers; HomeKit's
 * ffmpeg opens the ring preview, DESCRIBE and SETUP, and leaves before PLAY;
 * the station cancels. 4 s later and from then on every view of 20 got PLAY
 * 503 scoped_busy while the status showed everything idle. The ring's
 * talkback proxy outlived the ring: only a station path stop ended it. */
static void scoped_after_ring(bool ring_preview) {
    char data[4096], id[32], path[96], track[120];
    const char *front = "/outdoor-units/20/video";
    atomic_store(&station_busy, 0);
    bus("*8*1#1#4#20*11##");
    station_send("INVITE", 1, station_sdp);
    wait_ring_code(183, 1);
    bus("*8*9#1#4*20##");
    wait_event("call.caller_identified", 1, data, sizeof(data));
    call_id_of(data, id);
    if (ring_preview) {
        snprintf(path, sizeof(path), "/ring-preview/%s/20", id);
        snprintf(track, sizeof(track), "%s/streamid=1", path);
        int preview = rtsp_open();
        assert(rtsp_request(preview, "DESCRIBE", path, "") == 200);
        assert(rtsp_request(preview, "SETUP", track, "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n") == 200);
        close(preview);
        wait_clients(0);
    }
    bus("*8*3#1#4*411##");
    station_send("CANCEL", 1, NULL);
    wait_ring_code(200, 1);
    wait_event("call.ended", 1, data, sizeof(data));
    assert(strstr(data, "\"reason\":\"media_closed\""));
    usleep(300000);
    struct c300x_video_status s;
    status(&s);
    assert(!s.ring_call_active && !s.bridge_media_active && !s.bridge_stop_in_progress && s.clients == 0);
    assert(strcmp(s.media_owner, "idle") == 0);
    if (s.talkback_running) fprintf(stderr, "talkback proxy still running after the ring\n");
    int fd = scoped_open(front);
    int code = rtsp_request(fd, "PLAY", front, "");
    status(&s);
    if (code != 200) fprintf(stderr, "PLAY %s: %d %s\n", front, code, s.last_rtsp_reject_reason);
    assert(code == 200);
    assert(rtsp_request(fd, "GET_PARAMETER", front, "") == 200);
    close(fd);
    wait_byes(1);
}

static void ring_foreign_end(void) {
    char id[32];
    ring_without_preview(id, 1);
    int fd = atomic_load(&ring_fd);
    assert(station_send_id(fd, "CANCEL", 1, NULL, "ring-call-10") > 0);
    station_send("OPTIONS", 3, NULL);
    wait_ring_code(200, 1);
    assert(c300x_video_doorbell_call_answer(runtime->video));
    wait_ring_code(200, 2);
    assert(station_send_id(fd, "BYE", 2, NULL, "Ring-call-1") > 0);
    station_send("BYE", 2, NULL);
    wait_ring_code(200, 3);
    wait_event("doorbell.media.closed", 1, NULL, 0);
}

/* A call with the home starts the same talkback proxy at the station's
 * answer. Ended by the station's hang-up or by Home Assistant, the proxy
 * outlived it too, and every view of 20 got PLAY 503 scoped_busy. */
static void scoped_after_home_call(bool station_hangs_up) {
    struct c300x_video_status s;
    const char *front = "/outdoor-units/20/video";
    struct sockaddr_in local = {.sin_family = AF_INET, .sin_addr.s_addr = htonl(INADDR_LOOPBACK)};
    int audio = socket(AF_INET, SOCK_DGRAM, 0);
    assert(audio >= 0 && __real_bind(audio, (struct sockaddr *)&local, sizeof(local)) == 0);
    atomic_store(&station_busy, 0);
    atomic_store(&station_audio_port, bound_port(audio));
    assert(c300x_video_home_call_start(runtime->video, 0));
    wait_event("home_call.answered", 1, NULL, 0);
    /* The event leaves before the call thread has started the proxy. */
    for (long long limit = __real_c300x_monotonic_ms() + WAIT_MS;;) {
        status(&s);
        if (s.home_call_answered && s.talkback_running) break;
        assert(__real_c300x_monotonic_ms() < limit);
        usleep(10000);
    }
    if (station_hangs_up) {
        assert(station_send_to(atomic_load(&scoped_sip_fd), "BYE", 2, NULL) > 0);
        assert(c300x_media_sip_send_all(atomic_load(&scoped_sip_fd), scoped_peer_bye, strlen(scoped_peer_bye)) > 0);
        long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
        while (!atomic_load(&scoped_bye_ack)) {
            assert(__real_c300x_monotonic_ms() < deadline);
            usleep(1000);
        }
    } else {
        c300x_video_home_call_stop(runtime->video);
        wait_byes(1);
    }
    wait_event("home_call.ended", 1, NULL, 0);
    atomic_store(&station_audio_port, 0);
    close(audio);
    status(&s);
    assert(!s.home_call_running && !s.home_call_active && !s.bridge_media_active && !s.bridge_stop_in_progress);
    assert(s.clients == 0 && strcmp(s.media_owner, "idle") == 0);
    bool leftover = s.talkback_running;
    if (leftover) fprintf(stderr, "talkback proxy still running after the call with the home\n");
    int fd = scoped_open(front);
    int code = rtsp_request(fd, "PLAY", front, "");
    status(&s);
    if (code != 200) fprintf(stderr, "PLAY %s: %d %s\n", front, code, s.last_rtsp_reject_reason);
    assert(code == 200 && !leftover);
    assert(rtsp_request(fd, "GET_PARAMETER", front, "") == 200);
    close(fd);
    wait_byes(station_hangs_up ? 1 : 2);
}

static void scoped_disappears(void) {
    const char *path = "/cameras/tvcc_21_2/video";
    int fd = scoped_open(path);
    assert(unlink("cameras.xml") == 0);
    assert(rtsp_request(fd, "PLAY", path, "") == 404);
    close(fd);
    wait_clients(0);
    expect_play_failure("scoped_source_unavailable");
    fd = rtsp_open();
    assert(rtsp_request(fd, "DESCRIBE", path, "") == 404);
    close(fd);
}

static void scoped_reject_answer(int kind) {
    atomic_store(&bad_answer, kind);
    atomic_store(&station_busy, 0);
    const char *path = "/outdoor-units/20/video";
    int fd = scoped_open(path);
    assert(rtsp_request(fd, "PLAY", path, "") == 503);
    close(fd);
    wait_clients(0);
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    while (!atomic_load(&bad_dialog_closed)) {
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(5000);
    }
    expect_play_failure("scoped_sdp_unusable");
}

/* The station path's view gets an answer it cannot use: the agent still
 * acknowledges that dialog and ends it, as the unit path does. */
static void generic_unusable_answer(void) {
    atomic_store(&station_busy, 0);
    atomic_store(&bad_answer, GENERIC_NO_VIDEO);
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 500);
    close(fd);
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    while (!atomic_load(&bad_dialog_closed)) {
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(5000);
    }
}

static void home_no_audio_key(void) {
    struct c300x_video_status s;
    atomic_store(&station_busy, 0);
    atomic_store(&station_audio_port, 7078);
    atomic_store(&bad_answer, HOME_NO_AUDIO_KEY);
    assert(c300x_video_home_call_start(runtime->video, 0));
    wait_event("home_call.ended", 1, NULL, 0);
    assert(!count_events("home_call.answered"));
    status(&s);
    assert(!strcmp(s.last_error, "home_call_answer_srtp_failed"));
    assert(!s.home_call_active && !s.home_call_running && !s.talkback_running);
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    while (!atomic_load(&bad_dialog_closed)) {
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(5000);
    }
}

static void expect_video(int fd, unsigned char value) {
    unsigned char frame[18];
    assert(recv(fd, frame, sizeof(frame), MSG_WAITALL) == sizeof(frame));
    assert(frame[0] == '$' && frame[1] == 4 && frame[3] == 14 && frame[5] == (0x80|96) && frame[17] == value);
}

static void wait_high_detach(void) {
    long long end = __real_c300x_monotonic_ms() + WAIT_MS;
    while (!atomic_load(&local_high_detached)) {
        assert(__real_c300x_monotonic_ms() < end);
        usleep(1000);
    }
    assert(atomic_load(&local_high_port) == 0 && atomic_load(&local_high_detached) == 1);
}

static void expect_high_keyframe(int fd) {
    unsigned char frame[29];
    assert(recv(fd, frame, sizeof(frame), MSG_WAITALL) == sizeof(frame));
    assert(frame[0] == '$' && frame[3] == 25 && frame[5] == (0x80|96) && frame[28] == 0xb0);
}

static void join_play(int fd, const char *path, bool joins);

/* Live view on High: an outdoor unit's view adds the station's local High
 * stream when its own dialog's video arrives, holds that Low video and
 * shows High from a keyframe, to its client and to one that joined it. Its
 * still is a High frame; the High client goes with the view. */
static void unit_view_high(void) {
    atomic_store(&station_busy, 0);
    const char *path = "/outdoor-units/20/video";
    const char *snapshot = "/api/v1/outdoor-units/20/video/snapshot";
    char response[4096];
    unsigned char frame[16 + sizeof(red_idr)];
    int fd = scoped_open(path);
    assert(rtsp_request(fd, "PLAY", path, "") == 200);
    assert(rtsp_request(fd, "GET_PARAMETER", path, "") == 200);
    /* The dialog's first frame, sent with its answer, added the High client;
     * the view's client starts with High's cached keyframe. */
    long long end = __real_c300x_monotonic_ms() + WAIT_MS;
    while (!atomic_load(&local_high_port)) {
        assert(__real_c300x_monotonic_ms() < end);
        usleep(1000);
    }
    send_video_payload(atomic_load(&scoped_port), 98, 2, red_idr, sizeof(red_idr), false);
    send_local_high(atomic_load(&local_high_port), false);
    expect_high_keyframe(fd);
    expect_video(fd, 0xa0);
    int joined = rtsp_open();
    join_play(joined, path, true);
    send_local_high_packet(atomic_load(&local_high_port), 3, red_idr, sizeof(red_idr));
    int clients[] = {fd, joined};
    for (int i = 0; i < 2; ++i) {
        assert(recv(clients[i], frame, sizeof(frame), MSG_WAITALL) == sizeof(frame));
        assert(frame[0] == '$' && frame[1] == 4 && frame[3] == 12 + sizeof(red_idr) && frame[5] == (0x80|96));
    }
    assert(calls_api("GET", snapshot, "", response, sizeof(response)) == 200);
    const char *bytes = strstr(response, "\r\n\r\n");
    FILE *still = fopen("snapshot.h264", "wb");
    assert(bytes && still && fwrite(bytes + 4, 1, 21 + 4 + 19 + 12, still) == 21 + 4 + 19 + 12);
    fclose(still);
    bus("*8*1#5#4#21*11##");
    wait_byes(1);
    char byte;
    assert(recv(fd, &byte, 1, 0) == 0 && recv(joined, &byte, 1, 0) == 0);
    wait_high_detach();
    assert(calls_api("GET", snapshot, "", response, sizeof(response)) == 409);
    close(fd);
    close(joined);
}

/* Live view on Low, Doorbell calls on High: an outdoor unit's view shows its
 * own dialog's Low video and never adds the station's local High stream. */
static void unit_view_low(void) {
    atomic_store(&station_busy, 0);
    const char *path = "/outdoor-units/20/video";
    const char *snapshot = "/api/v1/outdoor-units/20/video/snapshot";
    char response[4096];
    int fd = scoped_open(path);
    assert(rtsp_request(fd, "PLAY", path, "") == 200);
    assert(rtsp_request(fd, "GET_PARAMETER", path, "") == 200);
    send_video_payload(atomic_load(&scoped_port), 98, 2, red_idr, sizeof(red_idr), false);
    usleep(300000);
    assert(atomic_load(&local_high_port) == 0);
    unsigned char frame[16 + sizeof(red_idr)];
    assert(recv(fd, frame, sizeof(frame), MSG_WAITALL) == sizeof(frame));
    assert(frame[0] == '$' && frame[1] == 4);
    assert(calls_api("GET", snapshot, "", response, sizeof(response)) == 200);
    assert(strstr(response, "Content-Type: video/h264\r\n"));
    const char *bytes = strstr(response, "\r\n\r\n");
    FILE *still = fopen("snapshot.h264", "wb");
    assert(bytes && still && fwrite(bytes + 4, 1, 21 + 4 + 19 + 12, still) == 21 + 4 + 19 + 12);
    fclose(still);
    bus("*8*1#5#4#21*11##");
    wait_byes(1);
    char byte;
    assert(recv(fd, &byte, 1, 0) == 0);
    assert(atomic_load(&local_high_port) == 0 && atomic_load(&local_high_detached) == 0);
    assert(calls_api("GET", snapshot, "", response, sizeof(response)) == 409);
    close(fd);
}

static void sip_high_ring(void) {
    const char *route = "/api/v1/video/doorbell/snapshot/high";
    char response[4096];
    assert(calls_api_with_auth("GET", route, "", response, sizeof(response), false) == 401);
    assert(calls_api("GET", route, "", response, sizeof(response)) == 409);
    int fd;
    ring_starts(&fd);
    assert(atomic_load(&local_high_port) == 0);
    /* Doorbell calls switched to Low during the ring: this ring keeps High. */
    __atomic_store_n(&runtime->config->video_av_ring_high_resolution, 0, __ATOMIC_RELAXED);
    int low = atomic_load(&ring_video_port);
    assert(low);
    send_video(low, 98, 0x21);
    expect_high_keyframe(fd);
    send_local_high_packet(atomic_load(&local_high_port), 2, red_idr, sizeof(red_idr));
    unsigned char frame[16 + sizeof(red_idr)];
    assert(recv(fd, frame, sizeof(frame), MSG_WAITALL) == sizeof(frame));
    assert(calls_api("GET", route, "", response, sizeof(response)) == 200);
    assert(strstr(response, "Content-Type: video/h264\r\n"));
    unsigned long generation = 0;
    const char *header = strstr(response, "\r\nX-C300X-Video-Generation: ");
    assert(header && sscanf(header, "\r\nX-C300X-Video-Generation: %lu", &generation) == 1 && generation);
    const char *bytes = strstr(response, "\r\n\r\n");
    assert(bytes && !memcmp(bytes + 4, "\0\0\0\1\x67", 5));
    FILE *still = fopen("snapshot.h264", "wb");
    assert(still && fwrite(bytes + 4, 1, 21 + 4 + 19 + 12, still) == 21 + 4 + 19 + 12);
    fclose(still);
    atomic_fetch_add(&clock_offset, 1500);
    bus("*8*1#1#4#22*11##");
    wait_event("doorbell.pressed", 2, response, sizeof(response));
    assert(strstr(response, "\"press_seq\":2"));
    assert(calls_api("GET", route, "", response, sizeof(response)) == 409);
    assert(strstr(response, "ring_high_snapshot_unattributed"));
    send_local_high_packet(atomic_load(&local_high_port), 3, red_idr, sizeof(red_idr));
    assert(recv(fd, frame, sizeof(frame), MSG_WAITALL) == sizeof(frame));
    assert(calls_api("GET", route, "", response, sizeof(response)) == 409);
    assert(c300x_video_doorbell_call_answer(runtime->video));
    wait_ring_code(200, 1);
    station_send("BYE", 2, NULL);
    wait_high_detach();
    /* Without a ring the setting decides: Low now. */
    assert(calls_api("GET", route, "", response, sizeof(response)) == 404);
    assert(strstr(response, "ring_high_snapshot_disabled"));
    close(fd);
}

/* Doorbell calls switched to High during a Low ring: this ring keeps Low,
 * adds no High client and its High still stays disabled. */
static void ring_low_flip_on(void) {
    const char *route = "/api/v1/video/doorbell/snapshot/high";
    char response[4096];
    assert(calls_api("GET", route, "", response, sizeof(response)) == 404);
    int fd;
    ring_starts(&fd);
    int low = atomic_load(&ring_video_port);
    assert(low);
    send_video_payload(low, 98, 2, red_idr, sizeof(red_idr), false);
    unsigned char frame[16 + sizeof(red_idr)];
    assert(recv(fd, frame, sizeof(frame), MSG_WAITALL) == sizeof(frame));
    __atomic_store_n(&runtime->config->video_av_ring_high_resolution, 1, __ATOMIC_RELAXED);
    send_video_payload(low, 98, 3, red_idr, sizeof(red_idr), false);
    assert(recv(fd, frame, sizeof(frame), MSG_WAITALL) == sizeof(frame));
    assert(atomic_load(&local_high_port) == 0);
    assert(calls_api("GET", route, "", response, sizeof(response)) == 404);
    assert(strstr(response, "ring_high_snapshot_disabled"));
    assert(c300x_video_doorbell_call_answer(runtime->video));
    wait_ring_code(200, 1);
    station_send("BYE", 2, NULL);
    long long end = __real_c300x_monotonic_ms() + WAIT_MS;
    while (calls_api("GET", route, "", response, sizeof(response)) != 409) {
        assert(__real_c300x_monotonic_ms() < end);
        usleep(10000);
    }
    assert(atomic_load(&local_high_port) == 0 && atomic_load(&local_high_detached) == 0);
    close(fd);
}

/* These cases have exactly one client before the handoff. A revoked slot
 * no longer counts as a viewer, but still excludes another scoped client
 * until the RTSP worker unregisters it and reports the disconnect. */
static void wait_first_disconnect(void) {
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    while (!atomic_load(&disconnected)) {
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(1000);
    }
}

static void scoped_failed_play(const char *reason) {
    const char *path = "/outdoor-units/20/video";
    atomic_store(&station_busy, !strcmp(reason, "scoped_sip_answer_486"));
    atomic_store(&refuse_register, !strcmp(reason, "scoped_sip_register_403"));
    atomic_store(&provisional_only, !strcmp(reason, "scoped_sip_answer_timeout"));
    atomic_store(&withhold_video, !strcmp(reason, "scoped_video_timeout"));
    int fd = scoped_open(path);
    if (!strcmp(reason, "scoped_generation_revoked")) {
        atomic_store(&hold_register, 1);
        const char play[] = "PLAY /outdoor-units/20/video RTSP/1.0\r\nCSeq: 3\r\n\r\n";
        assert(c300x_media_sip_send_all(fd, play, sizeof(play)-1) > 0);
        long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
        while (atomic_load(&hold_register) != 2) {
            assert(__real_c300x_monotonic_ms() < deadline);
            usleep(1000);
        }
        bus("*8*1#5#4#21*11##");
        wait_first_disconnect();
        atomic_store(&hold_register, 0);
        char byte;
        assert(recv(fd, &byte, 1, 0) == 0);
    } else {
        if (!strcmp(reason, "scoped_busy")) c300x_media_scoped_call_state(true, NULL, 0, NULL, NULL);
        int code = rtsp_request(fd, "PLAY", path, "");
        /* Rollback of an established dialog can close the socket before the response. */
        assert(code == 503 || (code == -1 && atomic_load(&withhold_video)));
    }
    close(fd);
    wait_first_disconnect();
    assert(atomic_load(&attempted_503) == 1);
    expect_play_failure(reason);
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    while (atomic_load(&provisional_only) && !atomic_load(&withdrawn_invites)) {
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(1000);
    }
    assert(atomic_load(&withdrawn_invites) == atomic_load(&provisional_only));
}

static void scoped_retry_after_refusal(void) {
    const char *path = "/outdoor-units/20/video";
    scoped_failed_play("scoped_sip_answer_486");
    int closed = 1;
    atomic_store(&station_busy, 0);
    for (int i = 0; i < 12; i++) {
        int fd = rtsp_open();
        assert(rtsp_request(fd, "DESCRIBE", path, "") == 503);
        assert(strstr(rtsp_response, "Retry-After: "));
        close(fd);
        wait_disconnects(++closed);
    }
    assert(atomic_load(&ondemand_invites) == 1);
    char json[C300X_VIEW_START_JSON_SIZE];
    start_json(json, sizeof(json));
    assert(strstr(json, "\"fixed\":{\"code\":\"scoped_sip_answer_486\""));
    int fd = scoped_open("/outdoor-units/21/video");
    assert(rtsp_request(fd, "PLAY", "/outdoor-units/21/video", "") == 200);
    close(fd);
    wait_disconnects(++closed);
    fd = rtsp_open();
    assert(rtsp_request(fd, "DESCRIBE", path, "") == 503);
    close(fd);
    wait_disconnects(++closed);
    atomic_store(&clock_offset, 5100);
    fd = scoped_open(path);
    assert(rtsp_request(fd, "PLAY", path, "") == 200);
    close(fd);
    wait_disconnects(++closed);
}

/* A ring takes over a fixed view and gets the microphone, also from a view that talked. */
static void scoped_ring_talkback(const char *path) {
    atomic_store(&station_busy, 0);
    int scoped = scoped_open(path);
    atomic_store(&hold_play, 1);
    assert(rtsp_request(scoped, "PLAY", path, "") == 200);

    struct sockaddr_in local = {.sin_family = AF_INET, .sin_addr.s_addr = htonl(INADDR_LOOPBACK)};
    int mic = socket(AF_INET, SOCK_DGRAM, 0);
    assert(__real_bind(mic, (struct sockaddr *)&local, sizeof(local)) == 0);
    char offer[1024];
    const char *audio = strstr(station_sdp, "7078");
    snprintf(offer, sizeof(offer), "%.*s%u%s", (int)(audio-station_sdp), station_sdp, bound_port(mic), audio+4);
    bus("*8*1#1#4#20*11##");
    station_send("INVITE", 1, offer);
    wait_ring_code(183, 1);
    assert(atomic_load(&talkback_port) > 0 && atomic_load(&hold_play) == 2);
    atomic_store(&hold_play, 0);
    wait_byes(1);
    wait_first_disconnect();
    int preview = rtsp_open();
    int describe_code = rtsp_request(preview, "DESCRIBE", "/doorbell-video", "");
    if (describe_code != 200) fprintf(stderr, "preview DESCRIBE: %d\n", describe_code);
    assert(describe_code == 200);
    assert(rtsp_request(preview, "SETUP", "/doorbell-video", "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n") == 200);
    assert(rtsp_request(preview, "PLAY", "/doorbell-video", "") == 200);
    rtsp_playing(preview, "/doorbell-video");
    assert(c300x_video_doorbell_call_answer(runtime->video));
    wait_ring_code(200, 1);
    assert(c300x_media_ring_talkback_peer_ready(runtime->video, preview));
    unsigned char packet[25] = {0x80, 0x80};
    local.sin_port = htons((uint16_t)atomic_load(&talkback_port));
    assert(sendto(mic, packet, sizeof(packet), 0, (struct sockaddr *)&local, sizeof(local)) == sizeof(packet));
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    for (;;) {
        struct pollfd pollfd = {.fd=mic, .events=POLLIN};
        assert(poll(&pollfd, 1, WAIT_MS) > 0);
        unsigned char rx[1024];
        int n = recv(mic, rx, sizeof(rx), 0);
        /* The relayed packet, without the source's marker bit. */
        if (n == (int)sizeof(packet) + (real_srtp ? 10 : 0) && rx[1] == (packet[1] & 0x7f)) break;
        assert(__real_c300x_monotonic_ms() < deadline);
    }
    char byte;
    assert(recv(scoped, &byte, 1, 0) == 0);
    station_send("BYE", 2, NULL);
    close(mic); close(scoped); close(preview);
}

/* An outdoor unit without a camera rings (a tester's layout, 23 without a
 * camera): bt_answering_machine invites with one m=audio and no m=video.
 * The agent answers the ring with audio only, HA's answer brings the call
 * up and the agent talks to the station's audio port; it opens no video
 * port, and the caller frame's mode 2 tells that 23 has no camera. */
static void ring_audio_unit(void) {
    char data[4096], offer[1024];
    struct sockaddr_in local = {.sin_family = AF_INET, .sin_addr.s_addr = htonl(INADDR_LOOPBACK)};
    int station = socket(AF_INET, SOCK_DGRAM, 0);
    assert(__real_bind(station, (struct sockaddr *)&local, sizeof(local)) == 0);
    snprintf(offer, sizeof(offer),
             "v=0\r\no=c300x 1 1 IN IP4 127.0.0.1\r\ns=Talk\r\nc=IN IP4 127.0.0.1\r\nt=0 0\r\n"
             "m=audio %u RTP/SAVP 96 97 98 0 8 101 99 100\r\na=rtpmap:96 speex/8000\r\n"
             "a=crypto:1 AEAD_AES_128_GCM inline:QUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQQ==\r\n"
             "a=crypto:2 AES_CM_128_HMAC_SHA1_80 inline:" TEST_KEY "\r\n", bound_port(station));
    bus("*8*1#1#2#23*11##");
    station_send("INVITE", 1, offer);
    wait_ring_code(183, 1);
    bus("*8*9#1#2*23##");
    wait_event("call.caller_identified", 1, data, sizeof(data));
    assert(strstr(data, "\"unit\":\"23\""));
    assert(c300x_video_doorbell_call_answer(runtime->video));
    wait_ring_code(200, 1);
    pthread_mutex_lock(&codes_mutex);
    assert(ring_audio_answers == 2 && ring_video_answers == 0);
    pthread_mutex_unlock(&codes_mutex);
    assert(atomic_load(&ring_video_port) == 0 && atomic_load(&local_high_port) == 0);
    unsigned char rx[512];
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    for (int n = 0; n < 12 || (rx[0] & 0xc0) != 0x80; ) { /* past the STUN keepalives */
        struct pollfd pollfd = {.fd = station, .events = POLLIN};
        assert(poll(&pollfd, 1, WAIT_MS) > 0 && __real_c300x_monotonic_ms() < deadline);
        n = (int)recv(station, rx, sizeof(rx), 0);
    }
    const char *unit = NULL;
    long long settle = __real_c300x_monotonic_ms() + WAIT_MS;
    do { /* The agent learns the unit's media in its next tick, not at the first packet. */
        assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
        unit = strstr(data, "\"id\":\"23\"");
        if (unit && strstr(unit, "\"video\":false")) break;
        usleep(20000);
    } while (__real_c300x_monotonic_ms() < settle);
    if (!unit || !strstr(unit, "\"video\":false") || strstr(data, "\"video\":true"))
        fprintf(stderr, "outdoor-units: %s\n", data);
    assert(unit && strstr(unit, "\"video\":false") && !strstr(data, "\"video\":true"));
    /* The answered ring's stream lists no video track: a WebRTC player that is
     * offered one waits for its first picture and never plays the door audio. */
    int answer = rtsp_open();
    assert(rtsp_request(answer, "DESCRIBE", "/doorbell", "Accept: application/sdp\r\n") == 200);
    assert(!strstr(rtsp_response, "m=video") && strstr(rtsp_response, "a=control:streamid=0\r\n")
           && strstr(rtsp_response, "a=control:streamid=2\r\na=sendonly\r\n"));
    assert(rtsp_request(answer, "SETUP", "/doorbell/streamid=0", "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n") == 200);
    assert(rtsp_request(answer, "SETUP", "/doorbell/streamid=2", "Transport: RTP/AVP/TCP;unicast;interleaved=2-3\r\n") == 200);
    assert(rtsp_request(answer, "PLAY", "/doorbell", "") == 200);
    close(answer);
    station_send("BYE", 2, NULL);
    wait_event("doorbell.media.closed", 1, NULL, 0);
    close(station);
}

static void expect_unit_video(const char *id, const char *video) {
    char data[4096], key[64], expected[32];
    assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
    snprintf(key, sizeof(key), "\"id\":\"%s\",", id);
    snprintf(expected, sizeof(expected), "\"video\":%s,", video);
    const char *row = strstr(data, key);
    const char *field = row ? strstr(row, "\"video\":") : NULL;
    const char *end = row ? strchr(row, '}') : NULL;
    if (!field || !end || field >= end || strncmp(field, expected, strlen(expected))) {
        fprintf(stderr, "expected unit %s %s got %s\n", id, expected, field ? field : "no unit");
        abort();
    }
}

/* One audio-only SIP dialog. Mode 3 identifies an entrance but, unlike mode
 * 2/4, gives it no media capability independently of the dialog. */
static void ring_audio_invite(const char *scenario) {
    char data[4096], offer[1024], id[32], next[32];
    struct c300x_video_status current;
    struct sockaddr_in local = {.sin_family = AF_INET, .sin_addr.s_addr = htonl(INADDR_LOOPBACK)};
    int station = socket(AF_INET, SOCK_DGRAM, 0);
    assert(__real_bind(station, (struct sockaddr *)&local, sizeof(local)) == 0);
    snprintf(offer, sizeof(offer),
             "v=0\r\no=c300x 1 1 IN IP4 127.0.0.1\r\ns=Talk\r\nc=IN IP4 127.0.0.1\r\nt=0 0\r\n"
             "m=audio %u RTP/SAVP 96 97 98 0 8 101 99 100\r\na=rtpmap:96 speex/8000\r\n"
             "a=crypto:2 AES_CM_128_HMAC_SHA1_80 inline:" TEST_KEY "\r\n", bound_port(station));
    bus("*8*1#1#2#23*11##");
    wait_event("doorbell.pressed", 1, data, sizeof(data));
    call_id_of(data, id);
    if (!strcmp(scenario, "_conflict")) {
        bus("*8*9#1#3*20##");
        bus("*8*9#1#3*21##");
        wait_event("call.caller_identified", 2, data, sizeof(data));
        assert(display_other_in_calls(id));
    }
    station_send("INVITE", 1, offer);
    wait_ring_code(183, 1);
    bus("*#8**35*1*0*0##");
    wait_event("station.call_state", 1, NULL, 0);
    status(&current);
    assert(current.ring_call_active && current.ring_audio_only && !current.ring_answer_requested
           && !current.ring_answered && ring_code_seen(200) == 0);
    if (!*scenario) {
        wait_event("call.caller_identified", 1, data, sizeof(data));
        assert(strstr(data, "\"unit\":\"23\"") && strstr(data, "\"attribution\":\"default_fallback\""));
        bus("*#8**35*2*0*0##");
        wait_event("station.call_state", 2, NULL, 0);
        expect_unit_video("23", "null");
        assert(!count_events("outdoor_units.changed") && access("outdoor-units-media", F_OK) != 0);
        bus("*8*9#1#3*21##"); /* The first press now has exactly one caller. */
        wait_event("outdoor_units.changed", 1, NULL, 0);
        expect_unit_video("23", "null");
        expect_unit_video("21", "false");
        assert(count_events("outdoor_units.changed") == 1);
    } else if (!strcmp(scenario, "_plain") || !strcmp(scenario, "_qualified")) {
        bool qualified = !strcmp(scenario, "_qualified");
        bus(qualified ? "*8*9#1#3*21#3##" : "*8*9#1#3*21##");
        wait_event("call.caller_identified", 1, data, sizeof(data));
        assert(strstr(data, qualified ? "\"media_unit_confirmed\":true" : "\"media_unit_confirmed\":false"));
        bus("*#8**35*2*0*0##");
        wait_event("station.call_state", 2, NULL, 0);
        expect_unit_video("21_2", "null");
        expect_unit_video("21_3", qualified ? "false" : "null");
        assert(count_events("outdoor_units.changed") == (qualified ? 1 : 0));
        if (!qualified) {
            /* The old action target stays 21_2. Only media proof changes. */
            for (int exact = 1; exact >= 0; exact--) {
                bus(exact ? "*8*9#1#3*21#2##" : "*8*9#1#3*21##");
                wait_event("video.view_changed", 2 - exact, data, sizeof(data));
                assert(strstr(data, id) && strstr(data, "\"unit\":\"21_2\"") && strstr(data, "\"view\":null"));
                assert(strstr(data, exact ? "\"media_unit_confirmed\":true" : "\"media_unit_confirmed\":false"));
                assert(calls_api("GET", "/api/v1/calls", "", data, sizeof(data)) == 200);
                assert(strstr(data, exact ? "\"media_unit_confirmed\":true" : "\"media_unit_confirmed\":false"));
            }
            assert(count_events("call.caller_identified") == 1);
        }
    } else if (!strcmp(scenario, "_video_caller")) {
        bus("*8*9#1#4*21##");
        wait_event("call.caller_identified", 1, NULL, 0);
        bus("*#8**35*2*0*0##");
        wait_event("station.call_state", 2, NULL, 0);
        expect_unit_video("21", "true");
        assert(count_events("outdoor_units.changed") == 1);
    } else {
        if (strcmp(scenario, "_conflict")) {
            bool retired = !strcmp(scenario, "_retired");
            if (retired) {
                bus("*#8**35*0*0*0##");
                wait_event("station.call_state", 2, NULL, 0);
            }
            atomic_fetch_add(&clock_offset, 4 * C300X_CALLER_WAIT_MS);
            if (retired) wait_event("call.ended", 1, NULL, 0);
            bus("*8*1#1#2#21*11##");
            wait_event("doorbell.pressed", 2, data, sizeof(data));
            call_id_of(data, next);
            assert((strcmp(id, next) != 0) == retired);
            assert(strstr(data, retired ? "\"press_seq\":1" : "\"press_seq\":2"));
            bus("*8*9#1#3*21##");
        }
        expect_unit_video("21", "null");
        assert(access("outdoor-units-media", F_OK) != 0);
    }
    station_send("CANCEL", 1, NULL);
    wait_ring_code(200, 1);
    wait_event("doorbell.media.closed", 1, NULL, 0);
    close(station);
}

/* The same station's default unit rings with video: the ring INVITE with
 * m=video keeps nothing. */
static void ring_video_invite(void) {
    char data[4096];
    bus("*8*1#1#4#23*11##");
    station_send("INVITE", 1, station_sdp);
    wait_ring_code(183, 1);
    wait_event("call.caller_identified", 1, data, sizeof(data));
    assert(strstr(data, "\"unit\":\"23\"") && strstr(data, "\"attribution\":\"default_fallback\""));
    usleep(300000);
    assert(access("outdoor-units-media", F_OK) != 0 && count_events("outdoor_units.changed") == 0);
    assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
    const char *unit = strstr(data, "\"id\":\"23\"");
    assert(unit && strstr(unit, "\"video\":null"));
    station_send("CANCEL", 1, NULL);
    wait_ring_code(200, 1);
    wait_event("doorbell.media.closed", 1, NULL, 0);
}

/* Keep the old RTSP worker or SIP registrar paused across the ring. */
static void scoped_ring_preemption(bool registered) {
    const char *path = "/cameras/tvcc_21_2/video";
    atomic_store(&station_busy, 0);
    int scoped = scoped_open(path), preview = -1;
    if (registered) {
        atomic_store(&hold_play, 1);
        assert(rtsp_request(scoped, "PLAY", path, "") == 200);
    } else {
        atomic_store(&hold_register, 1);
        const char play[] = "PLAY /cameras/tvcc_21_2/video RTSP/1.0\r\nCSeq: 3\r\n\r\n";
        assert(c300x_media_sip_send_all(scoped, play, sizeof(play)-1) > 0);
        long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
        while (atomic_load(&hold_register) != 2) {
            assert(__real_c300x_monotonic_ms() < deadline);
            usleep(1000);
        }
    }
    bus("*8*1#1#4#20*11##");
    station_send("INVITE", 1, station_sdp);
    wait_ring_code(183, 1);
    if (registered) {
        assert(atomic_load(&hold_play) == 2);
        preview = rtsp_open();
        assert(rtsp_play(preview, "/doorbell-video") == 200);
        send_video(atomic_load(&scoped_port), 98, 0x21);
        int sip_fd = atomic_load(&scoped_sip_fd);
        assert(c300x_media_sip_send_all(sip_fd, scoped_peer_bye, strlen(scoped_peer_bye)) > 0);
        long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
        while (!atomic_load(&scoped_bye_ack)) {
            assert(__real_c300x_monotonic_ms() < deadline);
            usleep(1000);
        }
        atomic_store(&hold_play, 0);
    } else {
        atomic_store(&hold_register, 0);
    }
    wait_first_disconnect();
    assert(atomic_load(&ondemand_invites) == (int)registered);
    if (registered) wait_byes(1);
    assert(atomic_load(&station_byes) == (int)registered);
    char byte;
    assert(recv(scoped, &byte, 1, 0) == 0);
    if (!registered) {
        preview = rtsp_open();
        assert(rtsp_play(preview, "/doorbell-video") == 200);
    }
    assert(rtsp_request(preview, "OPTIONS", "/doorbell-video", "") == 200);
    assert(c300x_video_doorbell_call_answer(runtime->video));
    wait_ring_code(200, 1);
    assert(c300x_media_ring_talkback_peer_ready(runtime->video, preview));
    station_send("BYE", 2, NULL);
    close(scoped); close(preview);
}

/* The running view as the status and the doorbell events name it. */
static void expect_view(const char *json) {
    struct c300x_video_status s;
    char view[256];
    status(&s);
    assert(c300x_view_source_json(runtime->config, &s, view, sizeof(view)));
    if (strcmp(view, json)) fprintf(stderr, "view: %s\n", view);
    assert(!strcmp(view, json));
}

/* The nth video.view_changed: the view as status named it when it went out. */
static void expect_view_event(int nth, const char *view) {
    char data[4096], want[320];
    wait_event("video.view_changed", nth, data, sizeof(data));
    snprintf(want, sizeof(want), "{\"view\":%s}", view);
    if (strcmp(data, want)) fprintf(stderr, "view event %d: %s\n", nth, data);
    assert(!strcmp(data, want));
}

static void module_view(const char *test) {
    bool side = !strcmp(test, "scoped_module_side");
    const char *path = side ? "/outdoor-units/21/video" : "/outdoor-units/20/video";
    char data[4096];
    atomic_store(&station_busy, 0);
    if (!strcmp(test, "scoped_module_inventory")) {
        assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
        assert(!strstr(data, "module-"));
        const char *front = strstr(data, "\"id\":\"20\""), *other = strstr(data, "\"id\":\"21\"");
        const char *yes = "\"unit_stream_supported\":true,\"on_demand_supported\":true";
        const char *no = "\"unit_stream_supported\":false,\"on_demand_supported\":false";
        assert(front && strstr(front, yes) && strstr(front, yes) < strchr(front, '}'));
        assert(other && strstr(other, no) && strstr(other, no) < strchr(other, '}'));
        assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{\"unit\":\"21\"}",
                         data, sizeof(data)) == 409);
        assert(strstr(data, "unit_video_unsupported"));
        return;
    }
    if (!strcmp(test, "scoped_module_ring")) {
        bus("*8*1#1#4#20*11##");
        station_send("INVITE", 1, station_sdp);
        wait_ring_code(183, 1);
        bus("*8*9#1#4*21##");
        wait_event("call.caller_identified", 1, data, sizeof(data));
        assert(strstr(data, "\"unit\":\"21\""));
        station_send("CANCEL", 1, NULL);
        wait_ring_code(200, 1);
        wait_event("doorbell.media.closed", 1, NULL, 0);
        assert(!atomic_load(&ondemand_invites));
        return;
    }
    if (!strcmp(test, "scoped_module_station")) {
        int fd = rtsp_open();
        assert(rtsp_play(fd, "/doorbell") == 200);
        expect_log("Imodule-20");
        close(fd);
        return;
    }
    int fd = scoped_open(path);
    if (!strcmp(test, "scoped_module_change")) assert(rename("next.json", "modules.json") == 0);
    if (!strcmp(test, "scoped_module_refuse") || !strcmp(test, "scoped_module_change")) {
        assert(rtsp_request(fd, "PLAY", path, "") == 503);
        expect_play_failure("scoped_sip_module_unavailable");
        assert(!atomic_load(&ondemand_invites));
    } else {
        assert(rtsp_request(fd, "PLAY", path, "") == 200);
        /* As in scoped_live: the slot is marked played after the 200. */
        assert(rtsp_request(fd, "GET_PARAMETER", path, "") == 200);
        expect_log(side ? "Imodule-21" : !strcmp(test, "scoped_module_numeric") ? "I20" : "Imodule-20");
        expect_view(side ? "{\"source\":\"/outdoor-units/21/video\",\"fixed\":true,\"station_joins\":false}"
                         : "{\"source\":\"/outdoor-units/20/video\",\"fixed\":true,\"station_joins\":true}");
        send_video(atomic_load(&scoped_port), 98, 0x20);
        expect_video(fd, 0x20);
    }
    close(fd);
}

static void scoped_live(int named) {
    const char *path = named == 2 ? "/cameras/vde_camera_24/video"
        : named ? "/cameras/tvcc_21_2/video" : "/outdoor-units/21/video";
    char data[4096];
    if (!named) {
        bus("*8*66*21##");
        wait_event("door.opened", 1, NULL, 0);
    }
    atomic_store(&station_busy, 0);
    int fd = scoped_open(path);
    assert(!atomic_load(&ondemand_invites));
    assert(rtsp_request(fd, "PLAY", path, "") == 200);
    /* PLAY sends 200 before marking the slot played. Synchronize before
     * injecting our only valid packet, unlike a continuously sending peer. */
    assert(rtsp_request(fd, "GET_PARAMETER", path, "") == 200);
    struct c300x_video_status s;
    status(&s);
    assert(s.rtsp_play_requests == 1 && !s.rtsp_play_failures);
    expect_log(named == 2 ? "I24" : named ? "I21#2T" : "I21");
    int port = atomic_load(&scoped_port);
    send_video(port, 98, 0xee); /* Auth failure in injected SRTP provider. */
    send_video(port, 97, 0x20); /* Wrong payload on the right socket. */
    send_video(port, 98, 0x21);
    expect_video(fd, 0x21);
    char view[128];
    snprintf(view, sizeof(view), "{\"source\":\"%s\",\"fixed\":true,\"station_joins\":false}", path);
    expect_view(view);
    assert(atomic_load(&ondemand_invites) == 1);
    if (named == 2) {
        assert(rtsp_request(fd, "TEARDOWN", path, "") == 200);
    } else if (named) {
        if (named == 3) {
            bus("*8*1#5#4#20*11##");
            wait_event("call.view_started", 1, NULL, 0);
            send_video(port, 98, 0x20); /* The old dialog is still authenticated. */
        } else if (named == 4) {
            const char update[] = "UPDATE sip:homeassistant@test.local SIP/2.0\r\n"
                "Content-Type: application/sdp\r\nContent-Length: 5\r\n\r\nv=0\r\n";
            assert(c300x_media_sip_send_all(atomic_load(&scoped_sip_fd), update, sizeof(update)-1) > 0);
        } else {
            bus("*8*1#1#4#20*11##");
            wait_event("doorbell.pressed", 1, NULL, 0);
        }
    } else {
        assert(c300x_video_activate(runtime->video, 0, "20"));
    }
    wait_byes(1);
    wait_clients(0);
    send_video(port, 98, 0x20);
    unsigned char byte;
    assert(recv(fd, &byte, 1, 0) == 0);
    close(fd);
    if (!named) {
        const char *front = "/outdoor-units/20/video";
        wait_first_disconnect();
        fd = scoped_open(front);
        assert(rtsp_request(fd, "PLAY", front, "") == 200);
        assert(rtsp_request(fd, "GET_PARAMETER", front, "") == 200);
        int next = atomic_load(&scoped_port);
        if (port != next) send_video(port, 98, 0x21);
        send_video(next, 98, 0xee); /* Previous dialog's key on the new port. */
        send_video(next, 98, 0x20);
        expect_video(fd, 0x20);
        close(fd);
        wait_byes(2);
    }
}

/* The fixed view carries its own dialog's door audio; a client without the
 * audio track gets none. */
static void wait_disconnects(int count) {
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    while (atomic_load(&disconnected) < count) {
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(1000);
    }
}

static uint32_t rtp_timestamp(const unsigned char *rtp) {
    return (uint32_t)rtp[4] << 24 | (uint32_t)rtp[5] << 16 | (uint32_t)rtp[6] << 8 | rtp[7];
}

static void send_audio(unsigned char value) {
    unsigned char payload[40];
    memset(payload, value, sizeof(payload));
    send_rtp(atomic_load(&ondemand_audio_port), 0, 1, payload, sizeof(payload), false, 'A');
}

static void scoped_audio(void) {
    const char *path = "/outdoor-units/20/video";
    char track[128];
    atomic_store(&station_busy, 0);
    int fd = rtsp_open();
    assert(rtsp_request(fd, "DESCRIBE", path, "") == 200);
    const char *audio = strstr(rtsp_response, "\r\nm=audio 0 RTP/AVP 0\r\na=rtpmap:0 PCMU/8000\r\na=control:streamid=0\r\n");
    const char *video = strstr(rtsp_response, "\r\nm=video 0 RTP/AVP 96\r\n");
    assert(audio && video && audio < video);
    snprintf(track, sizeof(track), "%s/streamid=0", path); /* SDP order, as go2rtc sets up. */
    assert(rtsp_request(fd, "SETUP", track, "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n") == 200);
    assert(strstr(rtsp_response, "interleaved=0-1\r\n"));
    snprintf(track, sizeof(track), "%s/streamid=1", path);
    assert(rtsp_request(fd, "SETUP", track, "Transport: RTP/AVP/TCP;unicast;interleaved=4-5\r\n") == 200);
    assert(rtsp_request(fd, "PLAY", path, "") == 200);
    assert(rtsp_request(fd, "GET_PARAMETER", path, "") == 200);
    send_audio(0x5a);
    unsigned char frame[4 + 12 + 40];
    assert(recv(fd, frame, sizeof(frame), MSG_WAITALL) == sizeof(frame));
    assert(frame[0] == '$' && frame[1] == 0 && frame[2] == 0 && frame[3] == 12 + 40);
    assert(frame[4] == 0x80 && (frame[5] & 0x7f) == 0);
    for (size_t i = 16; i < sizeof(frame); ++i) assert(frame[i] == 0x5a);
    assert(rtp_timestamp(frame + 4) == 1); /* The view's output starts at its source's. */
    send_video(atomic_load(&scoped_port), 98, 0x21);
    expect_video(fd, 0x21);
    close(fd);
    wait_byes(1);
    wait_disconnects(1);
    /* Each refused SETUP ends its connection: a channel that overlaps the video's, for either audio track. */
    for (int refused = 0; refused < 2; ++refused) {
        fd = scoped_open(path);
        snprintf(track, sizeof(track), "%s/streamid=%d", path, refused ? 2 : 0);
        assert(rtsp_request(fd, "SETUP", track, "Transport: RTP/AVP/TCP;unicast;interleaved=5-6\r\n") == 461);
        close(fd);
        wait_disconnects(refused + 2);
    }

    /* The next view's audio is numbered from its own start, not on from the last view's. */
    fd = scoped_open(path);
    snprintf(track, sizeof(track), "%s/streamid=0", path);
    assert(rtsp_request(fd, "SETUP", track, "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n") == 200);
    assert(rtsp_request(fd, "PLAY", path, "") == 200);
    assert(rtsp_request(fd, "GET_PARAMETER", path, "") == 200);
    send_audio(0x5b);
    assert(recv(fd, frame, sizeof(frame), MSG_WAITALL) == sizeof(frame));
    assert(frame[0] == '$' && frame[1] == 0 && frame[16] == 0x5b);
    assert(rtp_timestamp(frame + 4) == 1);
    send_video(atomic_load(&scoped_port), 98, 0x22);
    expect_video(fd, 0x22);
    close(fd);
    wait_byes(2);
}

/* An outdoor unit without a camera, in a tester's layout (20, 21 and 23,
 * 23 without a camera). Its first view, not known yet, offers video: the
 * station declines it and the same PLAY goes on with the door audio, and
 * the agent keeps that 23 has no camera. The next view of 23 lists no video
 * track and plays with audio alone. 20 stays unknown throughout. */
static void scoped_audio_unit(void) {
    const char *path = "/outdoor-units/23/video";
    char track[128], data[4096];
    unsigned char frame[4 + 12 + 40];
    atomic_store(&station_busy, 0);
    atomic_store(&decline_video, 1);
    assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
    assert(strstr(data, "\"id\":\"23\"") && !strstr(data, "\"video\":true") && !strstr(data, "\"video\":false"));
    for (int view = 0; view < 2; ++view) {
        int fd = rtsp_open();
        assert(rtsp_request(fd, "DESCRIBE", path, "") == 200);
        assert(strstr(rtsp_response, "\r\nm=audio 0 RTP/AVP 0\r\na=rtpmap:0 PCMU/8000\r\na=control:streamid=0\r\n"));
        assert(strstr(rtsp_response, "\r\na=control:streamid=2\r\na=sendonly\r\n"));
        assert(!strstr(rtsp_response, "\r\nm=video ") == (view == 1));
        snprintf(track, sizeof(track), "%s/streamid=0", path);
        assert(rtsp_request(fd, "SETUP", track, "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n") == 200);
        snprintf(track, sizeof(track), "%s/streamid=1", path);
        assert(rtsp_request(fd, "SETUP", track, "Transport: RTP/AVP/TCP;unicast;interleaved=4-5\r\n")
               == (view == 0 ? 200 : 404));
        if (view == 1) { /* A refused SETUP ends the connection. */
            close(fd);
            wait_disconnects(2);
            fd = rtsp_open();
            assert(rtsp_request(fd, "DESCRIBE", path, "") == 200);
            snprintf(track, sizeof(track), "%s/streamid=0", path);
            assert(rtsp_request(fd, "SETUP", track, "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n") == 200);
        }
        assert(rtsp_request(fd, "PLAY", path, "") == 200);
        assert(rtsp_request(fd, "GET_PARAMETER", path, "") == 200);
        send_audio((unsigned char)(0x5a + view));
        assert(recv(fd, frame, sizeof(frame), MSG_WAITALL) == sizeof(frame));
        assert(frame[0] == '$' && frame[1] == 0 && frame[16] == 0x5a + view);
        assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
        const char *unit = strstr(data, "\"id\":\"23\"");
        assert(unit && strstr(unit, "\"video\":false") && !strstr(data, "\"video\":true"));
        close(fd);
        wait_byes(view + 1);
        wait_disconnects(view ? 3 : 1);
        /* The station ends its view. */
        bus("*8*3#5#2*4112##");
        wait_event("doorbell.media.closed", view + 1, NULL, 0);
    }
    assert(atomic_load(&ondemand_invites) == 2);
}

/* The station at 112 (tester's layout). Another indoor unit at 113 talks to
 * 20 with audio only: its frames tell nothing of 20's camera. This
 * station's own audio-only view frame of 23 tells that 23 has none. */
static void audio_unit_other_indoor(void) {
    char data[4096];
    bus("*8*1#5#2#20*113##");
    bus("*8*9#5#2*20##");
    wait_event("doorbell.view_requested", 1, NULL, 0);
    bus("*8*3#5#2*4113##");
    wait_event("doorbell.media.closed", 1, NULL, 0);
    bus("*8*1#5#2#23*112##");
    wait_event("doorbell.view_requested", 2, NULL, 0);
    const char *unit = NULL;
    for (long long deadline = __real_c300x_monotonic_ms() + WAIT_MS; !unit || !strstr(unit, "\"video\":false"); usleep(10000)) {
        assert(__real_c300x_monotonic_ms() < deadline);
        assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
        unit = strstr(data, "\"id\":\"23\"");
    }
    unit = strstr(data, "\"id\":\"20\"");
    assert(unit && !strncmp(strstr(unit, "\"video\":"), "\"video\":null", 12));
}

/* 23 is kept as a unit without a camera (outdoor-units-media "23 0"), but
 * the station answers its view with video: the view, started without a
 * video track, goes on with the door audio, and the agent keeps from that
 * answer that 23 has a camera. Its next view lists the video track. */
static void scoped_audio_unit_camera(void) {
    const char *path = "/outdoor-units/23/video";
    char track[128], data[4096];
    atomic_store(&station_busy, 0);
    assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
    assert(strstr(strstr(data, "\"id\":\"23\""), "\"video\":false"));
    int fd = rtsp_open();
    assert(rtsp_request(fd, "DESCRIBE", path, "") == 200 && !strstr(rtsp_response, "\r\nm=video "));
    snprintf(track, sizeof(track), "%s/streamid=0", path);
    assert(rtsp_request(fd, "SETUP", track, "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n") == 200);
    assert(rtsp_request(fd, "PLAY", path, "") == 200);
    assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
    const char *unit = strstr(data, "\"id\":\"23\"");
    assert(unit && strstr(unit, "\"video\":true") && !strstr(data, "\"video\":false"));
    close(fd);
    wait_byes(1);
    wait_disconnects(1);
    fd = rtsp_open();
    assert(rtsp_request(fd, "DESCRIBE", path, "") == 200 && strstr(rtsp_response, "\r\nm=video "));
    close(fd);
}

/* The station's next audio packet, past the STUN keepalives: 160 PCMU bytes
 * (protected when real SRTP runs). */
static int station_audio(int fd, unsigned char *rx, size_t len) {
    int n;
    do {
        struct pollfd pollfd = {.fd = fd, .events = POLLIN};
        assert(poll(&pollfd, 1, WAIT_MS) > 0);
        n = (int)recv(fd, rx, len, 0);
    } while (n > 0 && (rx[0] & 0xc0) != 0x80);
    assert(n == 12 + 160 + (real_srtp ? 10 : 0) && rx[0] == 0x80 && (rx[1] & 0x7f) == 0);
    return n;
}

/* The client that starts an outdoor unit's view talks to that unit as on
 * the station path: its backchannel goes into the view's own dialog, with
 * silence while it is quiet. A camera's view has no backchannel. */
static void scoped_talk(void) {
    const char *path = "/outdoor-units/21/video", *camera = "/cameras/tvcc_21_2/video";
    char track[128];
    unsigned char rx[512];
    int fd = rtsp_open();
    assert(rtsp_request(fd, "DESCRIBE", camera, "") == 200);
    assert(!strstr(rtsp_response, "sendonly") && !strstr(rtsp_response, "streamid=2"));
    snprintf(track, sizeof(track), "%s/streamid=2", camera);
    assert(rtsp_request(fd, "SETUP", track, "Transport: RTP/AVP/TCP;unicast;interleaved=6-7\r\n") == 404);
    close(fd);
    wait_disconnects(1);

    bus("*8*66*21##");
    wait_event("door.opened", 1, NULL, 0);
    atomic_store(&station_busy, 0);
    struct sockaddr_in local = {.sin_family = AF_INET, .sin_addr.s_addr = htonl(INADDR_LOOPBACK)};
    int station = socket(AF_INET, SOCK_DGRAM, 0);
    assert(__real_bind(station, (struct sockaddr *)&local, sizeof(local)) == 0);
    atomic_store(&station_audio_port, bound_port(station));
    fd = rtsp_open();
    assert(rtsp_request(fd, "DESCRIBE", path, "") == 200);
    assert(strstr(rtsp_response, "a=control:streamid=1\r\nm=audio 0 RTP/AVP 8 0\r\na=rtpmap:8 PCMA/8000\r\n"
                                 "a=rtpmap:0 PCMU/8000\r\na=control:streamid=2\r\na=sendonly\r\n"));
    const char *setups[][2] = {{"0", "0-1"}, {"1", "4-5"}, {"2", "6-7"}};
    for (int i = 0; i < 3; ++i) {
        char transport[96];
        snprintf(track, sizeof(track), "%s/streamid=%s", path, setups[i][0]);
        snprintf(transport, sizeof(transport), "Transport: RTP/AVP/TCP;unicast;interleaved=%s\r\n", setups[i][1]);
        assert(rtsp_request(fd, "SETUP", track, transport) == 200);
    }
    assert(rtsp_request(fd, "PLAY", path, "") == 200);
    assert(rtsp_request(fd, "GET_PARAMETER", path, "") == 200);
    expect_log("I21");
    station_audio(station, rx, sizeof(rx));
    assert(!(rx[1] & 0x80));
    if (!real_srtp) for (int i = 12; i < 12 + 160; ++i) assert(rx[i] == 0xff);
    unsigned char frame[4 + 12 + 160] = {'$', 6, 0, 12 + 160, 0x80, 0x80, 0, 1, 0, 0, 0, 160, 0, 0, 0, 9};
    memset(frame + 16, 0x12, 160);
    assert(c300x_media_sip_send_all(fd, (const char *)frame, sizeof(frame)) > 0);
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    /* The talk frame follows the silence, numbered on and without the client's marker bit. */
    unsigned sequence = (unsigned)rx[2] << 8 | rx[3];
    for (bool talk = false; !talk;) {
        assert(__real_c300x_monotonic_ms() < deadline);
        station_audio(station, rx, sizeof(rx));
        assert(!(rx[1] & 0x80) && ((unsigned)rx[2] << 8 | rx[3]) == (++sequence & 0xffff));
        talk = real_srtp || rx[12] == 0x12; /* Protected payloads tell nothing. */
    }
    if (!real_srtp) for (int i = 12; i < 12 + 160; ++i) assert(rx[i] == 0x12);
    send_video(atomic_load(&scoped_port), 98, 0x21);
    expect_video(fd, 0x21);
    close(fd);
    wait_byes(1);
    close(station);
}

/* Each client gets each packet once, numbered on from its own last one. */
static void expect_audio_run(const int *fds, size_t count, unsigned char first, int packets) {
    uint16_t seq[4];
    uint32_t ts[4];
    assert(count <= 4);
    for (int p = 0; p < packets; ++p) {
        send_audio((unsigned char)(first + p));
        for (size_t i = 0; i < count; ++i) {
            unsigned char frame[4 + 12 + 40];
            assert(recv(fds[i], frame, sizeof(frame), MSG_WAITALL) == sizeof(frame));
            assert(frame[0] == '$' && frame[1] == 0 && frame[3] == 12 + 40 && (frame[5] & 0x7f) == 0);
            assert(frame[16] == first + p && frame[sizeof(frame) - 1] == first + p);
            uint16_t number = (uint16_t)(frame[6] << 8 | frame[7]);
            uint32_t stamp = rtp_timestamp(frame + 4);
            if (p) assert(number == (uint16_t)(seq[i] + 1) && stamp == ts[i] + 40);
            seq[i] = number;
            ts[i] = stamp;
        }
    }
}

/* SETUP audio on 0-1 and video on 4-5, PLAY, then a request that answers
 * only after the slot counts as played. A client that joins a view has no
 * backchannel: its SETUP is refused, the connection goes on. */
static void join_play(int fd, const char *path, bool joins) {
    char track[128];
    assert(rtsp_request(fd, "DESCRIBE", path, "Accept: application/sdp\r\n") == 200);
    assert(strstr(rtsp_response, "\r\nm=audio 0 RTP/AVP 0\r\na=rtpmap:0 PCMU/8000\r\na=control:streamid=0\r\n"));
    assert(strstr(rtsp_response, "\r\nm=video 0 RTP/AVP 96\r\n"));
    /* Only the client that starts an outdoor unit's view talks, the station
     * path's included; one that joins a view listens. */
    bool talks = !joins && (!strncmp(path, "/outdoor-units/", 15) || !strcmp(path, "/doorbell"));
    assert(!strstr(rtsp_response, "\r\na=control:streamid=2\r\na=sendonly\r\n") == !talks);
    snprintf(track, sizeof(track), "%s/streamid=0", path);
    assert(rtsp_request(fd, "SETUP", track, "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n") == 200);
    snprintf(track, sizeof(track), "%s/streamid=1", path);
    assert(rtsp_request(fd, "SETUP", track, "Transport: RTP/AVP/TCP;unicast;interleaved=4-5\r\n") == 200);
    snprintf(track, sizeof(track), "%s/streamid=2", path);
    if (joins || talks)
        assert(rtsp_request(fd, "SETUP", track, "Transport: RTP/AVP/TCP;unicast;interleaved=6-7\r\n") == (joins ? 461 : 200));
    assert(rtsp_request(fd, "PLAY", path, "") == 200);
    assert(rtsp_request(fd, "GET_PARAMETER", path, "") == 200);
}

static void expect_view_other_unit(void) {
    struct c300x_video_status s;
    int fd = rtsp_open();
    assert(rtsp_request(fd, "DESCRIBE", "/outdoor-units/21/video", "") == 453);
    assert(strstr(rtsp_response, "\r\nX-C300X-Refusal: view_other_unit\r\n"));
    close(fd);
    status(&s);
    assert(!strcmp(s.last_rtsp_reject_reason, "view_other_unit"));
}

static void expect_unit_clients(int unit, int all) {
    struct c300x_video_status s;
    status(&s);
    assert(s.unit_view_clients == unit && s.clients == all);
}

/* A unit's fixed view runs; the station path of the same unit and a second
 * consumer of the unit's own path join it: one INVITE, all get its video and
 * their own continuous audio, and the joined clients end with the view.
 * Another unit is refused meanwhile. */
static void scoped_join_fixed(void) {
    const char *unit = "/outdoor-units/20/video";
    unsigned char byte;
    bus("*8*66*21##");
    wait_event("door.opened", 1, NULL, 0);
    atomic_store(&station_busy, 0);
    int owner = rtsp_open();
    join_play(owner, unit, false);
    expect_log("I20");
    int station = rtsp_open();
    join_play(station, "/doorbell", true);
    int second = rtsp_open();
    join_play(second, unit, true);
    assert(atomic_load(&ondemand_invites) == 1);
    expect_unit_clients(2, 3);
    int all[] = {owner, station, second};
    expect_audio_run(all, 3, 0x60, 4);
    /* The frame after the dialog's first one: a keyframe the joined clients
     * start with. */
    send_video_payload(atomic_load(&scoped_port), 98, 2, (const unsigned char[]){0x65, 0x21}, 2, false);
    expect_video(owner, 0x21);
    expect_video(station, 0x21);
    expect_video(second, 0x21);
    /* The default unit's fixed view: a station-path start joins it. */
    expect_view("{\"source\":\"/outdoor-units/20/video\",\"fixed\":true,\"station_joins\":true}");
    /* Its start went out once: the clients that joined it started none. */
    expect_view_event(1, "{\"source\":\"/outdoor-units/20/video\",\"fixed\":true,\"station_joins\":true}");
    expect_view_other_unit();
    close(owner);
    wait_byes(1);
    assert(recv(station, &byte, 1, 0) == 0);
    assert(recv(second, &byte, 1, 0) == 0);
    close(station);
    close(second);
    wait_clients(0);
    expect_view("null");
    expect_view_event(2, "null");
    assert(count_events("video.view_changed") == 2);
}

/* Deliver only the SIP copy when two audio sources send the same frames. */
static void scoped_station_audio_once(void) {
    atomic_store(&station_busy, 0);
    assert(c300x_video_activate(runtime->video, 1, NULL));
    int fd = rtsp_open();
    join_play(fd, "/doorbell", false);
    int dialog = atomic_load(&ondemand_audio_port), relay = atomic_load(&relay_audio_port);
    assert(dialog && relay);
    const unsigned char ssrcs[2][4] = {{0xd1, 0xa1, 0x06, 0x0d}, {0xe1, 0xa1, 0x06, 0x0e}};
    const int ports[2] = {dialog, relay};
    enum { FRAMES = 25, RELAY_FIRST = 5 };
    for (int k = 0; k < FRAMES; ++k) {
        unsigned char packet[12 + 40] = {0x80, 0, 0x10, (unsigned char)k, 0, 0, (unsigned char)(k * 40 >> 8), (unsigned char)(k * 40)};
        memset(packet + 12, 0x30 + k, 40);
        for (int copy = 1; copy >= 0; --copy) {
            if (copy == 0 && k < RELAY_FIRST) continue;
            memcpy(packet + 8, ssrcs[copy], 4);
            struct sockaddr_in to = {.sin_family = AF_INET, .sin_port = htons((uint16_t)ports[copy]),
                                     .sin_addr.s_addr = htonl(INADDR_LOOPBACK)};
            int out = socket(AF_INET, SOCK_DGRAM, 0);
            assert(sendto(out, packet, sizeof(packet), 0, (struct sockaddr *)&to, sizeof(to)) == (ssize_t)sizeof(packet));
            close(out);
        }
        usleep(20000);
    }
    uint16_t seq = 0;
    uint32_t ts = 0;
    for (int k = RELAY_FIRST; k < FRAMES; ++k) {
        unsigned char frame[4 + 12 + 40];
        assert(recv(fd, frame, sizeof(frame), MSG_WAITALL) == sizeof(frame));
        assert(frame[0] == '$' && frame[1] == 0 && frame[3] == 12 + 40 && (frame[5] & 0x7f) == 0);
        if (frame[16] != 0x30 + k || memcmp(frame + 12, ssrcs[0], 4)) {
            fprintf(stderr, "frame %d: payload %02x ssrc %02x%02x%02x%02x\n", k, frame[16], frame[12], frame[13], frame[14], frame[15]);
            abort();
        }
        uint16_t number = (uint16_t)(frame[6] << 8 | frame[7]);
        uint32_t stamp = rtp_timestamp(frame + 4);
        if (k > RELAY_FIRST) assert(number == (uint16_t)(seq + 1) && stamp == ts + 40);
        seq = number;
        ts = stamp;
    }
    struct pollfd more = {.fd = fd, .events = POLLIN};
    assert(poll(&more, 1, 300) == 0);
    close(fd);
    wait_byes(1);
}

/* A direct pull as ffmpeg makes it without -rtsp_transport (HomeKit): every
 * track in SDP order, the first asked for UDP and, refused, again over TCP on
 * the same connection; returns the PLAY status, -1 when the agent closed. */
static int direct_pull(int fd, const char *path) {
    char track[128];
    if (rtsp_request(fd, "OPTIONS", path, "") != 200) return -1;
    int code = rtsp_request(fd, "DESCRIBE", path, "Accept: application/sdp\r\n");
    if (code != 200) return code;
    int tracks = strstr(rtsp_response, "a=control:streamid=2") ? 3 : 2;
    snprintf(track, sizeof(track), "%s/streamid=0", path);
    if (rtsp_request(fd, "SETUP", track, "Transport: RTP/AVP/UDP;unicast;client_port=13452-13453\r\n") != 461) return -1;
    for (int i = 0; i < tracks; ++i) {
        char transport[96];
        snprintf(track, sizeof(track), "%s/streamid=%d", path, i);
        snprintf(transport, sizeof(transport), "Transport: RTP/AVP/TCP;unicast;interleaved=%d-%d\r\n", 2*i, 2*i+1);
        if (rtsp_request(fd, "SETUP", track, transport) != 200) return -1;
    }
    char aggregate[128];
    snprintf(aggregate, sizeof(aggregate), "%s/", path);
    if ((code = rtsp_request(fd, "PLAY", aggregate, "Range: npt=0.000-\r\n")) == 200)
        assert(rtsp_request(fd, "GET_PARAMETER", aggregate, "") == 200);
    return code;
}

static void expect_video_on(int fd, int channel, unsigned char value) {
    unsigned char frame[18];
    assert(recv(fd, frame, sizeof(frame), MSG_WAITALL) == sizeof(frame));
    assert(frame[0] == '$' && frame[1] == channel && frame[3] == 14 && frame[5] == (0x80|96) && frame[17] == value);
}

/* An app that opens a unit's stream directly starts that unit's view with
 * its PLAY, not before; a ring ends it, and a pull meanwhile does not
 * disturb the ring. */
static void scoped_direct_pull(void) {
    const char *unit = "/outdoor-units/21/video";
    unsigned char byte;
    bus("*8*66*21##");
    wait_event("door.opened", 1, NULL, 0);
    atomic_store(&station_busy, 0);
    int fd = rtsp_open();
    assert(rtsp_request(fd, "OPTIONS", unit, "") == 200);
    assert(rtsp_request(fd, "DESCRIBE", unit, "") == 200);
    close(fd);
    wait_clients(0);
    assert(!atomic_load(&ondemand_invites));
    fd = rtsp_open();
    assert(direct_pull(fd, unit) == 200);
    assert(atomic_load(&ondemand_invites) == 1);
    expect_log("I21");
    expect_view("{\"source\":\"/outdoor-units/21/video\",\"fixed\":true,\"station_joins\":false}");
    send_video(atomic_load(&scoped_port), 98, 0x21);
    expect_video_on(fd, 2, 0x21);
    bus("*8*1#1#4#20*11##");
    station_send("INVITE", 1, station_sdp);
    wait_ring_code(183, 1);
    wait_byes(1);
    assert(recv(fd, &byte, 1, 0) == 0);
    close(fd);
    wait_clients(0);
    fd = rtsp_open();
    assert(direct_pull(fd, unit) != 200);
    close(fd);
    assert(atomic_load(&ondemand_invites) == 1 && ring_code_seen(200) == 0);
    station_send("BYE", 2, NULL);
}

/* A direct pull keeps the one view: another unit's is refused and runs on,
 * the running unit's is joined. */
static void scoped_direct_pull_other(void) {
    const char *unit = "/outdoor-units/20/video";
    bus("*8*66*21##");
    wait_event("door.opened", 1, NULL, 0);
    atomic_store(&station_busy, 0);
    int owner = rtsp_open();
    join_play(owner, unit, false);
    int other = rtsp_open();
    assert(direct_pull(other, "/outdoor-units/21/video") == 453);
    close(other);
    int joined = rtsp_open();
    assert(direct_pull(joined, unit) == 200);
    assert(atomic_load(&ondemand_invites) == 1);
    expect_view("{\"source\":\"/outdoor-units/20/video\",\"fixed\":true,\"station_joins\":true}");
    send_video_payload(atomic_load(&scoped_port), 98, 2, (const unsigned char[]){0x65, 0x21}, 2, false);
    expect_video(owner, 0x21);
    expect_video_on(joined, 2, 0x21);
    close(owner);
    wait_byes(1);
    close(joined);
    wait_clients(0);
}

/* The station ends a fixed view (its 30 s limit) with a BYE: the view's end
 * goes out as when its owner leaves. */
static void scoped_view_bye(void) {
    const char *unit = "/outdoor-units/21/video";
    unsigned char byte;
    bus("*8*66*21##");
    wait_event("door.opened", 1, NULL, 0);
    atomic_store(&station_busy, 0);
    int owner = rtsp_open();
    join_play(owner, unit, false);
    expect_view_event(1, "{\"source\":\"/outdoor-units/21/video\",\"fixed\":true,\"station_joins\":false}");
    assert(c300x_media_sip_send_all(atomic_load(&scoped_sip_fd), scoped_peer_bye, strlen(scoped_peer_bye)) > 0);
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    while (!atomic_load(&scoped_bye_ack)) {
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(1000);
    }
    assert(recv(owner, &byte, 1, 0) == 0);
    close(owner);
    wait_clients(0);
    expect_view_event(2, "null");
    expect_view("null");
    assert(count_events("video.view_changed") == 2);
}

/* The guard holds back what would dial the address that did not answer by
 * the station path, also the default unit named explicitly; a fixed path
 * asks the station itself. */
static void scoped_station_wait(void) {
    char data[4096];
    struct c300x_video_status current;
    int closed = 0;
    bus("*8*66*21##");
    wait_event("door.opened", 1, NULL, 0);
    atomic_store(&station_busy, 0);
    atomic_store(&only_unit, 21);
    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 500);
    close(fd);
    wait_disconnects(++closed);
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{\"unit\":\"20\"}", data, sizeof(data)) == 503);
    assert(strstr(data, "\"last_error\":\"view_unit_retry_wait\""));
    assert(atomic_load(&ondemand_invites) == 1);
    const char *unit = "/outdoor-units/20/video";
    fd = scoped_open(unit);
    assert(rtsp_request(fd, "PLAY", unit, "") == 503);
    status(&current);
    assert(strcmp(current.last_rtsp_reject_reason, "scoped_sip_answer_481") == 0);
    assert(atomic_load(&ondemand_invites) == 2);
    close(fd);
    wait_disconnects(++closed);
    int owner = rtsp_open();
    join_play(owner, "/outdoor-units/21/video", false);
    assert(atomic_load(&ondemand_invites) == 3);
    close(owner);
    wait_disconnects(++closed);
}

/* The cause of a failed start stays readable: a unit's view that starts
 * afterwards clears the video's error code, not the station path's record;
 * each path's record ends with a start of its own that succeeds. */
static void scoped_start_failure_kept(void) {
    int closed = 0;
    struct c300x_video_status current;
    char json[C300X_VIEW_START_JSON_SIZE];
    bus("*8*66*21##");
    wait_event("door.opened", 1, NULL, 0);
    bus("*8*66*22##");
    wait_event("door.opened", 2, NULL, 0);
    atomic_store(&station_busy, 0);
    atomic_store(&only_unit, 21);
    assert(c300x_view_start_json(runtime->config, json, sizeof(json)));
    assert(!strcmp(json, "\"station_dial\":\"20\",\"station_default\":\"20\",\"station_fallback\":null,"
                         "\"last_start_failure\":{\"station\":null,\"fixed\":null}"));

    int fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 500);
    close(fd);
    wait_disconnects(++closed);
    const char *unit = "/outdoor-units/21/video";
    fd = scoped_open(unit);
    assert(rtsp_request(fd, "PLAY", unit, "") == 200);
    status(&current);
    assert(current.last_error[0] == '\0');
    assert(c300x_view_start_json(runtime->config, json, sizeof(json)));
    assert(strstr(json, "\"station\":{\"code\":\"view_unit_no_answer:20\",\"at\":\"20"));
    assert(strstr(json, "Z\",\"address\":\"20\"},\"fixed\":null}"));
    close(fd);
    wait_disconnects(++closed);

    /* A fixed path's failure is its own record. */
    unit = "/outdoor-units/22/video";
    fd = scoped_open(unit);
    assert(rtsp_request(fd, "PLAY", unit, "") == 503);
    close(fd);
    wait_disconnects(++closed);
    assert(c300x_view_start_json(runtime->config, json, sizeof(json)));
    assert(strstr(json, "\"station\":{\"code\":\"view_unit_no_answer:20\""));
    assert(strstr(json, "\"fixed\":{\"code\":\"scoped_sip_answer_481\",\"at\":\"20"));
    assert(strstr(json, "Z\",\"address\":\"22\"}}"));

    /* The station path fell back to the unit that is there: its start
     * succeeds and ends its record, the status names what it dials. */
    assert(c300x_video_activate(runtime->video, 1, NULL));
    assert(c300x_view_start_json(runtime->config, json, sizeof(json)));
    assert(strstr(json, "\"station_dial\":\"21\",\"station_default\":\"20\",\"station_fallback\":\"21\",") == json);
    fd = rtsp_open();
    assert(rtsp_play(fd, "/doorbell") == 200);
    assert(c300x_view_start_json(runtime->config, json, sizeof(json)));
    assert(strstr(json, "\"station\":null,\"fixed\":{\"code\":\"scoped_sip_answer_481\""));
    c300x_video_stop(runtime->video);
    close(fd);
    wait_disconnects(++closed);
}

/* Home Assistant's station start names no unit. Beside a fixed view of the
 * station's own unit it joins it and only listens; beside another unit's or
 * a camera's it takes the view over, which ends it (BYE, its client closed),
 * and shows the station's unit with a backchannel. The status says which
 * before the start. */
static void scoped_station_start(int kind) {
    const char *path = kind == 1 ? "/cameras/tvcc_21_2/video"
        : kind == 2 ? "/outdoor-units/20/video" : "/outdoor-units/21/video";
    bool joins = kind == 2;
    char data[4096], view[160];
    unsigned char byte;
    bus("*8*66*21##");
    wait_event("door.opened", 1, NULL, 0);
    atomic_store(&station_busy, 0);
    int fixed = rtsp_open();
    join_play(fixed, path, false);
    expect_log(kind == 1 ? "I21#2T" : joins ? "I20" : "I21");
    snprintf(view, sizeof(view), "{\"source\":\"%s\",\"fixed\":true,\"station_joins\":%s}", path,
             joins ? "true" : "false");
    expect_view(view);
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{}", data, sizeof(data)) == 200);
    assert(!strstr(data, "\"view_taken_over\":true") == joins);
    /* The answer says what the station path's connection then does. */
    assert(!strstr(data, "\"view_joined\":true") == !joins);
    if (!joins) {
        wait_byes(1);
        assert(recv(fixed, &byte, 1, 0) == 0);
        close(fixed);
        wait_clients(0);
    }
    int station = rtsp_open();
    join_play(station, "/doorbell", joins);
    if (joins) {
        expect_unit_clients(1, 2);
        expect_log("I20");
        close(station);
        wait_clients(1);
        close(fixed);
        wait_byes(1);
    } else {
        wait_invites(2);
        expect_log(kind == 1 ? "I21#2T B G I20" : "I21 B G I20");
        expect_view("{\"source\":\"/outdoor-units/20/video\",\"fixed\":false,\"station_joins\":false}");
        close(station);
        wait_byes(2);
    }
    wait_clients(0);
    expect_view("null");
}

static void station_play(int fd, const char *path, bool audio) {
    char track[64];
    assert(rtsp_request(fd, "DESCRIBE", path, "Accept: application/sdp\r\n") == 200);
    if (audio) {
        snprintf(track, sizeof(track), "%s/streamid=0", path);
        assert(rtsp_request(fd, "SETUP", track, "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n") == 200);
    }
    snprintf(track, sizeof(track), "%s/streamid=1", path);
    assert(rtsp_request(fd, "SETUP", track, "Transport: RTP/AVP/TCP;unicast;interleaved=4-5\r\n") == 200);
    assert(rtsp_request(fd, "PLAY", path, "") == 200);
    assert(rtsp_request(fd, "GET_PARAMETER", path, "") == 200);
}

/* Home Assistant takes the station path's view of unit 20 over for unit 21:
 * it stops the view, which parks the station client, and opens 21's fixed
 * path. That path starts its own view and ends the parked client. */
static void scoped_takeover_parked(void) {
    unsigned char byte;
    bus("*8*66*21##");
    wait_event("door.opened", 1, NULL, 0);
    atomic_store(&station_busy, 0);
    int station = rtsp_open();
    station_play(station, "/doorbell", true);
    wait_invites(1);
    /* The station path's view and the fixed view each go out at start and end. */
    expect_view_event(1, "{\"source\":\"/outdoor-units/20/video\",\"fixed\":false,\"station_joins\":false}");
    c300x_video_stop(runtime->video);
    wait_byes(1);
    expect_view_event(2, "null");
    int fixed = rtsp_open();
    join_play(fixed, "/outdoor-units/21/video", false);
    expect_log("I20 B G I21");
    assert(recv(station, &byte, 1, 0) == 0);
    close(station);
    expect_unit_clients(1, 1);
    expect_view_event(3, "{\"source\":\"/outdoor-units/21/video\",\"fixed\":true,\"station_joins\":false}");
    close(fixed);
    wait_byes(2);
    wait_clients(0);
    expect_view_event(4, "null");
    assert(count_events("video.view_changed") == 4);
}

/* The station path's video-only view runs; the same unit's fixed path joins
 * it video-only. A connection the station cannot take says why. */
static void scoped_join_video_only(void) {
    const char *unit = "/outdoor-units/20/video";
    const unsigned char idr[] = {0x65, 0x31};
    bus("*8*66*21##");
    wait_event("door.opened", 1, NULL, 0);
    atomic_store(&station_busy, 0);
    int station = rtsp_open();
    assert(rtsp_request(station, "DESCRIBE", "/doorbell-video", "Accept: application/sdp\r\n") == 200);
    int other = rtsp_open();
    assert(rtsp_request(other, "DESCRIBE", "/outdoor-units/21/video", "") == 453);
    assert(strstr(rtsp_response, "\r\nX-C300X-Refusal: view_busy\r\n"));
    close(other);
    station_play(station, "/doorbell-video", false);
    wait_invites(1);
    expect_log("I20");
    int fixed = rtsp_open();
    assert(rtsp_request(fixed, "DESCRIBE", unit, "") == 200);
    assert(!strstr(rtsp_response, "m=audio") && strstr(rtsp_response, "\r\nm=video 0 RTP/AVP 96\r\n"));
    assert(rtsp_request(fixed, "SETUP", "/outdoor-units/20/video/streamid=1",
                        "Transport: RTP/AVP/TCP;unicast;interleaved=4-5\r\n") == 200);
    assert(rtsp_request(fixed, "PLAY", unit, "") == 200);
    assert(rtsp_request(fixed, "GET_PARAMETER", unit, "") == 200);
    assert(atomic_load(&ondemand_invites) == 1);
    expect_unit_clients(1, 2);
    send_rtp(atomic_load(&relay_video_port), 96, 1, idr, sizeof(idr), false, 'A');
    expect_video(station, 0x31);
    expect_video(fixed, 0x31);
    close(station);
    wait_clients(1);
    close(fixed);
    wait_byes(1);
    wait_clients(0);
    c300x_video_stop(runtime->video);
}

/* A view is known by its unit from its first moment: while its dialog is
 * still being set up, a connection for another unit is refused with the reason. */
static void scoped_join_starting(void) {
    char setup[256], answer[1024] = "";
    bus("*8*66*21##");
    wait_event("door.opened", 1, NULL, 0);
    atomic_store(&station_busy, 0);
    int station = rtsp_open();
    assert(rtsp_request(station, "DESCRIBE", "/doorbell", "Accept: application/sdp\r\n") == 200);
    assert(rtsp_request(station, "SETUP", "/doorbell/streamid=1", "Transport: RTP/AVP/TCP;unicast;interleaved=4-5\r\n") == 200);
    atomic_store(&hold_starting, 1);
    int length = snprintf(setup, sizeof(setup), "PLAY rtsp://127.0.0.1:%u/doorbell RTSP/1.0\r\nCSeq: 900\r\n\r\n",
                          rtsp_port);
    assert(c300x_media_sip_send_all(station, setup, (size_t)length) > 0);
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    while (atomic_load(&hold_starting) != 2) {
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(5000);
    }
    expect_view_other_unit();
    atomic_store(&hold_starting, 0);
    size_t used = 0;
    while (!strstr(answer, "\r\n\r\n")) {
        ssize_t n = recv(station, answer + used, sizeof(answer) - used - 1, 0);
        assert(n > 0);
        used += (size_t)n;
        answer[used] = '\0';
    }
    assert(!strncmp(answer, "RTSP/1.0 200", 12));
    wait_invites(1);
    close(station);
    wait_byes(1);
    wait_clients(0);
}

/* The station path's view runs; the same unit's fixed path joins it and
 * keeps it after the station client leaves. An explicit start of another
 * unit ends it, and says so. */
static void scoped_join_shared(void) {
    const char *unit = "/outdoor-units/20/video";
    const unsigned char idr[] = {0x65, 0x31};
    char data[4096];
    unsigned char byte;
    bus("*8*66*21##");
    wait_event("door.opened", 1, NULL, 0);
    atomic_store(&station_busy, 0);
    int station = rtsp_open();
    assert(rtsp_request(station, "DESCRIBE", "/doorbell", "Accept: application/sdp\r\n") == 200);
    assert(strstr(rtsp_response, "streamid=2"));
    assert(rtsp_request(station, "SETUP", "/doorbell/streamid=0", "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n") == 200);
    assert(rtsp_request(station, "SETUP", "/doorbell/streamid=1", "Transport: RTP/AVP/TCP;unicast;interleaved=4-5\r\n") == 200);
    assert(rtsp_request(station, "PLAY", "/doorbell", "") == 200);
    assert(rtsp_request(station, "GET_PARAMETER", "/doorbell", "") == 200);
    wait_invites(1);
    expect_log("I20");
    int fixed = rtsp_open();
    join_play(fixed, unit, true);
    assert(atomic_load(&ondemand_invites) == 1);
    expect_unit_clients(1, 2);
    int both[] = {station, fixed};
    expect_audio_run(both, 2, 0x60, 4);
    send_rtp(atomic_load(&relay_video_port), 96, 1, idr, sizeof(idr), false, 'A');
    expect_video(station, 0x31);
    expect_video(fixed, 0x31);
    expect_view("{\"source\":\"/outdoor-units/20/video\",\"fixed\":false,\"station_joins\":false}");
    expect_view_other_unit();
    close(station);
    wait_clients(1);
    expect_audio_run(&fixed, 1, 0x70, 2);
    assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{\"unit\":\"21\"}", data, sizeof(data)) == 200);
    assert(strstr(data, "\"view_taken_over\":true"));
    wait_byes(1);
    assert(recv(fixed, &byte, 1, 0) == 0);
    close(fixed);
    wait_clients(0);
    c300x_video_stop(runtime->video);
}

static void scoped_snapshot(bool tvcc) {
    const char *stream = tvcc ? "/cameras/tvcc_21_2/video" : "/outdoor-units/21/video";
    const char *other = "/api/v1/outdoor-units/20/video/snapshot";
    char route[128], data[4096];
    if (!tvcc) {
        bus("*8*66*21##");
        wait_event("door.opened", 1, NULL, 0);
    }
    snprintf(route, sizeof(route), "/api/v1%s/snapshot", stream);
    assert(calls_api("GET", route, "", data, sizeof(data)) == 409);
    assert(calls_api_with_auth("GET", route, "", data, sizeof(data), false) == 401);
    assert(calls_api("GET", "/api/v1/outdoor-units/99/video/snapshot", "", data, sizeof(data)) == 404);
    assert(!atomic_load(&ondemand_invites));
    atomic_store(&station_busy, 0);
    int fd = scoped_open(stream);
    assert(rtsp_request(fd, "PLAY", stream, "") == 200);
    assert(rtsp_request(fd, "GET_PARAMETER", stream, "") == 200);
    assert(calls_api("GET", route, "", data, sizeof(data)) == 409);
    /* A red 16x16 x264 frame; STAP-A carries its SPS, PPS and one IDR. */
    static const unsigned char packet[] = {
        0x78, 0,21, 0x67,0x42,0xc0,0x0a,0xda,0x7b,0x01,0x10,0,0,3,0,0x10,0,0,3,0,0x28,0xf1,0x22,0x6a,
        0,4, 0x68,0xce,0x0f,0xc8,
        0,19, 0x65,0x88,0x84,0x3a,0x11,0x8a,0,0x02,0x18,0xf1,0xc0,0,0x40,0xf6,0x38,0,0x08,0x79,0x60,
    };
    const int port = atomic_load(&scoped_port);
    if (real_srtp) {
        send_video_payload(port, 98, 2, packet, sizeof(packet), true);
        send_video(port, 98, 0x21);
        expect_video(fd, 0x21);
        assert(calls_api("GET", route, "", data, sizeof(data)) == 409);
    }
    send_video_payload(port, 98, 2, packet, sizeof(packet), false);
    unsigned char frame[16 + sizeof(packet)];
    assert(recv(fd, frame, sizeof(frame), MSG_WAITALL) == sizeof(frame));
    assert(frame[0] == '$' && frame[1] == 4);
    assert(calls_api("GET", route, "", data, sizeof(data)) == 200);
    assert(strstr(data, "Content-Type: video/h264\r\n") && strstr(data, "\r\nCache-Control: no-store\r\n"));
    const char *gen = strstr(data, "\r\nX-C300X-Video-Generation: ");
    unsigned long generation = 0;
    assert(gen && sscanf(gen, "\r\nX-C300X-Video-Generation: %lu", &generation) == 1 && generation);
    const char *bytes = strstr(data, "\r\n\r\n");
    assert(bytes && !memcmp(bytes + 4, "\0\0\0\1\x67", 5));
    FILE *still = fopen("snapshot.h264", "wb");
    assert(still && fwrite(bytes + 4, 1, 21 + 4 + 19 + 12, still) == 21 + 4 + 19 + 12);
    fclose(still);
    assert(calls_api_with_auth("GET", route, "", data, sizeof(data), false) == 401);
    assert(calls_api("GET", other, "", data, sizeof(data)) == 409);
    if (tvcc) {
        bus("*8*1#1#4#20*11##");
        wait_event("doorbell.pressed", 1, NULL, 0);
    } else {
        close(fd);
        fd = -1;
    }
    wait_byes(1);
    wait_first_disconnect();
    assert(calls_api("GET", route, "", data, sizeof(data)) == 409);
    if (!tvcc) {
        fd = scoped_open(stream);
        assert(rtsp_request(fd, "PLAY", stream, "") == 200);
        assert(rtsp_request(fd, "GET_PARAMETER", stream, "") == 200);
        assert(calls_api("GET", route, "", data, sizeof(data)) == 409);
        send_video_payload(atomic_load(&scoped_port), 98, 2, packet, sizeof(packet), false);
        assert(recv(fd, frame, sizeof(frame), MSG_WAITALL) == sizeof(frame));
        assert(calls_api("GET", route, "", data, sizeof(data)) == 200);
        gen = strstr(data, "\r\nX-C300X-Video-Generation: ");
        unsigned long fresh = 0;
        assert(gen && sscanf(gen, "\r\nX-C300X-Video-Generation: %lu", &fresh) == 1
            && fresh && fresh != generation);
        close(fd);
        fd = -1;
        wait_byes(2);
    }
    if (fd >= 0) close(fd);
}

static void scoped_default_route(const char *test) {
    const bool other = !strcmp(test, "scoped_other_qualified");
    const char *path = other ? "/outdoor-units/21_3/video" : "/outdoor-units/20/video";
    atomic_store(&default_address_test, true);
    atomic_store(&station_busy, 0);
    char data[4096];
    assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
    const char *item = strstr(data, "\"id\":\"20\",\"where\":\"20#2\"");
    assert(item);
    const char *flag = strstr(item, "\"unit_stream_supported\":");
    assert(flag && flag < strchr(item, '}'));
    if (strstr(test, "_deny_")) {
        assert(!strncmp(strchr(flag, ':') + 1, "false", 5));
        int fd = rtsp_open();
        assert(rtsp_request(fd, "DESCRIBE", path, "") == 404);
        close(fd);
        return;
    }
    assert(!strncmp(strchr(flag, ':') + 1, "true", 4));
    int fd = scoped_open(path);
    if (!strcmp(test, "scoped_default_changed")) {
        assert(!rename("changed.xml", "doors.xml"));
        assert(rtsp_request(fd, "PLAY", path, "") == 404);
    } else {
        assert(rtsp_request(fd, "PLAY", path, "") == 200);
        assert(rtsp_request(fd, "GET_PARAMETER", path, "") == 200);
        expect_log(other ? "I21#3" : "I20");
        bus(other ? "*8*1#5#4#21#3*11##" : "*8*1#5#4#20*11##");
        wait_event("call.view_started", 1, NULL, 0);
        int port = atomic_load(&scoped_port);
        send_video(port, 98, 0xee); /* Must still reject the wrong key on this dialog. */
        send_video(port, 98, 0x20);
        expect_video(fd, 0x20);
        if (!strcmp(test, "scoped_default_station_joins")) {
            /* The default unit's archive address is 20#2 and its fixed path
             * dials 20, as the station path (video.sipDevaddr 20) does: the
             * same view, which a station start joins. */
            expect_view("{\"source\":\"/outdoor-units/20/video\",\"fixed\":true,\"station_joins\":true}");
            assert(calls_api("POST", "/api/v1/video/doorbell/actions/activate", "{}", data, sizeof(data)) == 200);
            assert(!strstr(data, "view_taken_over") && strstr(data, "\"view_joined\":true"));
            int station = rtsp_open();
            join_play(station, "/doorbell", true);
            assert(!atomic_load(&station_byes) && atomic_load(&ondemand_invites) == 1);
            expect_log("I20");
            close(station);
            close(fd);
            wait_byes(1);
            return;
        }
        bus("*8*1#5#4#20#4*11##");
        wait_byes(1);
        char byte;
        assert(recv(fd, &byte, 1, 0) == 0);
    }
    close(fd);
}

static void scoped_archive_evidence(const char *test) {
    bool conf = strstr(test, "_conf_") != NULL;
    const char *stream = conf ? "/outdoor-units/21/video" : "/outdoor-units/21_3/video";
    const char *snapshot = conf ? "/api/v1/outdoor-units/21/video/snapshot" : "/api/v1/outdoor-units/21_3/video/snapshot";
    char data[4096];
    int fd;
    if (!strcmp(test, "scoped_archive_changed")) {
        fd = scoped_open(stream);
        assert(rename("changed.xml", "doors.xml") == 0);
        assert(rtsp_request(fd, "PLAY", stream, "") == 404);
    } else if (!strcmp(test, "scoped_archive_learned") || !strcmp(test, "scoped_archive_conf_real")) {
        fd = scoped_open(stream);
        assert(calls_api_with_auth("GET", snapshot, "", data, sizeof(data), true) == 409);
    } else {
        fd = rtsp_open();
        assert(rtsp_request(fd, "DESCRIBE", stream, "") == 404);
        assert(calls_api_with_auth("GET", snapshot, "", data, sizeof(data), true) == 404);
    }
    close(fd);
    assert(!atomic_load(&ondemand_invites));
}

#include "ring_replay_talk_pace.h"
#include "ring_replay_preview_audio.h"
#include "ring_replay_negotiation.h"

int main(int argc, char **argv) {
    bool talk_pace = !strncmp(argv[1], "talk_pace_", 10);
    assert(argc == (talk_pace ? 7 : 2));
    if (talk_pace && !strcmp(argv[6], "speex")) device_pcmu = 0;
    if (!strcmp(argv[1], "ring_preview_silence_speex")) device_pcmu = 0;
    if (!strncmp(argv[1], "scoped_", 7)) real_srtp = getenv("C300X_TEST_LIBSRTP1");
    if (strcmp(argv[1], "lost_first_register") == 0) atomic_store(&lose_ring_register, 1);
    if (strcmp(argv[1], "ring_leg_idle") == 0) {
        clock_stands();
        atomic_store(&idle_budget_ms, IDLE_SECONDS * 1000LL);
    }
    alarm(60);
    signal(SIGPIPE, SIG_IGN);
    static struct c300x_config config;
    c300x_default_config(&config);
    if (!strcmp(argv[1], "scoped_default_deny_override")) strcpy(config.video_sip_devaddr, "22");
    config.video_enabled = 1;
    /* The identity is a 1.7.19 station, whose views default to High; only the
     * High cases keep their view on High. */
    config.video_av_high_resolution = !strcmp(argv[1], "unit_view_high") || !strcmp(argv[1], "live_quality_kept");
    config.video_av_ring_high_resolution = !strcmp(argv[1], "sip_high_ring") || !strcmp(argv[1], "unit_view_low")
        || !strcmp(argv[1], "unit_view_high");
    /* ring_low_flip_on starts Low and switches to High mid-ring. */
    if (!strncmp(argv[1], "scoped_", 7) || talk_pace || !strcmp(argv[1], "ring_audio_unit")
        || !strcmp(argv[1], "audio_unit_other_indoor") || !strncmp(argv[1], "ring_audio_invite", 17)
        || !strcmp(argv[1], "ring_video_invite") || !strcmp(argv[1], "ignored_caller_units"))
        snprintf(config.config_path, sizeof(config.config_path), "./agent.json");
    if (!strncmp(argv[1], "scoped_snapshot_", 16) || !strncmp(argv[1], "scoped_archive_", 15)
        || !strcmp(argv[1], "sip_high_ring") || !strcmp(argv[1], "unit_view_low") || !strcmp(argv[1], "ring_low_flip_on")
        || !strcmp(argv[1], "unit_view_high"))
        strcpy(config.api_token, "snapshot-test");
    config.video_rtsp_username[0] = config.video_rtsp_password[0] = '\0';
    if (!strcmp(argv[1], "scoped_auth")) {
        strcpy(config.video_rtsp_username, "user");
        strcpy(config.video_rtsp_password, "pass");
    }
    snprintf(config.video_sip_domain, sizeof(config.video_sip_domain), "test.local");
    snprintf(config.video_sip_local_ip, sizeof(config.video_sip_local_ip), "127.0.0.1");
    config.video_sip_use_tcp = 1;

    sip_listen_fd = socket(AF_INET, SOCK_STREAM, 0);
    struct sockaddr_in loopback = {.sin_family = AF_INET};
    loopback.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    assert(__real_bind(sip_listen_fd, (struct sockaddr *)&loopback, sizeof(loopback)) == 0);
    assert(listen(sip_listen_fd, 16) == 0);
    config.video_sip_local_port = bound_port(sip_listen_fd);
    pthread_t station;
    assert(pthread_create(&station, NULL, station_accept, NULL) == 0);

    /* A closed probe frees its port for any process on the host until the
     * agent's RTSP listener binds it. Kept bound but not listening, with
     * SO_REUSEADDR like that listener, the port stays out of every other
     * bind and connect and the listener can still take it. */
    int probe = socket(AF_INET, SOCK_STREAM, 0), reuse = 1;
    assert(setsockopt(probe, SOL_SOCKET, SO_REUSEADDR, &reuse, sizeof(reuse)) == 0);
    assert(__real_bind(probe, (struct sockaddr *)&loopback, sizeof(loopback)) == 0);
    rtsp_port = bound_port(probe);
    config.video_rtsp_port = rtsp_port;

    udp_fd = socket(AF_INET, SOCK_DGRAM, 0);
    assert(__real_bind(udp_fd, (struct sockaddr *)&loopback, sizeof(loopback)) == 0);
    udp_port = bound_port(udp_fd);

    runtime = calloc(1, sizeof(*runtime));
    assert(runtime != NULL);
    runtime->config = &config;
    c300x_call_hub_init(&runtime->calls, &config, dispatch_call_event, runtime);
    c300x_call_hub_bind(&runtime->calls, &runtime->video, &runtime->video_control);
    /* No request worker: the media operations of API requests run in place. */
    runtime->video_control.worker.armed_fd = -1;
    runtime->video_control.worker.owner_fd = C300X_REQUEST_WORKER_FREE;
    runtime->video = c300x_video_create(&config, NULL, 0);
    assert(runtime->video != NULL);
    c300x_video_set_event_callback(runtime->video, dispatch_video_event, runtime);
    c300x_video_set_ring_receiver_enabled(runtime->video, 1);
    /* The fake station knows the ring leg when the REGISTER arrives; the
     * agent is registered once it has read the 200 OK. A ring in between
     * finds no ring receiver and reports no video, as on a station whose
     * agent is still starting. */
    long long deadline = __real_c300x_monotonic_ms() + RING_REGISTERED_WAIT_MS;
    struct c300x_video_status ready;
    for (;;) {
        status(&ready);
        if (atomic_load(&ring_fd) >= 0 && ready.ring_registered) break;
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(10000);
    }
    route_gate_replay = !strcmp(argv[1], "smartphone_ring_route");
    if (route_gate_replay) remember_smartphone_forwarding_mode(runtime, 1, NULL);
    pthread_t loop;
    assert(pthread_create(&loop, NULL, agent_loop, NULL) == 0);

    if (route_gate_replay) smartphone_ring_route();
    else if (!strcmp(argv[1], "ring_receiver_unregister")) {
        c300x_video_set_ring_receiver_enabled(runtime->video, 0);
        wait_receiver(0);
        assert(atomic_load(&ring_unregisters) == 1);
    }
    else if (strcmp(argv[1], "display_answer") == 0) display_answer(false);
    else if (strcmp(argv[1], "display_answer_end_lost") == 0) display_answer(true);
    else if (strcmp(argv[1], "unanswered") == 0) unanswered();
    else if (strcmp(argv[1], "display_other_mid_ring") == 0) display_other_mid_ring();
    else if (strcmp(argv[1], "caller_changes_mid_press") == 0) caller_changes_mid_press();
    else if (strcmp(argv[1], "lost_first_register") == 0) lost_first_register();
    else if (strcmp(argv[1], "ring_leg_idle") == 0) ring_leg_idle();
    else if (strcmp(argv[1], "ha_answer") == 0) ha_answer();
    else if (strcmp(argv[1], "ha_answered_call_kept") == 0) ha_answered_call_kept();
    else if (strcmp(argv[1], "two_units") == 0) two_units(false);
    else if (strcmp(argv[1], "ring_preview_exact") == 0) two_units(true);
    else if (strcmp(argv[1], "ring_preview_teardown_after_cancel") == 0) ring_preview_teardown_after_cancel();
    else if (strcmp(argv[1], "unit_view_low") == 0) unit_view_low();
    else if (strcmp(argv[1], "unit_view_high") == 0) unit_view_high();
    else if (strcmp(argv[1], "sip_high_ring") == 0) sip_high_ring();
    else if (strcmp(argv[1], "ring_low_flip_on") == 0) ring_low_flip_on();
    else if (strcmp(argv[1], "lifecycle_unanswered") == 0) lifecycle_unanswered();
    else if (strcmp(argv[1], "lifecycle_ha_answer_ha_hangup") == 0) lifecycle_ha_answer_ha_hangup();
    else if (strcmp(argv[1], "ring_answer_three_rtsp_clients") == 0) ring_answer_three_rtsp_clients();
    else if (strcmp(argv[1], "ring_answer_takes_the_entrance_preview_place") == 0)
        ring_answer_takes_the_entrance_preview_place();
    else if (strcmp(argv[1], "lifecycle_station_answer_station_hangup") == 0) lifecycle_station_answer_station_hangup();
    else if (strcmp(argv[1], "lifecycle_ha_answer_station_hangup") == 0) lifecycle_ha_answer_station_hangup();
    else if (strcmp(argv[1], "lifecycle_ondemand_view") == 0) lifecycle_ondemand_view();
    else if (strcmp(argv[1], "live_quality_kept") == 0) live_quality_kept();
    else if (strcmp(argv[1], "ondemand_units") == 0) ondemand_units();
    else if (strcmp(argv[1], "door_contacts") == 0) door_contacts();
    else if (strcmp(argv[1], "ignored_caller_units") == 0) ignored_caller_units();
    else if (strcmp(argv[1], "intercom_calls") == 0) intercom_calls();
    else if (strcmp(argv[1], "audio_unit_frames") == 0) audio_unit_frames();
    else if (strcmp(argv[1], "unit_switch_during_play") == 0) unit_switch_during_play();
    else if (strcmp(argv[1], "unviewable_unit_during_view") == 0) unviewable_unit_during_view();
    else if (strcmp(argv[1], "refused_answer_then_station") == 0) refused_answer_then_station();
    else if (strcmp(argv[1], "display_answer_without_preview") == 0) display_answer_without_preview();
    else if (strcmp(argv[1], "app_answer_end_frame_first") == 0) app_answer_end_frame_first();
    else if (strcmp(argv[1], "display_answer_end_lost_call") == 0) display_answer_end_lost_call();
    else if (strcmp(argv[1], "answer_before_caller") == 0) answer_before_caller();
    else if (strcmp(argv[1], "abandoned_answer_then_station") == 0) abandoned_answer_then_station();
    else if (strcmp(argv[1], "view_is_current") == 0) view_is_current();
    else if (strcmp(argv[1], "call_id_lengths") == 0) call_id_lengths();
    else if (strcmp(argv[1], "named_camera") == 0) named_camera();
    else if (strcmp(argv[1], "scoped_unknown") == 0) scoped_unknown();
    else if (strcmp(argv[1], "scoped_auth") == 0) scoped_auth();
    else if (strcmp(argv[1], "scoped_ring_talkback") == 0) scoped_ring_talkback("/cameras/tvcc_21_2/video");
    else if (strcmp(argv[1], "scoped_ring_talkback_unit") == 0) scoped_ring_talkback("/outdoor-units/20/video");
    else if (strcmp(argv[1], "scoped_ring_register") == 0) scoped_ring_preemption(false);
    else if (strcmp(argv[1], "scoped_ring_admit") == 0) scoped_ring_preemption(true);
    else if (strcmp(argv[1], "scoped_disappears") == 0) scoped_disappears();
    else if (strcmp(argv[1], "scoped_bad_audio_suite") == 0) scoped_reject_answer(BAD_AUDIO_SUITE);
    else if (strcmp(argv[1], "scoped_bad_video_suite") == 0) scoped_reject_answer(BAD_VIDEO_SUITE);
    else if (strcmp(argv[1], "scoped_bad_video_tag") == 0) scoped_reject_answer(BAD_VIDEO_TAG);
    else if (strcmp(argv[1], "scoped_bad_video_key") == 0) scoped_reject_answer(BAD_VIDEO_KEY);
    else if (!strncmp(argv[1], "scoped_module_", 14)) module_view(argv[1]);
    else if (strcmp(argv[1], "generic_unusable_answer") == 0) generic_unusable_answer();
    else if (strcmp(argv[1], "scoped_gate") == 0) scoped_live(0);
    else if (strcmp(argv[1], "scoped_audio") == 0) scoped_audio();
    else if (!strncmp(argv[1], "scoped_neg_first_audio_", 23)) scoped_neg_first_audio(!strcmp(argv[1], "scoped_neg_first_audio_declined"));
    else if (!strcmp(argv[1], "scoped_neg_late_listener")) scoped_neg_late_listener();
    else if (!strcmp(argv[1], "scoped_neg_late_camera")) scoped_neg_late_camera();
    else if (!strcmp(argv[1], "ring_preview_neg_audio")) ring_preview_neg_audio();
    else if (strcmp(argv[1], "scoped_audio_unit") == 0) scoped_audio_unit();
    else if (strcmp(argv[1], "scoped_audio_unit_camera") == 0) scoped_audio_unit_camera();
    else if (strcmp(argv[1], "audio_unit_other_indoor") == 0) audio_unit_other_indoor();
    else if (strcmp(argv[1], "ring_audio_unit") == 0) ring_audio_unit();
    else if (!strncmp(argv[1], "ring_audio_invite", 17)) ring_audio_invite(argv[1] + 17);
    else if (strcmp(argv[1], "ring_video_invite") == 0) ring_video_invite();
    else if (strcmp(argv[1], "scoped_talk") == 0) scoped_talk();
    else if (strcmp(argv[1], "scoped_join_fixed") == 0) scoped_join_fixed();
    else if (strcmp(argv[1], "scoped_station_audio_once") == 0) scoped_station_audio_once();
    else if (strcmp(argv[1], "scoped_direct_pull") == 0) scoped_direct_pull();
    else if (strcmp(argv[1], "scoped_direct_pull_other") == 0) scoped_direct_pull_other();
    else if (strcmp(argv[1], "scoped_view_bye") == 0) scoped_view_bye();
    else if (strcmp(argv[1], "scoped_station_takes_unit") == 0) scoped_station_start(0);
    else if (strcmp(argv[1], "scoped_station_takes_camera") == 0) scoped_station_start(1);
    else if (strcmp(argv[1], "scoped_station_joins_default") == 0) scoped_station_start(2);
    else if (strcmp(argv[1], "scoped_join_shared") == 0) scoped_join_shared();
    else if (strcmp(argv[1], "scoped_takeover_parked") == 0) scoped_takeover_parked();
    else if (strcmp(argv[1], "scoped_join_video_only") == 0) scoped_join_video_only();
    else if (strcmp(argv[1], "scoped_join_starting") == 0) scoped_join_starting();
    else if (!strncmp(argv[1], "scoped_archive_", 15)) scoped_archive_evidence(argv[1]);
    else if (strcmp(argv[1], "scoped_snapshot_gate") == 0) scoped_snapshot(false);
    else if (strcmp(argv[1], "scoped_snapshot_tvcc") == 0) scoped_snapshot(true);
    else if (!strncmp(argv[1], "scoped_default_", 15) || !strcmp(argv[1], "scoped_other_qualified"))
        scoped_default_route(argv[1]);
    else if (strcmp(argv[1], "scoped_video_timeout") == 0 || strcmp(argv[1], "scoped_generation_revoked") == 0
        || strcmp(argv[1], "scoped_sip_register_403") == 0 || strcmp(argv[1], "scoped_sip_answer_486") == 0
        || strcmp(argv[1], "scoped_sip_answer_timeout") == 0 || strcmp(argv[1], "scoped_busy") == 0)
        scoped_failed_play(argv[1]);
    else if (strcmp(argv[1], "scoped_retry_after_refusal") == 0) scoped_retry_after_refusal();
    else if (strcmp(argv[1], "scoped_tvcc") == 0) scoped_live(1);
    else if (strcmp(argv[1], "scoped_vde") == 0) scoped_live(2);
    else if (strcmp(argv[1], "scoped_bus_switch") == 0) scoped_live(3);
    else if (strcmp(argv[1], "scoped_sip_change") == 0) scoped_live(4);
    else if (strcmp(argv[1], "camera_archive_reappears") == 0) camera_archive_reappears();
    else if (strcmp(argv[1], "pending_unit_video") == 0) pending_unit_video();
    else if (strcmp(argv[1], "pending_unit_repeat_press") == 0) pending_unit_repeat_press();
    else if (strcmp(argv[1], "view_during_bus_ring") == 0) view_during_bus_ring();
    else if (strcmp(argv[1], "agent_answer_is_ha") == 0) agent_answer_is_ha();
    else if (strcmp(argv[1], "capture_answer_checks_press") == 0) capture_answer_checks_press();
    else if (strcmp(argv[1], "capture_without_caller_frame") == 0) capture_without_caller_frame();
    else if (strcmp(argv[1], "scoped_after_unanswered_ring") == 0) scoped_after_ring(false);
    else if (strcmp(argv[1], "scoped_after_ring_preview_left") == 0) scoped_after_ring(true);
    else if (strcmp(argv[1], "ring_foreign_end") == 0) ring_foreign_end();
    else if (strcmp(argv[1], "home_no_audio_key") == 0) home_no_audio_key();
    else if (strcmp(argv[1], "scoped_after_home_call_station_hangup") == 0) {
        atomic_store(&foreign_home_end, true);
        scoped_after_home_call(true);
    }
    else if (strcmp(argv[1], "scoped_after_home_call_ha_hangup") == 0) scoped_after_home_call(false);
    else if (strcmp(argv[1], "own_ring_answer_is_ha") == 0) own_ring_answer_is_ha();
    else if (strcmp(argv[1], "display_view_hangup") == 0) display_view_hangup();
    else if (strcmp(argv[1], "display_answered_hangup") == 0) display_answered_hangup();
    else if (strcmp(argv[1], "bus_ring_hangup_during_view") == 0) bus_ring_hangup_during_view();
    else if (strcmp(argv[1], "view_state6_during_bus_ring") == 0) view_state6_during_bus_ring();
    else if (strcmp(argv[1], "view_close_keeps_ring") == 0) view_close_keeps_ring();
    else if (strcmp(argv[1], "view_bye_keeps_ring_preview") == 0) view_bye_keeps_ring_preview();
    else if (strcmp(argv[1], "view_bye_then_answered_ring") == 0) view_bye_then_answered_ring();
    else if (strcmp(argv[1], "view_left_unplayed") == 0) view_left_unplayed();
    else if (strcmp(argv[1], "view_close_keeps_ring_talkback") == 0) view_close_keeps_ring_talkback();
    else if (strcmp(argv[1], "view_left_ring_end") == 0) view_left_during_ring(STAYS);
    else if (strcmp(argv[1], "view_left_teardown") == 0) view_left_during_ring(TEARS_DOWN);
    else if (strcmp(argv[1], "view_left_during_ring") == 0) view_left_during_ring(LEFT_BEFORE);
    else if (strcmp(argv[1], "view_left_replaced") == 0) view_left_during_ring(REPLACED);
    else if (strcmp(argv[1], "display_view_end_keeps_ring") == 0) display_view_end_keeps_ring();
    else if (strcmp(argv[1], "unanswered_bus_ring_end_frame") == 0) unanswered_bus_ring_end_frame();
    else if (strcmp(argv[1], "boot_id_at_start") == 0) boot_id_at_start();
    else if (strcmp(argv[1], "station_unit_default_answers") == 0) station_unit_default_answers();
    else if (strcmp(argv[1], "station_unit_fallback") == 0) station_fallback(false);
    else if (strcmp(argv[1], "scoped_station_heard") == 0) station_fallback(true);
    else if (strcmp(argv[1], "station_unit_fallback_fails") == 0) station_unit_fallback_fails();
    else if (strcmp(argv[1], "station_unit_conf_default") == 0) station_unit_conf_default();
    else if (strcmp(argv[1], "station_unit_default_listed") == 0) station_default_known(false);
    else if (strcmp(argv[1], "station_unit_default_rang") == 0) station_default_known(true);
    else if (strcmp(argv[1], "scoped_station_ring_ends") == 0) station_unit_ring_ends_fallback();
    else if (strcmp(argv[1], "view_wait_ring") == 0) view_wait_ring();
    else if (strcmp(argv[1], "view_unit_no_answer") == 0) view_unit_no_answer();
    else if (strcmp(argv[1], "view_unit_retry_wait") == 0) view_unit_retry_wait();
    else if (strcmp(argv[1], "scoped_station_wait") == 0) scoped_station_wait();
    else if (strcmp(argv[1], "scoped_start_failure_kept") == 0) scoped_start_failure_kept();
    else if (strcmp(argv[1], "station_busy_bus_end") == 0) station_busy_case(true);
    else if (strcmp(argv[1], "station_busy_timeout") == 0) station_busy_case(false);
    else if (strcmp(argv[1], "station_freed_before_486") == 0) station_freed_during_start(true);
    else if (strcmp(argv[1], "station_freed_after_486") == 0) station_freed_during_start(false);
    else if (!strncmp(argv[1], "ring_preview_silence", 20)) ring_preview_silence();
    else if (strcmp(argv[1], "ring_preview_player") == 0) ring_preview_player();
    else if (strcmp(argv[1], "talk_pace_unit") == 0) talk_pace_unit(argv);
    else if (strcmp(argv[1], "talk_pace_ring") == 0) talk_pace_ring(argv);
    else if (strcmp(argv[1], "talk_pace_home") == 0) talk_pace_home(argv);
    else assert(!"unknown case");

    printf("ondemand_invites=%d\n", atomic_load(&ondemand_invites));
    atomic_store(&loop_stop, true);
    assert(pthread_join(loop, NULL) == 0);
    c300x_call_hub_close(&runtime->calls);
    c300x_video_destroy(runtime->video);
    c300x_recent_events_clear(&runtime->recent_events);
    free(runtime);
    return 0;
}
