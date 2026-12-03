/* A fixed view's door audio goes out only while the view is admitted: to
 * its own client, and (by the return value) to the clients that joined it.
 * The encode stub is the forced interleaving point: admission can end
 * between the check and the send, as a stop on another thread does. */
#include "../src/media_bridge_state.h"

#include "../src/media_audio.h"
#include "../src/media_gop_cache.h"
#include "../src/media_local_high.h"
#include "../src/media_rtsp_io.h"
#include "../src/media_scoped.h"
#include "../src/scoped_snapshot.h"
#include "../src/time_util.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

static media_bridge_t bridge;
static int encodes, sends;
static void (*during_encode)(void);

bool c300x_audio_out_send(struct c300x_audio_out *out, pthread_mutex_t *lock, const unsigned char *source_packet,
                          const unsigned char *payload, size_t payload_len, bool marker,
                          c300x_audio_out_send_fn send, void *context)
{
    (void)out; (void)lock; (void)source_packet; (void)marker;
    ++encodes;
    if (during_encode) during_encode();
    send(context, payload, payload_len);
    return true;
}

void c300x_rtsp_send_targets(const rtsp_send_target_t *targets, size_t count, const void *packet, size_t len)
{
    (void)packet; (void)len;
    for (size_t i = 0; i < count; ++i) close(targets[i].fd);
    sends += (int)count;
}

void c300x_rtsp_writer_retain(struct c300x_rtsp_writer *writer) { (void)writer; }
void c300x_video_bridge_rtp_packet(struct c300x_video *video) { (void)video; }
void c300x_media_gop_forward(enum c300x_media_gop_source source, const rtsp_send_target_t *targets, size_t count,
                             size_t direct, const unsigned char *packet, size_t len)
{
    (void)source; (void)targets; (void)count; (void)direct; (void)packet; (void)len;
}
void c300x_media_gop_reset(enum c300x_media_gop_source source) { (void)source; }
bool c300x_local_high_live_enabled(const struct c300x_config *config) { (void)config; return false; }
int c300x_local_high_read(struct c300x_local_high *high) { (void)high; return 0; }
long long c300x_monotonic_ms(void) { return 0; }
bool c300x_rtp_payload_offset(const unsigned char *packet, int len, size_t *offset)
{
    (void)packet; (void)len; *offset = 12; return true;
}
int c300x_scoped_talk_path(const char *path) { (void)path; return 1; }
void c300x_scoped_snapshot_feed(struct c300x_scoped_snapshot **cache, const unsigned char *rtp, size_t len,
                                size_t offset, long long now)
{
    (void)cache; (void)rtp; (void)len; (void)offset; (void)now;
}
unsigned char *c300x_scoped_snapshot_copy(const struct c300x_scoped_snapshot *cache, long long now, size_t *len)
{
    (void)cache; (void)now; (void)len; return NULL;
}
void c300x_scoped_snapshot_clear(struct c300x_scoped_snapshot **cache) { (void)cache; }

#define OWNER 5UL
#define GENERATION 7UL

/* A running fixed view with its own played client. */
static void view(void)
{
    int pair[2];
    for (size_t i = 0; i < C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS; ++i)
        if (bridge.rtsp_clients[i].fd > 0) close(bridge.rtsp_clients[i].fd);
    memset(&bridge, 0, sizeof(bridge));
    pthread_mutex_init(&bridge.mutex, NULL);
    for (size_t i = 0; i < C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS; ++i) bridge.rtsp_clients[i].fd = -1;
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, pair) == 0);
    close(pair[1]);
    rtsp_client_slot_t *s = &bridge.rtsp_clients[0];
    s->active = s->played = s->source_bound = s->scoped_audio = true;
    s->fd = pair[0];
    s->video_id = OWNER;
    bridge.scoped_owner = OWNER;
    bridge.media_generation = GENERATION;
    encodes = sends = 0;
    during_encode = NULL;
}

/* Whether the joined clients get the packet, and how often its own client got it. */
static bool packet(unsigned long owner, unsigned long generation)
{
    unsigned char rtp[12 + 160] = {0x80, 0};
    return scoped_audio_payload(&bridge, owner, generation, rtp, rtp + 12, 160, false);
}

static void stop(void)
{
    pthread_mutex_lock(&bridge.mutex);
    bridge.media_generation++;
    bridge.relay_stop = true;
    pthread_mutex_unlock(&bridge.mutex);
}

static void ring(void)
{
    pthread_mutex_lock(&bridge.mutex);
    bridge.ring_call_active = true;
    pthread_mutex_unlock(&bridge.mutex);
}

int main(void)
{
    view();
    assert(packet(OWNER, GENERATION) && encodes == 1 && sends == 1);

    /* A view that ended, or another one: nothing is encoded or sent. */
    view();
    assert(!packet(OWNER, GENERATION - 1) && !packet(OWNER + 1, GENERATION) && encodes == 0 && sends == 0);
    view();
    bridge.ring_call_active = true;
    assert(!packet(OWNER, GENERATION) && encodes == 0 && sends == 0);
    view();
    bridge.home_call_started = true;
    assert(!packet(OWNER, GENERATION) && encodes == 0 && sends == 0);

    /* Admission ends while the packet is encoded: its own client gets none,
     * and neither do the clients that joined the view. */
    view();
    during_encode = stop;
    assert(!packet(OWNER, GENERATION) && encodes == 1 && sends == 0);
    view();
    during_encode = ring;
    assert(!packet(OWNER, GENERATION) && encodes == 1 && sends == 0);

    close(bridge.rtsp_clients[0].fd);
    puts("scoped audio gate ok");
    return 0;
}
