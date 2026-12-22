#include "http_panel.h"
#include "http_auth.h"
#include "http_util.h"
#include "panel_access.h"
#include "time_util.h"

#include <fcntl.h>
#include <string.h>
#include <strings.h>

/* The program runs in its directory, which holds whatever it brings along. */
static const char SESSION_SCRIPT[] = "cd \"$1\" && exec ./panel \"$2\"";
static const char UPGRADE[] =
    "HTTP/1.1 101 Switching Protocols\r\nUpgrade: c300x-panel\r\nConnection: Upgrade\r\n\r\n";

int c300x_panel_switch_protocol(int fd)
{
    return send_all_bytes(fd, UPGRADE, sizeof(UPGRADE) - 1);
}

/* Connection is a list of tokens; one of them is "upgrade". */
static int connection_upgrade(const char *value)
{
    while (*value != '\0') {
        size_t len;
        value += strspn(value, " \t,");
        len = strcspn(value, " \t,");
        if (len == 7 && strncasecmp(value, "upgrade", 7) == 0) return 1;
        value += len;
    }
    return 0;
}

int c300x_panel_upgrade(const struct request *request, const char *protocol)
{
    char upgrade[32], connection[128];
    return header_value(request, "upgrade", upgrade, sizeof(upgrade)) && !strcasecmp(upgrade, protocol)
        && header_value(request, "connection", connection, sizeof(connection)) && connection_upgrade(connection);
}

/* No live camera view, not even one whose guard still restores the GUI. */
static int view_idle(const struct c300x_livecam *livecam)
{
    return livecam->state == C300X_LIVECAM_IDLE && !c300x_livecam_plane_armed(&livecam->plane);
}

int c300x_panel_request(struct c300x_livecam *livecam, int alarm)
{
    struct c300x_panel *panel = &livecam->panel;

    /* "Open Smart Home on display" just as the last panel closed on its
     * idle limit: the next one, not the screen's sleep. */
    c300x_panel_hand_back(panel);
    if (!c300x_panel_supported(livecam) || !panel->enabled || panel->state == C300X_PANEL_ACTIVE
        || !view_idle(livecam) || c300x_livecam_video_busy() || !c300x_panel_pinned_binary(&panel->upload)) {
        return 0;
    }
    panel->state = C300X_PANEL_REQUESTED;
    panel->requested_until_ms = c300x_monotonic_ms() + C300X_PANEL_REQUEST_MS;
    /* The last panel's guard still shows the GUI again: the next one can
     * only take the screen after it, so Home Assistant is asked then. */
    panel->open_pending = c300x_livecam_plane_armed(&panel->plane) ? 1 + !!alarm : 0;
    if (panel->open_pending) return 1;
    if (panel->emit != NULL) {
        panel->emit(panel->emit_context, "display.panel_open", alarm ? "{\"alarm\":true}" : "{}");
    }
    return 1;
}

const char *c300x_panel_start(struct c300x_livecam *livecam, int fd, const char *sha256)
{
    struct c300x_panel *panel = &livecam->panel;
    char *argv[] = {"/bin/sh", "-c", (char *)SESSION_SCRIPT, "c300x-panel", (char *)c300x_panel_dir(),
        panel->plane.local_alpha ? "--live-local" : "--live", NULL};
    char *env[C300X_PANEL_ENV_MAX], theme[sizeof(C300X_PANEL_THEME_KEY) + sizeof(panel->theme)];
    const char *binary;
    int flags;

    if (!c300x_panel_supported(livecam)) return "panel_unsupported";
    if (panel->state == C300X_PANEL_ACTIVE) return "panel_busy";
    /* A cancelled request may still have an HA session on its way. */
    if (panel->state == C300X_PANEL_IDLE && panel->requested_until_ms > c300x_monotonic_ms()) {
        return "panel_busy";
    }
    binary = c300x_panel_binary(&panel->upload);
    if (binary == NULL || strcmp(binary, sha256) != 0) return "panel_binary_mismatch";
    if (!c300x_panel_pinned_binary(&panel->upload)) return "panel_digest_not_allowed";
    if (!view_idle(livecam)) return "panel_livecam_active";
    if (c300x_livecam_video_busy()) return "panel_video_busy";
    /* The theme only for the request it came with. */
    c300x_panel_session_env(env, theme, sizeof(theme), panel->state == C300X_PANEL_REQUESTED ? panel->theme : "");
    /* The guard before anything else: the program hides the GUI itself. */
    if (!c300x_livecam_plane_arm(&panel->plane) || !c300x_livecam_plane_mark(&panel->plane)) {
        c300x_livecam_plane_disarm(&panel->plane);
        return "panel_plane_failed";
    }
    if (!c300x_panel_switch_protocol(fd)) {
        c300x_livecam_plane_disarm(&panel->plane);
        return "panel_send_failed";
    }
    /* The program reads and writes as it likes: no deadline, no O_NONBLOCK. */
    set_socket_timeout(fd, 0);
    flags = fcntl(fd, F_GETFL);
    if (flags >= 0) (void)fcntl(fd, F_SETFL, flags & ~O_NONBLOCK);
    set_fd_cloexec(fd);
    panel->screen_held = panel->state == C300X_PANEL_REQUESTED;
    panel->session_fd = fd;
    panel->requested_until_ms = 0;
    panel->state = C300X_PANEL_ACTIVE;
    if (c300x_panel_launch(panel, argv, env)) {
        panel->child.term_grace_ms = C300X_PANEL_TERM_GRACE_MS;
    } else {
        /* Ended at the next turn, as a shell that found no program. */
        panel->child.exit_status = 127;
        panel->child.exit_signal = 0;
    }
    return NULL;
}
