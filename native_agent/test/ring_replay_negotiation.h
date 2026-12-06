/* Individual RTSP clients choose tracks; the SIP answer, not that choice,
 * tells whether the outdoor unit has a camera. Included by ring_replay_test.c. */
static int neg_setup(int fd, const char *path, int track, int channel) {
    char uri[128], transport[80];
    snprintf(uri, sizeof(uri), "%s/streamid=%d", path, track);
    snprintf(transport, sizeof(transport), "Transport: RTP/AVP/TCP;unicast;interleaved=%d-%d\r\n",
             channel, channel + 1);
    return rtsp_request(fd, "SETUP", uri, transport);
}

static void scoped_neg_first_audio(bool declines) {
    const char *unit = "/outdoor-units/23/video", *camera = "/cameras/tvcc_21_2/video";
    atomic_store(&station_busy, 0);
    /* No receive track on the unit, or audio without video on a camera, cannot start a dialog. */
    const char *paths[] = {unit, camera};
    for (int i = 0; i < 2; ++i) {
        int fd = rtsp_open();
        assert(rtsp_request(fd, "DESCRIBE", paths[i], "") == 200);
        assert(neg_setup(fd, paths[i], i ? 0 : 2, 0) == 200);
        assert(rtsp_request(fd, "PLAY", paths[i], "") == 404);
        close(fd);
        wait_disconnects(i + 1);
    }
    assert(!atomic_load(&ondemand_invites));

    int fd = rtsp_open();
    assert(rtsp_request(fd, "DESCRIBE", unit, "") == 200 && strstr(rtsp_response, "m=video "));
    assert(neg_setup(fd, unit, 0, 0) == 200);
    if (declines) assert(neg_setup(fd, unit, 2, 4) == 200);
    atomic_store(&decline_video, declines);
    atomic_store(&withhold_video, 1);
    assert(rtsp_request(fd, "PLAY", unit, "") == 200);
    rtsp_playing(fd, unit);
    expect_log("I23");
    if (!declines) send_video(atomic_load(&scoped_port), 98, 0x21);
    expect_audio_run(&fd, 1, 0x52, 2);
    char data[4096];
    assert(calls_api("GET", "/api/v1/outdoor-units", "", data, sizeof(data)) == 200);
    const char *row = strstr(data, "\"id\":\"23\"");
    assert(row && strstr(row, declines ? "\"video\":false" : "\"video\":true"));
    close(fd);
    wait_byes(1);
}

/* A station or same-unit listener arriving after the SIP answer inherits
 * the dialog's receive tracks, but never its owner's microphone. */
static void scoped_neg_late_listener(void) {
    const char *unit = "/outdoor-units/23/video";
    atomic_store(&station_busy, 0);
    atomic_store(&decline_video, 1);
    int clients[3] = {rtsp_open(), -1, -1};
    join_play(clients[0], unit, false);
    const char *paths[] = {unit, "/doorbell"};
    for (int i = 0; i < 2; ++i) {
        int fd = clients[i + 1] = rtsp_open();
        assert(rtsp_request(fd, "DESCRIBE", paths[i], "") == 200);
        assert(strstr(rtsp_response, "a=control:streamid=0\r\n") && !strstr(rtsp_response, "m=video ")
               && !strstr(rtsp_response, "streamid=2") && !strstr(rtsp_response, "sendonly"));
        assert(neg_setup(fd, paths[i], 1, 2) == 461 && neg_setup(fd, paths[i], 2, 4) == 461);
        assert(neg_setup(fd, paths[i], 0, 0) == 200);
        assert(rtsp_request(fd, "PLAY", paths[i], "") == 200 && strstr(rtsp_response, "/streamid=0;"));
        rtsp_playing(fd, paths[i]);
    }
    expect_audio_run(clients, 3, 0x62, 3);
    close(clients[1]);
    wait_disconnects(1);
    int video = rtsp_open();
    assert(rtsp_request(video, "DESCRIBE", "/doorbell-video", "") == 453);
    assert(strstr(rtsp_response, "X-C300X-Refusal: incompatible_path"));
    close(video);
    close(clients[0]);
    wait_byes(1);
    unsigned char byte;
    assert(recv(clients[2], &byte, 1, 0) == 0);
    close(clients[2]);
}

/* The reverse case: the first client's SDP was audio only, but SIP accepted
 * video. A late listener can select it without sending it to the owner. */
static void scoped_neg_late_camera(void) {
    const char *unit = "/outdoor-units/23/video";
    atomic_store(&station_busy, 0);
    int clients[] = {rtsp_open(), -1};
    assert(rtsp_request(clients[0], "DESCRIBE", unit, "") == 200 && !strstr(rtsp_response, "m=video "));
    assert(neg_setup(clients[0], unit, 0, 0) == 200 && rtsp_request(clients[0], "PLAY", unit, "") == 200);
    rtsp_playing(clients[0], unit);
    clients[1] = rtsp_open();
    join_play(clients[1], unit, true);
    send_video_payload(atomic_load(&scoped_port), 98, 2, (const unsigned char[]){0x65, 0x23}, 2, false);
    expect_video(clients[1], 0x23);
    expect_audio_run(clients, 2, 0x67, 2);
    close(clients[0]);
    wait_byes(1);
    close(clients[1]);
}
