#ifndef C300X_PANEL_HOST_H
#define C300X_PANEL_HOST_H

#include "command_job.h"
#include "livecam_plane.h"
#include "panel_upload.h"

/* The upload's socket, the panel and the plane's guard. */
#define C300X_PANEL_POLL_FDS 4
/* After SIGTERM the panel has this long to restore the display. */
#define C300X_PANEL_TERM_GRACE_MS 2000
/* The display asked for the panel; Home Assistant has this long to come. */
#define C300X_PANEL_REQUEST_MS 10000

enum { C300X_PANEL_IDLE, C300X_PANEL_REQUESTED, C300X_PANEL_ACTIVE };

typedef void (*c300x_panel_event_fn)(void *context, const char *type, const char *data_json);

/* The smart home panel on the station display, C300X 1.7.19 and 2.0.2: a
 * program Home Assistant uploads and then talks to over an upgraded HTTP
 * connection, which becomes the program's stdin and stdout. It draws on the
 * video plane and makes the GUI's plane transparent itself; the agent keeps
 * the guard that shows the GUI again and ends the program for a door call. */
struct c300x_panel {
    struct c300x_command_job child;
    struct c300x_livecam_plane plane;
    struct c300x_panel_upload upload;
    int control_fd;
    long long next_keepalive_ms;
    int session_fd;   /* the agent's copy of the session's socket, else -1 */
    int state;
    int enabled;      /* Home Assistant's setting, in RAM only */
    int last_exit;    /* how the last session ended, -1 before the first */
    long long requested_until_ms;
    int screen_held;
    /* display.panel_open still to send, once the last panel's guard has
     * shown the GUI again: 1, or 2 for an alarm. */
    int open_pending;
    long long sleep_until_ms;
    char theme[16];
    c300x_panel_event_fn emit;
    void *emit_context;
};

struct c300x_livecam;

int c300x_panel_launch(struct c300x_panel *panel, char *argv[], char *env[]);
void c300x_panel_control_tick(struct c300x_panel *panel, const struct pollfd *control);
const char *c300x_panel_resume(struct c300x_livecam *livecam, int fd, const char *sha256);
int c300x_panel_offline(const struct c300x_panel *panel);
int c300x_panel_switch_protocol(int fd);
void c300x_panel_init(struct c300x_panel *panel);
int c300x_panel_supported(const struct c300x_livecam *livecam);
int c300x_panel_active(const struct c300x_panel *panel);
const char *c300x_panel_state_name(const struct c300x_panel *panel);
/* The agent no longer answers or closes this socket: the panel has it. */
int c300x_panel_owns(const struct c300x_panel *panel, int fd);
/* A panel that ended on its idle limit and still covers the GUI for the
 * launcher's next state read gives the display back now. */
void c300x_panel_hand_back(struct c300x_panel *panel);
/* The display asks for the panel: nonzero if Home Assistant was told. A
 * panel that is only handing the display back ends first. */
int c300x_panel_request(struct c300x_livecam *livecam, int alarm);
/* NULL once the session runs on fd (the agent has answered 101 and owns
 * the socket); otherwise the error, nothing sent. */
const char *c300x_panel_start(struct c300x_livecam *livecam, int fd, const char *sha256);
/* SIGTERM to the panel, SIGKILL after the grace period. */
void c300x_panel_preempt(struct c300x_panel *panel);
void c300x_panel_door_frame(struct c300x_panel *panel, const char *frame);
int c300x_panel_prepare(const struct c300x_panel *panel, struct pollfd *fds);
void c300x_panel_tick(struct c300x_panel *panel, const struct pollfd *fds);
void c300x_panel_close(struct c300x_panel *panel);

#endif
