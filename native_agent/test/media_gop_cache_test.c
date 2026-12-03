/* The keyframe group cache against a synthetic station stream: AUD, SPS, PPS
 * and a fragmented IDR, then P frames, 15 per second; and against the frame
 * sizes of recorded starts, with a picture and with noise. */
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/socket.h>
#include <time.h>

long long test_clock(void);
static void *test_malloc(size_t size);
#define c300x_monotonic_ms test_clock
#define malloc test_malloc
#include "../src/media_gop_cache.c"
#undef malloc
#undef c300x_monotonic_ms

static long long clock_ms = 1000000;
long long test_clock(void) { return clock_ms; }
static bool fail_malloc;
static void *test_malloc(size_t size) { return fail_malloc ? NULL : malloc(size); }

#define FRAG 1274
#define MAX_RX 2048

/* ---- station ---- */

struct station {
    uint32_t ssrc, ts;
    uint16_t seq;
};

struct client {
    int fd[2];
    struct c300x_rtsp_writer *writer;
    int slot;
    unsigned long id;
    bool joined;
};

static struct client clients[GOP_CLIENTS];
static enum c300x_media_gop_source feeding = C300X_MEDIA_GOP_ONDEMAND;

static void forward_raw(const unsigned char *packet, size_t len)
{
    rtsp_send_target_t targets[GOP_CLIENTS];
    size_t count = 0;
    for (int index = 0; index < (int)GOP_CLIENTS; index++) {
        struct client *client = &clients[index];
        if (!client->joined) continue;
        targets[count] = (rtsp_send_target_t){
            .fd = fcntl(client->fd[0], F_DUPFD_CLOEXEC, 0), .writer = client->writer,
            .transport_tcp = true, .channel = 2, .slot = client->slot, .video_id = client->id,
        };
        assert(targets[count].fd >= 0);
        c300x_rtsp_writer_retain(client->writer);
        count++;
    }
    c300x_media_gop_forward(feeding, targets, count, 0, packet, len);
    assert(gop.bytes <= C300X_MEDIA_GOP_CACHE_BYTES);
    assert(gop.count <= C300X_MEDIA_GOP_CACHE_PACKETS);
}

static void send_packet(struct station *station, const unsigned char *payload, size_t len, bool marker)
{
    unsigned char packet[1600];
    assert(len + 12 <= sizeof(packet));
    packet[0] = 0x80;
    packet[1] = (unsigned char)((marker ? 0x80 : 0) | 96);
    put16(packet + 2, station->seq++);
    put32(packet + 4, station->ts);
    put32(packet + 8, station->ssrc);
    memcpy(packet + 12, payload, len);
    forward_raw(packet, len + 12);
}

/* The station's parameter sets (firmware 1.7.19) for its three picture
 * sizes, with their macroblocks and frame spacing; and a 1920x1088 picture,
 * for which the keyframes of the cache's own cases are pictures, not noise. */
struct picture {
    unsigned char sps[9];
    unsigned mbs, ticks;
};
static const struct picture picture_400 = {{0x67, 0x42, 0x40, 0x1e, 0xa6, 0x81, 0x90, 0x96, 0x40}, 450, 9000};
static const struct picture picture_688 = {{0x67, 0x42, 0x40, 0x1e, 0xa6, 0x80, 0xac, 0x3d, 0x90}, 1290, 6000};
static const struct picture picture_960 = {{0x67, 0x42, 0x40, 0x1f, 0xa6, 0x80, 0xf0, 0x12, 0x64}, 2160, 3600};
static const struct picture picture_large = {{0x67, 0x42, 0x80, 0x28, 0xda, 0x01, 0xe0, 0x08, 0x99}, 8160, 6000};
static const struct picture *picture = &picture_large;
static const unsigned char unreadable_sps[2] = {0x67, 0x91};
static bool readable_sps = true, markers = true;

/* A frame: AUD, for an IDR also SPS and PPS, then a slice of that many bytes
 * in FU-A parts. Returns the number of parts. */
static int send_sized(struct station *station, bool idr, size_t bytes)
{
    unsigned char aud[2] = {0x09, 0xf0};
    unsigned char pps[4] = {0x68, 0xce, 0x3c, 0x80};
    unsigned char part[2 + FRAG];
    int fragments = bytes <= 1 ? 1 : (int)((bytes - 1 + FRAG - 1) / FRAG);
    size_t left = bytes <= 1 ? 1 : bytes - 1;
    send_packet(station, aud, sizeof(aud), false);
    if (idr) {
        if (readable_sps) send_packet(station, picture->sps, sizeof(picture->sps), false);
        else send_packet(station, unreadable_sps, sizeof(unreadable_sps), false);
        send_packet(station, pps, sizeof(pps), false);
    }
    for (int index = 0; index < fragments; index++) {
        size_t size = left < FRAG ? left : FRAG;
        part[0] = 0x7c;
        part[1] = (unsigned char)((idr ? 5 : 1) | (index == 0 ? 0x80 : 0)
                                  | (index == fragments - 1 ? 0x40 : 0));
        memset(part + 2, (int)(station->seq & 0xff), size);
        send_packet(station, part, 2 + size, markers && index == fragments - 1);
        left -= size;
    }
    station->ts += picture->ticks;
    clock_ms += picture->ticks / 90;
    return fragments;
}

static void send_frame(struct station *station, bool idr, int fragments)
{
    (void)send_sized(station, idr, 1 + (size_t)fragments * FRAG);
}

/* ---- what a client received ---- */

struct rx {
    uint16_t seq;
    uint32_t ts, ssrc;
    uint8_t nal, fu;
    size_t len;
};

/* Whole interleaved frames; a frame the writer has only begun stays for the
 * next call. */
static unsigned char buffers[GOP_CLIENTS][1 << 20];
static size_t kept[GOP_CLIENTS];

static size_t receive(struct client *client, struct rx *out, size_t max)
{
    unsigned char *buffer = buffers[client - clients];
    size_t used = kept[client - clients], count = 0, at = 0;
    for (;;) {
        ssize_t n = recv(client->fd[1], buffer + used, sizeof(buffers[0]) - used, MSG_DONTWAIT);
        if (n <= 0) break;
        used += (size_t)n;
    }
    while (at + 4 <= used) {
        assert(buffer[at] == '$' && buffer[at + 1] == 2);
        size_t len = be16(buffer + at + 2);
        assert(len >= 13);
        if (at + 4 + len > used) break;
        const unsigned char *packet = buffer + at + 4;
        assert(count < max);
        out[count++] = (struct rx){be16(packet + 2), be32(packet + 4), be32(packet + 8),
                                   (uint8_t)(packet[12] & 0x1f), (uint8_t)(packet[13] & 0x9f), len};
        at += 4 + len;
    }
    memmove(buffer, buffer + at, used - at);
    kept[client - clients] = used - at;
    return count;
}

static void join(int index)
{
    struct client *client = &clients[index];
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, client->fd) == 0);
    int size = 4 << 20;
    (void)setsockopt(client->fd[0], SOL_SOCKET, SO_SNDBUF, &size, sizeof(size));
    (void)setsockopt(client->fd[1], SOL_SOCKET, SO_RCVBUF, &size, sizeof(size));
    client->writer = c300x_rtsp_writer_create();
    assert(client->writer);
    static unsigned long serial;
    client->slot = index;
    client->id = ++serial;
    client->joined = true;
}

static void leave(int index)
{
    struct client *client = &clients[index];
    if (!client->joined) return;
    close(client->fd[0]);
    close(client->fd[1]);
    c300x_rtsp_writer_release(client->writer);
    client->joined = false;
}

/* Starts with AUD, SPS, PPS and the IDR's first part; every sequence number
 * follows the one before; the cached frames 1 ms apart, then the station's
 * own spacing. Returns the number of IDR parts. */
static int assert_clean_start(const struct rx *rx, size_t count, size_t cached_frames)
{
    assert(count >= 4);
    assert(rx[0].nal == 9 && rx[1].nal == 7 && rx[2].nal == 8 && rx[3].nal == 28 && rx[3].fu == 0x85);
    int idr_parts = 0;
    size_t frame = 0;
    for (size_t index = 0; index < count; index++) {
        assert(rx[index].ssrc == rx[0].ssrc);
        if (index > 0) {
            assert(rx[index].seq == (uint16_t)(rx[index - 1].seq + 1));
            uint32_t step = rx[index].ts - rx[index - 1].ts;
            if (step != 0) {
                frame++;
                assert(step == (frame < cached_frames ? 90u : picture->ticks));
            }
        }
        if (rx[index].nal == 28 && (rx[index].fu & 0x1f) == 5) idr_parts++;
    }
    return idr_parts;
}

static struct rx rx[MAX_RX];

static void late_join(void)
{
    struct station station = {.ssrc = 0x6007c441, .ts = 1308642029, .seq = 1281};
    join(0);
    /* Joined before the stream: waits for the IDR, then gets it whole. */
    send_frame(&station, false, 3);
    assert(receive(&clients[0], rx, MAX_RX) == 0);
    send_frame(&station, true, 121);
    for (int frame = 0; frame < 5; frame++) send_frame(&station, false, 4);
    size_t count = receive(&clients[0], rx, MAX_RX);
    assert(count == 3 + 121 + 5 * 5);
    assert(assert_clean_start(rx, count, 1) == 121);
    assert(rx[0].seq == 1281 + 4 && rx[0].ts == 1308642029 + 6000 && rx[0].ssrc == 0x6007c441);
    /* A late client: the cached group, then live, its own numbering. */
    join(1);
    send_frame(&station, false, 4);
    for (int frame = 0; frame < 3; frame++) send_frame(&station, false, 4);
    count = receive(&clients[1], rx, MAX_RX);
    assert(count == 3 + 121 + 6 * 5 + 3 * 5);
    assert(assert_clean_start(rx, count, 7) == 121);
    /* The first client stayed live and unchanged. */
    count = receive(&clients[0], rx, MAX_RX);
    assert(count == 4 * 5);
    for (size_t index = 1; index < count; index++) assert(rx[index].seq == (uint16_t)(rx[index - 1].seq + 1));
    /* The next group replaces the cache. */
    send_frame(&station, true, 10);
    assert(gop.group && gop.packets[0].length == 14 && gop.count == 13);
    leave(0);
    leave(1);
}

static void cap(void)
{
    struct station station = {.ssrc = 1, .ts = 1, .seq = 65000};
    /* An IDR bigger than the cache never starts a client half-way. */
    send_frame(&station, true, (int)(C300X_MEDIA_GOP_CACHE_BYTES / (FRAG + 14)) + 1);
    assert(!gop.group && gop.count == 0);
    join(0);
    send_frame(&station, false, 4);
    assert(receive(&clients[0], rx, MAX_RX) == 0);
    send_frame(&station, true, 50);
    size_t count = receive(&clients[0], rx, MAX_RX);
    assert(count == 53 && assert_clean_start(rx, count, 1) == 50);
    /* A group growing past the cap stops caching; a new client waits. */
    for (int frame = 0; frame <= (int)(C300X_MEDIA_GOP_CACHE_BYTES / (60 * (FRAG + 14))); frame++) {
        send_frame(&station, false, 60);
    }
    assert(!gop.group);
    join(1);
    send_frame(&station, false, 4);
    assert(receive(&clients[1], rx, MAX_RX) == 0);
    send_frame(&station, true, 5);
    count = receive(&clients[1], rx, MAX_RX);
    assert(count == 8 && assert_clean_start(rx, count, 1) == 5);
    /* The packet limit holds for small packets as well. */
    unsigned char aud[2] = {0x09, 0xf0};
    for (unsigned index = 0; index < C300X_MEDIA_GOP_CACHE_PACKETS + 10; index++) {
        send_packet(&station, aud, sizeof(aud), false);
    }
    assert(!gop.group);
    leave(0);
    leave(1);
}

static void age(void)
{
    struct station station = {.ssrc = 2, .ts = 7, .seq = 9};
    send_frame(&station, true, 20);
    /* As many P frames as the age bound holds; the group is too old after that. */
    for (int frame = 0; frame < (int)(GOP_MAX_TICKS / 6000u); frame++) send_frame(&station, false, 1);
    assert(gop.group);
    send_frame(&station, false, 1);
    assert(!gop.group);
    join(0);
    send_frame(&station, false, 1);
    assert(receive(&clients[0], rx, MAX_RX) == 0);
    send_frame(&station, true, 3);
    size_t count = receive(&clients[0], rx, MAX_RX);
    assert(count == 6 && assert_clean_start(rx, count, 1) == 3);
    leave(0);
}

/* The largest group and the longest keyframe gap of the station's captures:
 * 562 KB in 461 packets, the next IDR 1.93 s after the last. A client that
 * joins at the end of such a group still starts with all of it. */
static void station_group(void)
{
    struct station station = {.ssrc = 0x5007, .ts = 11, .seq = 60000};
    send_frame(&station, true, 400);
    for (int frame = 0; frame < 27; frame++) send_frame(&station, false, 2);
    assert(gop.group && gop.bytes > 561846 && gop.count > 461 - 3);
    assert((station.ts - 6000u - gop.group_ts) / 90u == 1800u);
    join(0);
    send_frame(&station, false, 2);
    assert(gop.group && (station.ts - 6000u - gop.group_ts) / 90u == 1866u);
    send_frame(&station, true, 5);
    assert((station.ts - 6000u - gop.group_ts) == 0 && gop.count == 8);
    size_t count = receive(&clients[0], rx, MAX_RX);
    assert(count == 403 + 28 * 3 + 8);
    assert(assert_clean_start(rx, count, 29) == 400 + 5);
    leave(0);
}

static void stale(void)
{
    struct station station = {.ssrc = 3, .ts = 70, .seq = 90};
    send_frame(&station, true, 20);
    send_frame(&station, false, 2);
    /* The stream paused: its group is not sent to anyone afterwards. */
    clock_ms += 2000;
    join(0);
    send_frame(&station, false, 2);
    assert(receive(&clients[0], rx, MAX_RX) == 0);
    send_frame(&station, true, 2);
    size_t count = receive(&clients[0], rx, MAX_RX);
    assert(count == 5 && assert_clean_start(rx, count, 1) == 2);
    leave(0);
    /* A session end drops the cache as well. */
    send_frame(&station, true, 20);
    c300x_media_gop_reset(C300X_MEDIA_GOP_ONDEMAND);
    assert(gop.data == NULL && !gop.group);
    join(1);
    send_frame(&station, false, 2);
    assert(receive(&clients[1], rx, MAX_RX) == 0);
    leave(1);
}

static void restart(void)
{
    struct station first = {.ssrc = 4, .ts = 100, .seq = 500};
    struct station second = {.ssrc = 0xabcdef, .ts = 99999999, .seq = 40000};
    join(0);
    send_frame(&first, true, 3);
    send_frame(&first, false, 2);
    size_t count = receive(&clients[0], rx, MAX_RX);
    assert(count == 6 + 3);
    struct rx last = rx[count - 1];
    /* A new stream: nothing until its IDR, then the numbering goes on. */
    send_frame(&second, false, 2);
    assert(receive(&clients[0], rx, MAX_RX) == 0);
    send_frame(&second, true, 2);
    count = receive(&clients[0], rx, MAX_RX);
    assert(count == 5 && assert_clean_start(rx, count, 1) == 2);
    assert(rx[0].seq == (uint16_t)(last.seq + 1) && rx[0].ssrc == last.ssrc);
    uint32_t step = rx[0].ts - last.ts;
    assert(step >= 90 && step <= 90 * 200);
    leave(0);
}

/* The station restarts its stream after a pause with the same SSRC and an
 * earlier sequence number: that is a new stream, not a run of repeats. */
static void resume(void)
{
    struct station station = {.ssrc = 8, .ts = 5000, .seq = 3000};
    join(0);
    send_frame(&station, true, 2);
    send_frame(&station, false, 2);
    size_t count = receive(&clients[0], rx, MAX_RX);
    assert(count == 5 + 3);
    struct rx last = rx[count - 1];
    clock_ms += 3000;
    station.seq = (uint16_t)(station.seq - 500);
    station.ts += 777777;
    send_frame(&station, false, 2);
    assert(receive(&clients[0], rx, MAX_RX) == 0);
    send_frame(&station, true, 2);
    send_frame(&station, false, 2);
    count = receive(&clients[0], rx, MAX_RX);
    assert(count == 5 + 3 && assert_clean_start(rx, count, 1) == 2);
    assert(rx[0].seq == (uint16_t)(last.seq + 1) && rx[0].ssrc == last.ssrc);
    /* A pause without a restart: the stream goes on where it was. */
    clock_ms += 3000;
    send_frame(&station, false, 2);
    count = receive(&clients[0], rx, MAX_RX);
    assert(count == 3 && rx[0].nal == 9);
    leave(0);
}

static void loss(void)
{
    struct station station = {.ssrc = 5, .ts = 1, .seq = 1};
    join(0);
    send_frame(&station, true, 2);
    assert(receive(&clients[0], rx, MAX_RX) == 5);
    station.seq++; /* one packet lost */
    send_frame(&station, false, 2);
    assert(!gop.group);
    size_t count = receive(&clients[0], rx, MAX_RX);
    assert(count == 3 && rx[0].seq == 7);
    /* A repeated packet is not sent again. */
    station.seq--;
    station.ts -= 6000;
    unsigned char aud[2] = {0x09, 0xf0};
    send_packet(&station, aud, sizeof(aud), false);
    assert(receive(&clients[0], rx, MAX_RX) == 0);
    station.ts += 6000;
    send_frame(&station, false, 2);
    count = receive(&clients[0], rx, MAX_RX);
    assert(count == 3 && rx[0].seq == 10);
    join(1);
    station.seq += 3;
    send_frame(&station, false, 2);
    assert(receive(&clients[1], rx, MAX_RX) == 0);
    leave(0);
    leave(1);
}

static void slow(void)
{
    struct station station = {.ssrc = 6, .ts = 1, .seq = 1};
    send_frame(&station, true, 60);
    join(0);
    int size = 4096;
    assert(setsockopt(clients[0].fd[0], SOL_SOCKET, SO_SNDBUF, &size, sizeof(size)) == 0);
    send_frame(&station, false, 2);
    /* The group did not fit: no repeated start within the same group. */
    size_t count = receive(&clients[0], rx, MAX_RX);
    assert(count < 63 && !gop.clients[0].live);
    send_frame(&station, false, 2);
    assert(receive(&clients[0], rx, MAX_RX) == 0);
    /* The client reads again: the next group starts it, after the frame the
     * writer had begun. */
    size = 4 << 20;
    assert(setsockopt(clients[0].fd[0], SOL_SOCKET, SO_SNDBUF, &size, sizeof(size)) == 0);
    send_frame(&station, true, 2);
    count = receive(&clients[0], rx, MAX_RX);
    assert(count >= 5 && gop.clients[0].live);
    assert(rx[count - 5].nal == 9 && rx[count - 4].nal == 7 && rx[count - 3].nal == 8);
    leave(0);
}

/* A ring and an on-demand view deliver at the same time: the clients stay on
 * the stream they have, and each session's end resets only its own cache. */
static void two_sources(void)
{
    struct station ring = {.ssrc = 0x1111, .ts = 1000, .seq = 100};
    struct station view = {.ssrc = 0x2222, .ts = 900000, .seq = 30000};
    join(0);
    feeding = C300X_MEDIA_GOP_RING;
    send_frame(&ring, true, 3);
    for (int frame = 0; frame < 4; frame++) {
        feeding = C300X_MEDIA_GOP_ONDEMAND;
        send_frame(&view, frame == 0, 2);
        feeding = C300X_MEDIA_GOP_RING;
        send_frame(&ring, false, 2);
    }
    size_t count = receive(&clients[0], rx, MAX_RX);
    assert(count == 6 + 4 * 3 && assert_clean_start(rx, count, 1) == 3);
    assert(rx[0].ssrc == 0x1111);
    /* An on-demand session that ends meanwhile leaves the ring's cache. */
    c300x_media_gop_reset(C300X_MEDIA_GOP_ONDEMAND);
    assert(gop.group && gop.data != NULL);
    /* The ring ends: the view takes over at its next IDR, the client's
     * numbering goes on. */
    struct rx last = rx[count - 1];
    c300x_media_gop_reset(C300X_MEDIA_GOP_RING);
    feeding = C300X_MEDIA_GOP_ONDEMAND;
    send_frame(&view, false, 2);
    assert(receive(&clients[0], rx, MAX_RX) == 0);
    send_frame(&view, true, 2);
    send_frame(&view, false, 2);
    count = receive(&clients[0], rx, MAX_RX);
    assert(count == 5 + 3 && assert_clean_start(rx, count, 1) == 2);
    assert(rx[0].seq == (uint16_t)(last.seq + 1) && rx[0].ssrc == last.ssrc);
    /* A ring ending now leaves the view's cache: a new client starts with it
     * at once, the first one goes on. */
    c300x_media_gop_reset(C300X_MEDIA_GOP_RING);
    assert(gop.group && gop.data != NULL);
    join(1);
    send_frame(&view, false, 2);
    count = receive(&clients[1], rx, MAX_RX);
    assert(count == 5 + 3 + 3 && assert_clean_start(rx, count, 3) == 2);
    assert(receive(&clients[0], rx, MAX_RX) == 3);
    /* A source silent for a second gives way to the other one. */
    clock_ms += 1100;
    feeding = C300X_MEDIA_GOP_RING;
    send_frame(&ring, true, 2);
    assert(gop.group && gop.ssrc == 0x1111);
    count = receive(&clients[0], rx, MAX_RX);
    assert(count == 5 && rx[0].nal == 9 && rx[1].nal == 7);
    feeding = C300X_MEDIA_GOP_ONDEMAND;
    send_frame(&view, false, 2);
    assert(receive(&clients[0], rx, MAX_RX) == 0 && gop.ssrc == 0x1111);
    c300x_media_gop_reset(C300X_MEDIA_GOP_RING);
    leave(0);
    leave(1);
}

static atomic_bool reader_stop;

/* A client on a slow link: 1 KiB every 2 ms, into what receive() parses. */
static void *read_slowly(void *arg)
{
    struct client *client = arg;
    size_t slot = (size_t)(client - clients);
    struct timespec pause = {.tv_nsec = 2000000};
    while (!atomic_load(&reader_stop)) {
        size_t room = sizeof(buffers[0]) - kept[slot];
        ssize_t n = recv(client->fd[1], buffers[slot] + kept[slot], room < 1024 ? room : 1024, MSG_DONTWAIT);
        if (n > 0) kept[slot] += (size_t)n;
        nanosleep(&pause, NULL);
    }
    return NULL;
}

static long long real_ms(void)
{
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (long long)now.tv_sec * 1000 + now.tv_nsec / 1000000;
}

/* A client joining on a slow link holds the relay for the burst budget, not
 * for its whole group: the live client gets the packet at once, the slow one
 * starts clean at the next IDR. */
static void slow_burst(void)
{
    struct station station = {.ssrc = 10, .ts = 1, .seq = 1};
    pthread_t reader;
    join(0);
    send_frame(&station, true, 300);
    assert(receive(&clients[0], rx, MAX_RX) == 303);
    join(1);
    int size = 16384;
    assert(setsockopt(clients[1].fd[0], SOL_SOCKET, SO_SNDBUF, &size, sizeof(size)) == 0);
    atomic_store(&reader_stop, false);
    assert(pthread_create(&reader, NULL, read_slowly, &clients[1]) == 0);
    long long start = real_ms();
    send_frame(&station, false, 1);
    long long held = real_ms() - start;
    atomic_store(&reader_stop, true);
    assert(pthread_join(reader, NULL) == 0);
    fprintf(stderr, "a slow client's burst held the relay %lld ms\n", held);
    assert(held < 450);
    assert(!gop.clients[1].live);
    assert(receive(&clients[0], rx, MAX_RX) == 2);
    size_t count = receive(&clients[1], rx, MAX_RX);
    assert(count < 303 && assert_clean_start(rx, count, 1) < 300);
    /* The link recovers: the next IDR starts it, after the frame the writer
     * had begun. */
    size = 4 << 20;
    assert(setsockopt(clients[1].fd[0], SOL_SOCKET, SO_SNDBUF, &size, sizeof(size)) == 0);
    send_frame(&station, false, 2);
    assert(receive(&clients[1], rx, MAX_RX) == 0);
    send_frame(&station, true, 3);
    send_frame(&station, false, 2);
    count = receive(&clients[1], rx, MAX_RX);
    size_t first = count > 0 && rx[0].nal != 9 ? 1 : 0;
    assert(gop.clients[1].live && count == first + 6 + 3);
    assert(assert_clean_start(rx + first, count - first, 1) == 3);
    assert(receive(&clients[0], rx, MAX_RX) == 3 + 6 + 3);
    leave(0);
    leave(1);
}

/* ---- noise at the start of a stream ---- */

/* Slice bytes of the first frames of recorded starts, an IDR negative. A
 * start with a picture at once, 960x576, 688x480 and 400x288 (the last two
 * the largest first keyframes of all recorded starts with a picture): */
static const int clean_960[] = {
    -62500, 1701, 7649, 19635, 15728, 12331, 11478, 13322, 14637, 115538, 640, 90, 19, 126764, 1101, 126, 39898,
    23508, 18648, 17367, 12974, 10764, 7995, 6760, -13877, 6236, 5783, 1295,
};
static const int clean_688[] = {
    -84443, 495, 1700, 2094, 42366, 120, 27286, 84, 17921, 265, 8686, 5977, 3510, 3079, -12617, 2979, 2122, 2057,
};
static const int clean_400[] = {
    -36882, 8, 5041, 3001, 1256, 425, 339, 363, 315, -1788, 1144, 2014, 756, 1036, 830, 891, 835, 786, 820,
};
/* Starts with noise. In the first one the second keyframe is noise as well
 * (71 bytes per macroblock), the picture comes with the frame after it. */
static const int snow_960_a[] = {
    -228395, 141, 39, 251, 1179, 3192, 2628, 219907, 8, 8, 140175, 48, 8, 115741, 50, 132459, -152371, 9002, 1279,
    610, 510, 458, 450, 4720,
};
static const int snow_960_b[] = {
    -269854, 38, 8, 8, 8, 8, 8, 8, 8, 144033, 45, 13, 8, 133745, 13, 9, 153035, 9, 106739, 54, 9, 14014, 3026, 1290,
    -9550, 511, 4334, 4210, 4168,
};
static const int snow_688[] = {
    -154842, 8, 8, 116534, 29, 96651, 17, 75026, 13, 54594, 9, 36230, 20, 6524, -12380, 2450, 533, 442, 350,
};
static const int snow_400_a[] = {-94420, 12, 31888, 22950, 14394, 12, 7444, 2033, 1137, -1511, 33, 31, 3640, 1988};
/* The smallest noise keyframe of the recorded starts, for its picture size. */
static const int snow_400_b[] = {-53939, 42074, 32681, 22170, 8, 14300, 1466, 720, 64, -1860, 154, 6853, 919};

#define FRAMES(list) list, sizeof(list) / sizeof((list)[0])

static size_t second_idr(const int *frames, size_t count)
{
    for (size_t index = 1; index < count; index++) {
        if (frames[index] < 0) return index;
    }
    assert(false);
    return 0;
}

static int send_listed(struct station *station, int bytes)
{
    return send_sized(station, bytes < 0, (size_t)(bytes < 0 ? -bytes : bytes));
}

/* A start with a picture: the waiting client has the whole keyframe when it
 * is complete, then every frame; a later one the cached group. */
static void clean_case(const struct picture *size, const int *frames, size_t count)
{
    struct station station = {.ssrc = 0x688e1968, .ts = 1308642029, .seq = 12745};
    picture = size;
    join(0);
    int parts = send_listed(&station, frames[0]);
    size_t got = receive(&clients[0], rx, MAX_RX);
    assert(got == 3 + (size_t)parts && assert_clean_start(rx, got, 1) == parts);
    assert(rx[0].seq == 12745 && rx[0].ts == 1308642029 && rx[0].ssrc == 0x688e1968);
    size_t packets = got;
    for (size_t index = 1; index < 6; index++) packets += 1 + (size_t)send_listed(&station, frames[index]);
    join(1);
    for (size_t index = 6; index < second_idr(frames, count); index++) {
        packets += 1 + (size_t)send_listed(&station, frames[index]);
    }
    got += receive(&clients[0], rx + got, MAX_RX - got);
    assert(got == packets && assert_clean_start(rx, got, 1) == parts);
    got = receive(&clients[1], rx, MAX_RX);
    assert(got == packets && assert_clean_start(rx, got, 7) == parts);
    leave(0);
    leave(1);
    c300x_media_gop_reset(C300X_MEDIA_GOP_ONDEMAND);
}

static void clean_start(void)
{
    clean_case(&picture_960, FRAMES(clean_960));
    clean_case(&picture_688, FRAMES(clean_688));
    clean_case(&picture_400, FRAMES(clean_400));
}

/* A start with noise: nothing of the first group reaches a client, neither
 * one that waited for the stream nor one that came during the noise. Both
 * start with the second keyframe, from its first packet; a ring's call feeds
 * the cache the same way. */
static void snow_case(enum c300x_media_gop_source source, const struct picture *size, const int *frames,
                      size_t count)
{
    struct station station = {.ssrc = 0x46af9e48, .ts = 77000, .seq = 65500};
    size_t second = second_idr(frames, count);
    picture = size;
    feeding = source;
    join(0);
    for (size_t index = 0; index < second; index++) {
        if (index == 4) join(1);
        (void)send_listed(&station, frames[index]);
        assert(receive(&clients[0], rx, MAX_RX) == 0 && receive(&clients[1], rx, MAX_RX) == 0);
    }
    uint16_t seq = station.seq;
    uint32_t ts = station.ts;
    size_t packets = 0;
    int parts = 0;
    for (size_t index = second; index < count; index++) {
        int sent = send_listed(&station, frames[index]);
        packets += (frames[index] < 0 ? 3 : 1) + (size_t)sent;
        if (index == second) parts = sent;
    }
    for (int index = 0; index < 2; index++) {
        size_t got = receive(&clients[index], rx, MAX_RX);
        assert(got == packets && assert_clean_start(rx, got, 1) == parts);
        assert(rx[0].seq == seq && rx[0].ts == ts && rx[0].ssrc == 0x46af9e48);
    }
    /* Only a stream's first group is judged: a later keyframe of that size
     * goes to the clients that play, and starts one that comes then. */
    parts = send_sized(&station, true, (size_t)size->mbs * 150);
    join(2);
    packets = 3 + (size_t)parts + 1 + (size_t)send_sized(&station, false, 2000);
    assert(gop.clients[2].live);
    for (int index = 0; index < 2; index++) {
        size_t got = receive(&clients[index], rx, MAX_RX);
        assert(got == packets && rx[0].nal == 9 && rx[3].fu == 0x85);
        for (size_t at = 1; at < got; at++) assert(rx[at].seq == (uint16_t)(rx[at - 1].seq + 1));
    }
    size_t got = receive(&clients[2], rx, MAX_RX);
    assert(got == packets && assert_clean_start(rx, got, 2) == parts);
    for (int index = 0; index < 3; index++) leave(index);
    c300x_media_gop_reset(source);
    feeding = C300X_MEDIA_GOP_ONDEMAND;
}

static void snow_start(void)
{
    snow_case(C300X_MEDIA_GOP_ONDEMAND, &picture_960, FRAMES(snow_960_a));
    snow_case(C300X_MEDIA_GOP_ONDEMAND, &picture_960, FRAMES(snow_960_b));
    snow_case(C300X_MEDIA_GOP_ONDEMAND, &picture_688, FRAMES(snow_688));
    snow_case(C300X_MEDIA_GOP_ONDEMAND, &picture_400, FRAMES(snow_400_a));
    snow_case(C300X_MEDIA_GOP_ONDEMAND, &picture_400, FRAMES(snow_400_b));
    snow_case(C300X_MEDIA_GOP_RING, &picture_688, FRAMES(snow_688));
}

/* A camera whose keyframes are all as large as noise: its clients start at
 * the second one, or with the first group once it has been held for
 * GOP_NOISE_HOLD_MS and no second one came. */
static void large_case(const struct picture *size)
{
    struct station station = {.ssrc = 0x1a26e, .ts = 5, .seq = 40};
    size_t large = (size_t)size->mbs * 150;
    picture = size;
    join(0);
    (void)send_sized(&station, true, large);
    for (int frame = 0; frame < 9; frame++) (void)send_sized(&station, false, 3000);
    assert(gop.held && receive(&clients[0], rx, MAX_RX) == 0);
    int parts = send_sized(&station, true, large);
    size_t got = receive(&clients[0], rx, MAX_RX);
    assert(got == 3 + (size_t)parts && assert_clean_start(rx, got, 1) == parts);
    leave(0);
    c300x_media_gop_reset(C300X_MEDIA_GOP_ONDEMAND);

    long long start = clock_ms;
    uint16_t seq = station.seq;
    join(1);
    parts = send_sized(&station, true, large);
    size_t frames = 1;
    while (clock_ms - start < GOP_NOISE_HOLD_MS) {
        (void)send_sized(&station, false, 3000);
        frames++;
        assert(gop.held && receive(&clients[1], rx, MAX_RX) == 0);
    }
    /* The frame that begins after the time: its first packet starts the
     * client with the whole group. */
    (void)send_sized(&station, false, 3000);
    frames++;
    assert(!gop.held && gop.group && clock_ms - start < GOP_NOISE_HOLD_MS + 2 * (long long)(size->ticks / 90));
    got = receive(&clients[1], rx, MAX_RX);
    assert(got == 3 + (size_t)parts + (frames - 1) * 4 && rx[0].seq == seq);
    assert(assert_clean_start(rx, got, frames) == parts);
    leave(1);
    c300x_media_gop_reset(C300X_MEDIA_GOP_ONDEMAND);
}

static void large_keyframes(void)
{
    large_case(&picture_960);
    large_case(&picture_688);
    large_case(&picture_400);
}

/* A sender without markers: the keyframe is complete when the next frame
 * begins. A picture starts the client then, noise does not. */
static void no_marker(void)
{
    struct station station = {.ssrc = 77, .ts = 9, .seq = 9};
    picture = &picture_960;
    markers = false;
    join(0);
    int parts = send_listed(&station, clean_960[0]);
    assert(gop.first_au && receive(&clients[0], rx, MAX_RX) == 0);
    int next = send_listed(&station, clean_960[1]);
    size_t got = receive(&clients[0], rx, MAX_RX);
    assert(got == 3 + (size_t)parts + 1 + (size_t)next && assert_clean_start(rx, got, 2) == parts);
    leave(0);
    c300x_media_gop_reset(C300X_MEDIA_GOP_ONDEMAND);
    join(1);
    (void)send_listed(&station, snow_960_a[0]);
    (void)send_listed(&station, snow_960_a[1]);
    (void)send_listed(&station, snow_960_a[2]);
    assert(gop.held && receive(&clients[1], rx, MAX_RX) == 0);
    leave(1);
    markers = true;
}

/* Without a readable SPS, and for a picture too small for the bound, the
 * size says nothing: the client starts with the keyframe's first packet. */
static void unknown_picture(void)
{
    static const unsigned char small[] = {0x67, 0x42, 0xc0, 0x0a, 0xda, 0x7b, 0x01, 0x10, 0x00, 0x00, 0x03};
    unsigned char aud[2] = {0x09, 0xf0}, first[2 + FRAG] = {0x7c, 0x85};
    for (int pass = 0; pass < 2; pass++) {
        struct station station = {.ssrc = 0xbad, .ts = 100, .seq = 7};
        join(pass);
        send_packet(&station, aud, sizeof(aud), false);
        if (pass == 0) send_packet(&station, unreadable_sps, sizeof(unreadable_sps), false);
        else send_packet(&station, small, sizeof(small), false);
        first[1] = 0x85;
        send_packet(&station, first, sizeof(first), false);
        assert(gop.mbs == (pass == 0 ? 0u : 1u));
        assert(receive(&clients[pass], rx, MAX_RX) == 3 && rx[2].fu == 0x85);
        for (int index = 0; index < 200; index++) {
            first[1] = (unsigned char)(index == 199 ? 0x45 : 0x05);
            send_packet(&station, first, sizeof(first), index == 199);
        }
        assert(!gop.held && receive(&clients[pass], rx, MAX_RX) == 200);
        leave(pass);
        c300x_media_gop_reset(C300X_MEDIA_GOP_ONDEMAND);
    }
}

/* The picture size of an SPS, in macroblocks; 0 for every cut of it. */
static void sps_sizes(void)
{
    static const unsigned char high[] = {0x67, 0x64, 0x00, 0x16, 0xac, 0xd9, 0x40, 0xa0, 0x2f, 0xf9, 0x70, 0x11, 0x00,
                                         0x00, 0x03, 0x00, 0x01, 0x00, 0x00, 0x03, 0x00, 0x0a, 0x0f, 0x16, 0x2d, 0x96};
    static const unsigned char fields[] = {0x67, 0x4d, 0x40, 0x16, 0xec, 0xa0, 0x5a, 0x12, 0x6c, 0x04, 0x40, 0x00, 0x00,
                                           0x03, 0x00, 0x40, 0x00, 0x00, 0x03, 0x02, 0x87, 0xc5, 0x0a, 0x65, 0x80};
    static const unsigned char escaped[] = {0x67, 0x42, 0x00, 0x00, 0x03, 0x01, 0x01, 0x68, 0x0a, 0x03, 0xd8};
    static const unsigned char scaling[] = {0x67, 0x64, 0x00, 0x16, 0xaf, 0xff, 0xff, 0xff, 0xff, 0xff};
    static const unsigned char huge[] = {0x67, 0x42, 0x00, 0x1e, 0xda, 0x00, 0x00, 0x80, 0x00, 0x00, 0x80, 0x00, 0x80};
    const struct {
        const unsigned char *sps;
        size_t len;
        unsigned mbs;
    } cases[] = {
        {picture_400.sps, 9, 450}, {picture_688.sps, 9, 1290}, {picture_960.sps, 9, 2160},
        {picture_large.sps, 9, 8160}, {high, sizeof(high), 40 * 23}, {fields, sizeof(fields), 45 * 36},
        {escaped, sizeof(escaped), 40 * 30}, {scaling, sizeof(scaling), 0}, {huge, sizeof(huge), 0},
        {unreadable_sps, sizeof(unreadable_sps), 0},
    };
    for (size_t index = 0; index < sizeof(cases) / sizeof(cases[0]); index++) {
        assert(sps_macroblocks(cases[index].sps, cases[index].len) == cases[index].mbs);
        /* Every cut, in a buffer of exactly that size: never read past it,
         * never a size other than the whole one's. */
        for (size_t len = 0; len < cases[index].len; len++) {
            unsigned char *cut = malloc(len ? len : 1);
            assert(cut != NULL);
            memcpy(cut, cases[index].sps, len);
            unsigned mbs = sps_macroblocks(cut, len);
            assert(mbs == 0 || mbs == cases[index].mbs);
            free(cut);
        }
    }
    unsigned char other[9];
    memcpy(other, picture_960.sps, sizeof(other));
    other[0] = 0x68;
    assert(sps_macroblocks(other, sizeof(other)) == 0);
}

/* The status names the last stream's first keyframe and counts the streams. */
static void status(void)
{
    char json[C300X_MEDIA_GOP_START_JSON_SIZE], small[16];
    struct station station = {.ssrc = 0x57a7, .ts = 3, .seq = 3};
    c300x_media_gop_start_json(json, sizeof(json));
    assert(strcmp(json, "null") == 0);
    picture = &picture_960;
    (void)send_listed(&station, clean_960[0]);
    c300x_media_gop_start_json(json, sizeof(json));
    /* The slice in 50 parts with two bytes of header each, AUD, SPS and PPS. */
    assert(strcmp(json, "{\"bytes\":62614,\"macroblocks\":2160,\"bytes_per_macroblock\":28,\"skipped\":false,"
                        "\"streams\":1,\"skipped_streams\":0}") == 0);
    /* A later keyframe of the same stream changes nothing. */
    (void)send_sized(&station, true, 400000);
    c300x_media_gop_reset(C300X_MEDIA_GOP_ONDEMAND);
    c300x_media_gop_start_json(json, sizeof(json));
    assert(strstr(json, "\"bytes\":62614,") != NULL && strstr(json, "\"streams\":1,") != NULL);
    picture = &picture_688;
    (void)send_listed(&station, snow_688[0]);
    c300x_media_gop_start_json(json, sizeof(json));
    assert(strcmp(json, "{\"bytes\":155100,\"macroblocks\":1290,\"bytes_per_macroblock\":120,\"skipped\":true,"
                        "\"streams\":2,\"skipped_streams\":1}") == 0);
    c300x_media_gop_reset(C300X_MEDIA_GOP_ONDEMAND);
    readable_sps = false;
    (void)send_sized(&station, true, 5000);
    readable_sps = true;
    c300x_media_gop_start_json(json, sizeof(json));
    assert(strcmp(json, "{\"bytes\":5015,\"macroblocks\":null,\"bytes_per_macroblock\":null,\"skipped\":false,"
                        "\"streams\":3,\"skipped_streams\":1}") == 0);
    c300x_media_gop_start_json(small, sizeof(small));
    assert(strcmp(small, "null") == 0);
}

static int open_fds(void)
{
    int count = 0;
    for (int fd = 0; fd < 1024; fd++) count += fcntl(fd, F_GETFD) >= 0;
    return count;
}

static void malformed(void)
{
    join(0);
    int before = open_fds();
    unsigned char packet[64] = {0x80, 96, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0x65};
    forward_raw(packet, 12);                 /* no payload */
    packet[0] = 0x40;
    forward_raw(packet, 13);                 /* version 1 */
    packet[0] = 0x8f;
    forward_raw(packet, 40);                 /* CSRCs beyond the end */
    packet[0] = 0x90;
    packet[14] = 0xff;
    forward_raw(packet, 20);                 /* extension beyond the end */
    packet[0] = 0xa0;
    packet[19] = 0;
    forward_raw(packet, 20);                 /* zero padding */
    packet[19] = 30;
    forward_raw(packet, 20);                 /* padding beyond the end */
    packet[0] = 0x80;
    packet[12] = 0x7c;
    forward_raw(packet, 13);                 /* FU-A without its header */
    packet[12] = 0x18;
    packet[13] = 0xff;
    forward_raw(packet, 20);                 /* STAP-A sizes beyond the end */
    c300x_media_gop_forward(feeding, NULL, 0, 0, NULL, 0);
    assert(receive(&clients[0], rx, MAX_RX) == 0);
    assert(open_fds() == before);
    leave(0);
}

static void no_memory(void)
{
    c300x_media_gop_reset(C300X_MEDIA_GOP_ONDEMAND);
    fail_malloc = true;
    struct station station = {.ssrc = 7, .ts = 1, .seq = 1};
    join(0);
    send_frame(&station, false, 2);
    /* Without a cache the client starts at once, as before. */
    size_t count = receive(&clients[0], rx, MAX_RX);
    assert(count == 3 && rx[0].seq == 1);
    fail_malloc = false;
    leave(0);
}

int main(int argc, char **argv)
{
    assert(argc == 2);
    if (strcmp(argv[1], "late_join") == 0) late_join();
    else if (strcmp(argv[1], "cap") == 0) cap();
    else if (strcmp(argv[1], "age") == 0) age();
    else if (strcmp(argv[1], "station_group") == 0) station_group();
    else if (strcmp(argv[1], "stale") == 0) stale();
    else if (strcmp(argv[1], "restart") == 0) restart();
    else if (strcmp(argv[1], "resume") == 0) resume();
    else if (strcmp(argv[1], "loss") == 0) loss();
    else if (strcmp(argv[1], "slow") == 0) slow();
    else if (strcmp(argv[1], "slow_burst") == 0) slow_burst();
    else if (strcmp(argv[1], "two_sources") == 0) two_sources();
    else if (strcmp(argv[1], "malformed") == 0) malformed();
    else if (strcmp(argv[1], "no_memory") == 0) no_memory();
    else if (strcmp(argv[1], "clean_start") == 0) clean_start();
    else if (strcmp(argv[1], "snow_start") == 0) snow_start();
    else if (strcmp(argv[1], "large_keyframes") == 0) large_keyframes();
    else if (strcmp(argv[1], "no_marker") == 0) no_marker();
    else if (strcmp(argv[1], "unknown_picture") == 0) unknown_picture();
    else if (strcmp(argv[1], "sps_sizes") == 0) sps_sizes();
    else if (strcmp(argv[1], "status") == 0) status();
    else return 2;
    c300x_media_gop_reset(C300X_MEDIA_GOP_ONDEMAND);
    puts("ok");
    return 0;
}
