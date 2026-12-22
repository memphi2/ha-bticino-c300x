#ifndef C300X_LIVECAM_H
#define C300X_LIVECAM_H

#include "livecam_plane.h"
#include "livecam_player.h"
#include "livecam_rtsp.h"
#include "panel_host.h"

#define C300X_LIVECAM_CAMERAS 8
#define C300X_LIVECAM_ID_LEN 64
/* The camera's connection, the player and the guard, then the panel's. */
#define C300X_LIVECAM_POLL_FDS (3 + C300X_PANEL_POLL_FDS)

enum { C300X_LIVECAM_IDLE, C300X_LIVECAM_STARTING, C300X_LIVECAM_PLAYING };

/* A camera's live video on the station display, C300X 1.7.19 and 2.0.2:
 * Home Assistant names the cameras, the display page starts and ends a view
 * and says every few seconds that it is still shown. */
struct c300x_livecam {
    const struct c300x_config *config;
    struct c300x_dashboard_media { char id[32], key[65], host[16]; int still_port; } media;
    struct c300x_livecam_rtsp rtsp;
    struct c300x_livecam_player player;
    struct c300x_livecam_plane plane;
    struct c300x_panel panel; /* never shown at the same time as a view */
    struct {
        char id[C300X_LIVECAM_ID_LEN];
        char url[C300X_LIVECAM_URL_LEN]; /* may hold a password: never sent back */
    } cameras[C300X_LIVECAM_CAMERAS];
    int state;
    int alpha;        /* the agent makes the video visible; else the page does */
    int door_events;  /* the agent hears door calls and can give way to them */
    long long alive_until_ms;
    long long picture_by_ms; /* a view without a picture ends then */
    long long shown_by_ms;   /* the first picture counts as drawn then at the latest */
    char camera[C300X_LIVECAM_ID_LEN];
    char touch_view[33];     /* Page 0 GUI lifecycle, empty for an unbound view */
    const char *result;      /* why the last view ended, "" before the first end */
};

void c300x_livecam_init(struct c300x_livecam *livecam);
/* Once this agent is the one that serves the station: a GUI that an agent
 * before it left invisible is shown again. */
void c300x_livecam_take_over(void);
int c300x_livecam_supported(const struct c300x_livecam *livecam);
int c300x_livecam_id_valid(const char *id);
/* Names a camera or, with an empty address, forgets it. */
int c300x_livecam_set_camera(struct c300x_livecam *livecam, const char *id, const char *url,
    const char **error);
int c300x_livecam_start(struct c300x_livecam *livecam, const char *id, int alpha, const char **error);
void c300x_livecam_keep_alive(struct c300x_livecam *livecam);
void c300x_livecam_stop(struct c300x_livecam *livecam, const char *result);
/* Every frame of the door entry bus: a call takes the display at once. */
void c300x_livecam_door_frame(struct c300x_livecam *livecam, const char *frame);
int c300x_livecam_prepare(const struct c300x_livecam *livecam, struct pollfd *fds);
void c300x_livecam_tick(struct c300x_livecam *livecam, const struct pollfd *fds);
void c300x_livecam_close(struct c300x_livecam *livecam);

#endif
