/* Talk audio toward the station, measured at a stand-in for its audio port:
 * a client's backchannel goes through the agent's media loop of an outdoor
 * unit's view, an answered ring or a call with the home, while the station's
 * own audio and video keep waking that loop as on the device. The rows go to
 * stdout; tests/test_native_talk_pacing.py reads them. Part of
 * ring_replay_test.c. */

#include <netinet/tcp.h>

struct talk_packet {
    long long at_us;
    unsigned seq, ts;
    int marker, tag, size;
};
#define TALK_PACKETS 4096
static struct talk_packet talk_packets[TALK_PACKETS];
static long long talk_sent_us[TALK_PACKETS];
static atomic_int talk_packet_count;
static atomic_bool talk_done;
static int talk_station_fd = -1, talk_client_fd = -1;
static int talk_video_port, talk_video_pt, talk_audio_port;

/* The agent's clock, in microseconds. */
static long long talk_now_us(void) {
    struct timespec now;
    assert(clock_gettime(CLOCK_MONOTONIC, &now) == 0);
    return now.tv_sec * 1000000LL + now.tv_nsec / 1000 + atomic_load(&clock_offset) * 1000LL;
}

static void *talk_station(void *arg) {
    (void)arg;
    while (!atomic_load(&talk_done)) {
        struct pollfd pollfd = {.fd = talk_station_fd, .events = POLLIN};
        unsigned char rx[512];
        if (poll(&pollfd, 1, 50) <= 0) continue;
        int n = (int)recv(talk_station_fd, rx, sizeof(rx), 0);
        long long at = talk_now_us();
        if (n < 13 || (rx[0] & 0xc0) != 0x80) continue; /* STUN keepalives. */
        int count = atomic_load(&talk_packet_count);
        assert(count < TALK_PACKETS);
        talk_packets[count] = (struct talk_packet){
            .at_us = at, .seq = (unsigned)rx[2] << 8 | rx[3], .ts = rtp_timestamp(rx),
            .marker = rx[1] >> 7, .size = n - 12,
            .tag = n >= 15 && rx[14] == 0x55 ? (rx[12] & 63) | (rx[13] & 63) << 6 : -1,
        };
        atomic_store(&talk_packet_count, count + 1);
    }
    return NULL;
}

/* The client reads what the agent forwards to it, as a player does. */
static void *talk_client(void *arg) {
    (void)arg;
    while (!atomic_load(&talk_done)) {
        struct pollfd pollfd = {.fd = talk_client_fd, .events = POLLIN};
        char rx[4096];
        if (poll(&pollfd, 1, 50) > 0 && recv(talk_client_fd, rx, sizeof(rx), 0) <= 0) break;
    }
    return NULL;
}

/* The station's side of the call: an audio packet every 20 ms and, with
 * video, 25 frames a second of 12 packets each, each up to 1.5 ms early or
 * late (the station's own packets arrive far less evenly). */
static void *talk_station_media(void *arg) {
    (void)arg;
    const unsigned char audio[40] = {0x5a}, video[] = {0x41, 0x9a};
    unsigned random = 2463534242u;
    struct timespec now;
    assert(clock_gettime(CLOCK_MONOTONIC, &now) == 0);
    long long start = now.tv_sec * 1000000LL + now.tv_nsec / 1000;
    for (int tick = 0; !atomic_load(&talk_done); ++tick) {
        for (int part = 0; part < 2; ++part) {
            random = random * 1103515245u + 12345u;
            long long due = start + tick * 20000LL + part * 7000 + 1500 + (long long)((random >> 16) % 3001) - 1500;
            do {
                usleep(200);
                assert(clock_gettime(CLOCK_MONOTONIC, &now) == 0);
            } while (now.tv_sec * 1000000LL + now.tv_nsec / 1000 < due);
            if (!part && talk_audio_port)
                send_rtp(talk_audio_port, 0, (unsigned)tick * 160, audio, sizeof(audio), false, 'A');
            for (int packet = 0; part && talk_video_port && tick % 2 == 0 && packet < 12; ++packet) {
                send_rtp(talk_video_port, talk_video_pt, (unsigned)tick * 1800, video, sizeof(video), false, 'A');
                usleep(300);
            }
        }
    }
    return NULL;
}

/* argv: packet bytes (160: one frame a packet; 1024: Home Assistant's go2rtc
 * repacked G.711), seconds, the packets' lateness in ms (0..n, spread), a
 * clock step in ms two seconds in (the loop finds itself that late, with the
 * frames of that time received), "speex" for a Speex frame per packet. */
static void talk_feed(int fd, int channel, char **argv) {
    int packet_bytes = atoi(argv[2]), seconds = atoi(argv[3]), late_ms = atoi(argv[4]), step_ms = atoi(argv[5]);
    bool speex = !strcmp(argv[6], "speex");
    int frame_bytes = speex ? 20 : 160;
    if (speex) packet_bytes = frame_bytes;
    int packets = seconds * 50 * frame_bytes / packet_bytes;
    assert(packets > 0 && packets <= TALK_PACKETS && packet_bytes <= 1024);
    pthread_t station, client, media;
    talk_client_fd = fd;
    assert(pthread_create(&station, NULL, talk_station, NULL) == 0);
    assert(pthread_create(&client, NULL, talk_client, NULL) == 0);
    assert(pthread_create(&media, NULL, talk_station_media, NULL) == 0);
    usleep(1000000); /* The call runs on silence first. */

    unsigned random = 12345;
    long long start = talk_now_us();
    bool stepped = false;
    int held_from = -1, held_to = -1;
    for (int k = 0; k < packets; ++k) {
        unsigned char frame[4 + 12 + 1024] = {'$', (unsigned char)channel, (packet_bytes + 12) >> 8, (packet_bytes + 12) & 255,
                                              0x80, (unsigned char)(speex ? 97 : 0), k >> 8, k & 255};
        /* go2rtc marks each repacked packet; a browser's stream marks a few. */
        if (packet_bytes > 160 || k % 6 == 0) frame[5] |= 0x80;
        for (int i = 0; i < packet_bytes; ++i) {
            int at = k * packet_bytes + i, index = at / frame_bytes, part = at % frame_bytes;
            frame[16 + i] = part == 0 ? 0x40 | (index & 63) : part == 1 ? 0x40 | ((index >> 6) & 63) : 0x55;
        }
        random = random * 1103515245u + 12345u;
        long long due = start + (k + 1LL) * packet_bytes * 20000 / frame_bytes
            + (late_ms ? (long long)((random >> 16) % ((unsigned)late_ms * 1000 + 1)) : 0);
        /* The delay: what the source sends meanwhile is at the agent when its loop goes on. */
        if (step_ms && !stepped && due - start >= 2000000) {
            stepped = true;
            held_from = k;
            held_to = k + step_ms / 20 * frame_bytes / packet_bytes;
        }
        if (k == held_to) {
            usleep(5000);
            atomic_fetch_add(&clock_offset, step_ms);
            for (int held = held_from; held < held_to; ++held) talk_sent_us[held] = talk_now_us();
        }
        while ((k < held_from || k >= held_to) && talk_now_us() < due) usleep(200);
        talk_sent_us[k] = talk_now_us();
        assert(c300x_media_sip_send_all(fd, (const char *)frame, (size_t)packet_bytes + 16) > 0);
    }
    usleep(500000);
    atomic_store(&talk_done, true);
    assert(pthread_join(station, NULL) == 0 && pthread_join(client, NULL) == 0 && pthread_join(media, NULL) == 0);
    printf("talk_feed frame_bytes=%d packet_bytes=%d packets=%d start_us=%lld\n", frame_bytes, packet_bytes, packets, start);
    for (int k = 0; k < packets; ++k) printf("talk_tx %lld\n", talk_sent_us[k]);
    for (int i = 0; i < atomic_load(&talk_packet_count); ++i) {
        const struct talk_packet *p = &talk_packets[i];
        printf("talk_rx %lld %u %u %d %d %d\n", p->at_us, p->seq, p->ts, p->marker, p->tag, p->size);
    }
}

static int talk_station_socket(void) {
    struct sockaddr_in local = {.sin_family = AF_INET, .sin_addr.s_addr = htonl(INADDR_LOOPBACK)};
    talk_station_fd = socket(AF_INET, SOCK_DGRAM, 0);
    assert(__real_bind(talk_station_fd, (struct sockaddr *)&local, sizeof(local)) == 0);
    return bound_port(talk_station_fd);
}

static int talk_rtsp_client(const char *path, bool video) {
    char track[128], transport[96];
    int fd = rtsp_open();
    assert(rtsp_request(fd, "DESCRIBE", path, "") == 200);
    assert(strstr(rtsp_response, "a=control:streamid=2\r\na=sendonly\r\n"));
    const char *setups[][2] = {{"0", "0-1"}, {"1", "4-5"}, {"2", "6-7"}};
    for (int i = 0; i < 3; ++i) {
        if (i == 1 && !video) continue;
        snprintf(track, sizeof(track), "%s/streamid=%s", path, setups[i][0]);
        snprintf(transport, sizeof(transport), "Transport: RTP/AVP/TCP;unicast;interleaved=%s\r\n", setups[i][1]);
        assert(rtsp_request(fd, "SETUP", track, transport) == 200);
    }
    assert(rtsp_request(fd, "PLAY", path, "") == 200);
    assert(rtsp_request(fd, "GET_PARAMETER", path, "") == 200);
    int nodelay = 1; /* As go2rtc's connection: each packet leaves at once. */
    assert(setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &nodelay, sizeof(nodelay)) == 0);
    return fd;
}

/* An outdoor unit's view: the on-demand media loop. */
static void talk_pace_unit(char **argv) {
    const char *path = "/outdoor-units/21/video";
    bus("*8*66*21##");
    wait_event("door.opened", 1, NULL, 0);
    atomic_store(&station_busy, 0);
    atomic_store(&station_audio_port, talk_station_socket());
    int fd = talk_rtsp_client(path, true);
    talk_video_port = atomic_load(&scoped_port);
    talk_video_pt = 98;
    talk_audio_port = atomic_load(&ondemand_audio_port);
    talk_feed(fd, 6, argv);
    close(fd);
    wait_byes(1);
    close(talk_station_fd);
}

/* A ring that Home Assistant answered: the ring's media loop. */
static void talk_pace_ring(char **argv) {
    char offer[1024];
    const char *audio = strstr(station_sdp, "7078");
    snprintf(offer, sizeof(offer), "%.*s%d%s", (int)(audio - station_sdp), station_sdp, talk_station_socket(), audio + 4);
    bus("*8*1#1#4#21*11##");
    station_send("INVITE", 1, offer);
    wait_ring_code(183, 1);
    wait_event("doorbell.pressed", 1, NULL, 0);
    assert(c300x_video_doorbell_call_answer(runtime->video));
    wait_ring_code(200, 1);
    int fd = talk_rtsp_client("/doorbell", true);
    talk_video_port = atomic_load(&ring_video_port);
    talk_video_pt = 96;
    talk_audio_port = atomic_load(&ring_audio_port);
    assert(talk_video_port && talk_audio_port);
    talk_feed(fd, 6, argv);
    station_send("BYE", 2, NULL);
    close(fd);
    close(talk_station_fd);
}

/* A call with the home: its own loop, audio only. */
static void talk_pace_home(char **argv) {
    struct c300x_video_status current;
    atomic_store(&station_busy, 0);
    atomic_store(&station_audio_port, talk_station_socket());
    assert(c300x_video_home_call_start(runtime->video, 0));
    long long deadline = __real_c300x_monotonic_ms() + WAIT_MS;
    for (;;) {
        status(&current);
        if (current.home_call_answered) break;
        assert(__real_c300x_monotonic_ms() < deadline);
        usleep(5000);
    }
    int fd = talk_rtsp_client("/doorbell", false);
    talk_audio_port = atomic_load(&home_audio_port);
    assert(talk_audio_port);
    talk_feed(fd, 6, argv);
    c300x_video_home_call_stop(runtime->video);
    close(fd);
    close(talk_station_fd);
}
