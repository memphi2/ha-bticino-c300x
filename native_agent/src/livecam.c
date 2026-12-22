#include "livecam.h"
#include "dashboard_touch.h"
#include "device_profile.h"
#include "time_util.h"

#include <stdio.h>
#include <string.h>

/* The display page says at least this often that the view is still shown. */
#define ALIVE_MS 10000
/* From the start to the first key frame in the player. */
#define PICTURE_MS 10000
/* From that key frame to a picture on the video plane, if none is seen there. */
#define SHOWN_MS 2000

void c300x_livecam_init(struct c300x_livecam *livecam)
{
    memset(livecam, 0, sizeof(*livecam));
    c300x_livecam_rtsp_init(&livecam->rtsp);
    c300x_livecam_player_init(&livecam->player);
    c300x_livecam_plane_init(&livecam->plane);
    c300x_panel_init(&livecam->panel);
    livecam->panel.plane.local_alpha = c300x_device_local_alpha_panel();
    livecam->result = "";
}

/* Stock 1.7.19 and 2.0.2, which the profile knows as the firmware with two
 * camera qualities: the plane setup, the pipeline and the tools were tried on
 * 1.7.19 and are the same files on 2.0.2. Not 3.0.x, not the C100X. */
static int station_known(void)
{
    return c300x_device_camera_has_dual_quality();
}

void c300x_livecam_take_over(void)
{
    if (station_known()) c300x_livecam_plane_recover();
    else if (c300x_device_local_alpha_panel()) c300x_livecam_local_recover();
}

int c300x_livecam_supported(const struct c300x_livecam *livecam)
{
    /* Without the door entry events a view could not give way to a call. */
    return station_known() && livecam->door_events && c300x_livecam_player_available()
        && c300x_livecam_plane_available();
}

int c300x_livecam_id_valid(const char *id)
{
    size_t len = strlen(id);
    return len > 0 && len < C300X_LIVECAM_ID_LEN
        && strspn(id, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-") == len;
}

static int find(const struct c300x_livecam *livecam, const char *id)
{
    for (int i = 0; i < C300X_LIVECAM_CAMERAS; i++) {
        if (strcmp(livecam->cameras[i].id, id) == 0) {
            return i;
        }
    }
    return -1;
}

void c300x_livecam_stop(struct c300x_livecam *livecam, const char *result)
{
    int viewing = livecam->state != C300X_LIVECAM_IDLE;

    /* The GUI first: whatever follows, it is visible again. */
    c300x_livecam_plane_disarm(&livecam->plane);
    if (livecam->touch_view[0]) {
        c300x_dashboard_touch_end(livecam->touch_view);
        livecam->touch_view[0] = '\0';
    }
    c300x_livecam_rtsp_close(&livecam->rtsp);
    c300x_livecam_player_stop(&livecam->player);
    if (!viewing) {
        return;
    }
    /* No last picture stays behind the station's own pages; a video the
     * station has started itself by now is left alone. */
    if (!c300x_livecam_video_busy()) {
        c300x_livecam_video_blank();
    }
    livecam->state = C300X_LIVECAM_IDLE;
    livecam->camera[0] = '\0';
    livecam->result = result;
}

int c300x_livecam_set_camera(struct c300x_livecam *livecam, const char *id, const char *url,
    const char **error)
{
    int slot = c300x_livecam_id_valid(id) ? find(livecam, id) : -1;

    *error = "invalid_id";
    if (!c300x_livecam_id_valid(id)) {
        return 0;
    }
    *error = "invalid_url";
    if (url[0] != '\0' && !c300x_livecam_url_valid(url)) {
        return 0;
    }
    *error = "full";
    if (slot < 0 && url[0] != '\0' && (slot = find(livecam, "")) < 0) {
        return 0;
    }
    if (slot < 0) {
        return 1;
    }
    /* A view of the camera's old address does not go on. */
    if (strcmp(livecam->camera, id) == 0 && strcmp(livecam->cameras[slot].url, url) != 0) {
        c300x_livecam_stop(livecam, "stopped");
    }
    snprintf(livecam->cameras[slot].id, sizeof(livecam->cameras[slot].id), "%s", url[0] != '\0' ? id : "");
    snprintf(livecam->cameras[slot].url, sizeof(livecam->cameras[slot].url), "%s", url);
    return 1;
}

int c300x_livecam_start(struct c300x_livecam *livecam, const char *id, int alpha, const char **error)
{
    int slot = c300x_livecam_id_valid(id) ? find(livecam, id) : -1;
    long long now = c300x_monotonic_ms();

    *error = "unsupported";
    if (!c300x_livecam_supported(livecam)) {
        return 0;
    }
    *error = "unknown_camera";
    if (slot < 0) {
        return 0;
    }
    *error = "device_busy";
    if (c300x_livecam_video_busy() || c300x_panel_active(&livecam->panel)) {
        return 0;
    }
    c300x_livecam_stop(livecam, "replaced");
    *error = "plane_failed";
    if (alpha && !c300x_livecam_plane_arm(&livecam->plane)) {
        return 0;
    }
    /* What the first picture is told from, and nothing old shows before it. */
    c300x_livecam_video_blank();
    *error = "player_failed";
    int paired = !strcmp(id,"ha_dashboard") && livecam->media.still_port;
    if (!c300x_livecam_player_start(&livecam->player)
        || !c300x_livecam_rtsp_open_pair(&livecam->rtsp, livecam->cameras[slot].url, c300x_livecam_player_unit,
            &livecam->player,paired ? livecam->media.id : NULL,paired ? livecam->media.key : NULL)) {
        *error = c300x_livecam_player_running(&livecam->player) ? livecam->rtsp.error : *error;
        c300x_livecam_stop(livecam, "");
        return 0;
    }
    livecam->state = C300X_LIVECAM_STARTING;
    livecam->alpha = alpha;
    livecam->alive_until_ms = now + ALIVE_MS;
    livecam->picture_by_ms = now + PICTURE_MS;
    livecam->shown_by_ms = 0;
    livecam->result = "";
    snprintf(livecam->camera, sizeof(livecam->camera), "%s", id);
    return 1;
}

void c300x_livecam_keep_alive(struct c300x_livecam *livecam)
{
    if (livecam->state != C300X_LIVECAM_IDLE) {
        livecam->alive_until_ms = c300x_monotonic_ms() + ALIVE_MS;
    }
}

void c300x_livecam_door_frame(struct c300x_livecam *livecam, const char *frame)
{
    /* A call is set up (ring, intercom, camera view) or answered: the
     * station's own video and pages follow within the second. */
    c300x_panel_door_frame(&livecam->panel, frame);
    if (livecam->state != C300X_LIVECAM_IDLE
        && (strncmp(frame, "*8*1#", 5) == 0 || strncmp(frame, "*8*2#", 5) == 0)) {
        c300x_livecam_stop(livecam, "preempted");
    }
}

int c300x_livecam_prepare(const struct c300x_livecam *livecam, struct pollfd *fds)
{
    int timeout = c300x_livecam_rtsp_prepare(&livecam->rtsp, &fds[0]);
    int player = c300x_livecam_player_prepare(&livecam->player, &fds[1]);
    int guard = c300x_livecam_plane_prepare(&livecam->plane, &fds[2]);
    int panel = c300x_panel_prepare(&livecam->panel, &fds[3]);

    timeout = timeout < 0 || (player >= 0 && player < timeout) ? player : timeout;
    timeout = timeout < 0 || (guard >= 0 && guard < timeout) ? guard : timeout;
    timeout = timeout < 0 || (panel >= 0 && panel < timeout) ? panel : timeout;
    return livecam->state != C300X_LIVECAM_IDLE && (timeout < 0 || timeout > 100) ? 100 : timeout;
}

void c300x_livecam_tick(struct c300x_livecam *livecam, const struct pollfd *fds)
{
    long long now = c300x_monotonic_ms();

    c300x_livecam_plane_tick(&livecam->plane);
    c300x_livecam_player_tick(&livecam->player);
    c300x_livecam_rtsp_tick(&livecam->rtsp, &fds[0]);
    c300x_panel_tick(&livecam->panel, &fds[3]);
    if (livecam->state == C300X_LIVECAM_IDLE) {
        return;
    }
    if (c300x_livecam_video_busy()) {
        /* The station plays a video of its own, also one no bus frame told of. */
        c300x_livecam_stop(livecam, "preempted");
    } else if (now >= livecam->alive_until_ms) {
        c300x_livecam_stop(livecam, "abandoned");
    } else if (!c300x_livecam_rtsp_active(&livecam->rtsp)) {
        c300x_livecam_stop(livecam, livecam->rtsp.error);
    } else if (!c300x_livecam_player_running(&livecam->player)) {
        c300x_livecam_stop(livecam, "player_failed");
    } else if (livecam->alpha && !c300x_livecam_plane_armed(&livecam->plane)) {
        c300x_livecam_stop(livecam, "plane_failed");
    } else if (livecam->state == C300X_LIVECAM_STARTING && livecam->player.key_frames == 0) {
        if (now >= livecam->picture_by_ms) {
            c300x_livecam_stop(livecam, "no_picture");
        }
    } else if (livecam->state == C300X_LIVECAM_STARTING) {
        livecam->shown_by_ms = livecam->shown_by_ms != 0 ? livecam->shown_by_ms : now + SHOWN_MS;
        if (c300x_livecam_video_seen() || now >= livecam->shown_by_ms) {
            /* Only now, with a picture behind it, does the GUI give way. */
            if (livecam->alpha && !c300x_livecam_plane_hide(&livecam->plane)) {
                c300x_livecam_stop(livecam, "plane_failed");
            } else {
                livecam->state = C300X_LIVECAM_PLAYING;
            }
        }
    }
}

void c300x_livecam_close(struct c300x_livecam *livecam)
{
    c300x_panel_close(&livecam->panel);
    c300x_livecam_stop(livecam, "stopped");
}
