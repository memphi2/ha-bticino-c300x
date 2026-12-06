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
