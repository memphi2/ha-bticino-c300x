/* The ring preview's silent audio track, seen by its RTSP clients while the
 * station sends ring video: one client that sets up video and audio (as
 * HomeKit's ffmpeg with sound on), one that sets up video only (as the card
 * through go2rtc). The rows go to stdout; tests/test_native_ring_preview_audio.py
 * reads them. Part of ring_replay_test.c. */

static long long preview_now_us(void) {
    struct timespec now;
    assert(clock_gettime(CLOCK_MONOTONIC, &now) == 0);
    return now.tv_sec * 1000000LL + now.tv_nsec / 1000;
}

/* One interleaved frame; false at the end of the connection. */
static bool preview_frame(int fd, int *channel, unsigned char *data, size_t cap, size_t *len) {
    unsigned char head[4];
    if (recv(fd, head, sizeof(head), MSG_WAITALL) != (ssize_t)sizeof(head)) return false;
    assert(head[0] == '$');
    *channel = head[1];
    *len = (size_t)head[2] << 8 | head[3];
    assert(*len <= cap);
    return recv(fd, data, *len, MSG_WAITALL) == (ssize_t)*len;
}

static void preview_ring_video(unsigned *ts) {
    *ts += 3600;
    send_video_payload(atomic_load(&ring_video_port), 96, *ts, red_idr, sizeof(red_idr), false);
}

/* Reads both clients for ms while the station sends 25 pictures a second. */
static void preview_read(int both, int video_only, int ms, unsigned *ts, const char *phase) {
    long long end = preview_now_us() + ms * 1000LL, next_video = 0;
    for (;;) {
        long long now = preview_now_us();
        if (now >= end) break;
        if (ts && now >= next_video) {
            preview_ring_video(ts);
            next_video = now + 40000;
        }
        struct pollfd fds[2] = {{.fd = both, .events = POLLIN}, {.fd = video_only, .events = POLLIN}};
        if (poll(fds, 2, 5) <= 0) continue;
        for (int i = 0; i < 2; ++i) {
            if (fds[i].fd < 0 || !(fds[i].revents & (POLLIN | POLLHUP | POLLERR))) continue;
            unsigned char data[2048];
            int channel;
            size_t len;
            long long at = preview_now_us();
            if (!preview_frame(fds[i].fd, &channel, data, sizeof(data), &len)) {
                printf("closed %s %s\n", i ? "video_only" : "both", phase);
                if (i) video_only = -1; else both = -1;
                continue;
            }
            bool silent = len == 172;
            for (size_t k = 12; silent && k < len; ++k) silent = data[k] == 0xff;
            printf("rx %s %s %d %lld %u %u %u %d %d %zu %d\n", phase, i ? "video_only" : "both", channel, at,
                   (unsigned)data[2] << 8 | data[3], rtp_timestamp(data),
                   (unsigned)data[8] << 24 | (unsigned)data[9] << 16 | (unsigned)data[10] << 8 | data[11],
                   data[1] & 0x7f, data[1] >> 7, len - 12, silent);
        }
    }
}

static void ring_preview_silence(void) {
    char id[32], path[96], track[128], aggregate[100];
    int station_preview;
    unsigned ts = 0;
    ring_with_caller(id, &station_preview);
    snprintf(path, sizeof(path), "/ring-preview/%s/20", id);
    snprintf(aggregate, sizeof(aggregate), "%s/", path);

    int both = rtsp_open();
    assert(rtsp_request(both, "DESCRIBE", path, "Accept: application/sdp\r\n") == 200);
    const char *video = strstr(rtsp_response, "m=video 0 RTP/AVP 96\r\n");
    const char *audio = strstr(rtsp_response, "m=audio 0 RTP/AVP 0\r\na=rtpmap:0 PCMU/8000\r\na=control:streamid=0\r\n");
    assert(video && audio && video < audio && strstr(video, "a=control:streamid=1\r\n") < audio);
    assert(!strstr(rtsp_response, "sendonly") && !strstr(rtsp_response, "streamid=2"));
    /* ffmpeg asks for UDP first and takes TCP after the refusal. */
    snprintf(track, sizeof(track), "%sstreamid=1", aggregate);
    assert(rtsp_request(both, "SETUP", track, "Transport: RTP/AVP/UDP;unicast;client_port=5000-5001\r\n") == 461);
    assert(rtsp_request(both, "SETUP", track, "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n") == 200);
    assert(strstr(rtsp_response, "interleaved=0-1;ssrc=1A2B3C4D\r\n"));
    snprintf(track, sizeof(track), "%sstreamid=0", aggregate);
    assert(rtsp_request(both, "SETUP", track, "Transport: RTP/AVP/TCP;unicast;interleaved=2-3\r\n") == 200);
    const char *ssrc = strstr(rtsp_response, "interleaved=2-3;ssrc=");
    assert(ssrc && !strstr(ssrc, "ssrc=1A2B3C4D"));
    printf("setup_ssrc %.8s\n", ssrc + strlen("interleaved=2-3;ssrc="));
    assert(rtsp_request(both, "PLAY", aggregate, "Range: npt=0.000-\r\n") == 200);
    rtsp_playing(both, aggregate);

    int video_only = rtsp_open();
    assert(rtsp_request(video_only, "DESCRIBE", path, "Accept: application/sdp\r\n") == 200);
    snprintf(track, sizeof(track), "%sstreamid=1", aggregate);
    assert(rtsp_request(video_only, "SETUP", track, "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n") == 200);
    assert(rtsp_request(video_only, "PLAY", aggregate, "Range: npt=0.000-\r\n") == 200);
    rtsp_playing(video_only, aggregate);

    preview_read(both, video_only, 4000, &ts, "ringing");
    /* Home Assistant answers: the preview ends as before, its silence with it. */
    call_api_action(id, "answer", 200);
    wait_ring_code(200, 1);
    printf("answered %lld\n", preview_now_us());
    preview_read(both, video_only, 1500, NULL, "answered");
    fflush(stdout);
    station_send("BYE", 2, NULL);
    close(both);
    close(video_only);
    close(station_preview);
}

/* An outside player against the ring preview: the case prints its URL and
 * keeps the ring's video going until a line arrives on stdin. */
static void ring_preview_player(void) {
    char id[32];
    int station_preview;
    unsigned ts = 0;
    ring_with_caller(id, &station_preview);
    printf("rtsp_url rtsp://127.0.0.1:%u/ring-preview/%s/20\n", rtsp_port, id);
    fflush(stdout);
    long long end = preview_now_us() + 30000000LL;
    for (;;) {
        struct pollfd input = {.fd = 0, .events = POLLIN};
        if (poll(&input, 1, 40) > 0 || preview_now_us() >= end) break;
        preview_ring_video(&ts);
        char drain[4096];
        while (recv(station_preview, drain, sizeof(drain), MSG_DONTWAIT) > 0) {}
    }
    station_send("CANCEL", 1, NULL);
    wait_ring_code(200, 1);
    close(station_preview);
}
