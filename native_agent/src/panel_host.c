#include "panel_host.h"
#include "http_util.h"
#include "livecam.h"
#include "panel_access.h"
#include "time_util.h"

#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

void c300x_panel_init(struct c300x_panel *panel)
{
    memset(panel, 0, sizeof(*panel));
    c300x_command_job_init(&panel->child);
    c300x_livecam_plane_init(&panel->plane);
    c300x_panel_upload_init(&panel->upload);
    panel->control_fd = -1;
    panel->session_fd = -1;
    panel->last_exit = -1;
}

int c300x_panel_supported(const struct c300x_livecam *livecam)
{
    if (!c300x_panel_pinned_sha256()) return 0;
    if (livecam->panel.plane.local_alpha) return livecam->door_events && c300x_livecam_local_available();
    return c300x_livecam_supported(livecam);
}

int c300x_panel_active(const struct c300x_panel *panel)
{
    return panel->state == C300X_PANEL_ACTIVE;
}

const char *c300x_panel_state_name(const struct c300x_panel *panel)
{
    if (c300x_panel_offline(panel)) return "offline";
    return panel->state == C300X_PANEL_ACTIVE ? "active" : panel->state == C300X_PANEL_REQUESTED ? "requested" : "idle";
}

int c300x_panel_owns(const struct c300x_panel *panel, int fd)
{
    return fd >= 0 && (fd == panel->session_fd || c300x_panel_upload_owns(&panel->upload, fd));
}

void c300x_panel_preempt(struct c300x_panel *panel)
{
    if (panel->state == C300X_PANEL_REQUESTED) panel->state = C300X_PANEL_IDLE;
    if (panel->state == C300X_PANEL_ACTIVE) {
        panel->screen_held = 0;
        panel->sleep_until_ms = 0;
        c300x_command_job_terminate(&panel->child);
    }
}

void c300x_panel_door_frame(struct c300x_panel *panel, const char *frame)
{
    /* As for a live camera view: a call is set up or answered. */
    if (strncmp(frame, "*8*1#", 5) != 0 && strncmp(frame, "*8*2#", 5) != 0) return;
    c300x_panel_preempt(panel);
}

static int earlier(int timeout, int other)
{
    return timeout < 0 || (other >= 0 && other < timeout) ? other : timeout;
}

int c300x_panel_prepare(const struct c300x_panel *panel, struct pollfd *fds)
{
    int timeout = c300x_panel_upload_prepare(&panel->upload, &fds[0]);

    fds[3] = (struct pollfd){.fd = panel->control_fd, .events = POLLIN};
    if (c300x_panel_offline(panel)) {
        long long due = panel->next_keepalive_ms - c300x_monotonic_ms();
        timeout = earlier(timeout, due <= 0 ? 0 : (int)due);
    }
    timeout = earlier(timeout, c300x_command_job_prepare(&panel->child, &fds[1]));
    timeout = earlier(timeout, c300x_livecam_plane_prepare(&panel->plane, &fds[2]));
    if (panel->state == C300X_PANEL_REQUESTED) {
        long long left = panel->requested_until_ms - c300x_monotonic_ms();
        timeout = earlier(timeout, left <= 0 ? 0 : (int)left);
    }
    if (panel->sleep_until_ms) {
        long long left = panel->sleep_until_ms - c300x_monotonic_ms();
        return earlier(timeout, left <= 0 ? 0 : (int)left);
    }
    return panel->state == C300X_PANEL_ACTIVE && panel->child.pid <= 0 ? 0 : timeout;
}

static void finish_stream(struct c300x_panel *panel)
{
    char line[24];
    int rc = panel->child.exit_signal > 0 ? 128 + panel->child.exit_signal
        : panel->child.exit_status >= 0 ? panel->child.exit_status : 255;
    panel->last_exit = rc;
    if (panel->session_fd < 0) return;
    int len = snprintf(line, sizeof(line), "END %d\n", rc);

    set_socket_timeout(panel->session_fd, 1000);
    (void)send_all_bytes(panel->session_fd, line, (size_t)len);
    close_agent_socket(panel->session_fd);
    panel->session_fd = -1;
}

static void end_session(struct c300x_panel *panel)
{
    c300x_livecam_plane_disarm(&panel->plane);
    if (!c300x_livecam_video_busy()) c300x_livecam_video_blank();
    if (panel->control_fd >= 0) close(panel->control_fd);
    panel->control_fd = -1;
    finish_stream(panel);
    panel->state = C300X_PANEL_IDLE;
    panel->sleep_until_ms = 0;
}

void c300x_panel_hand_back(struct c300x_panel *panel)
{
    if (panel->state == C300X_PANEL_ACTIVE && panel->sleep_until_ms && panel->child.pid <= 0) {
        end_session(panel);
    }
}

void c300x_panel_tick(struct c300x_panel *panel, const struct pollfd *fds)
{
    c300x_panel_upload_tick(&panel->upload, &fds[0]);
    c300x_livecam_plane_tick(&panel->plane);
    if (panel->state == C300X_PANEL_REQUESTED && c300x_monotonic_ms() >= panel->requested_until_ms) {
        panel->state = C300X_PANEL_IDLE;
    }
    if (panel->state != C300X_PANEL_REQUESTED) panel->open_pending = 0;
    if (panel->open_pending && !c300x_livecam_plane_armed(&panel->plane)) {
        int alarm = panel->open_pending == 2;
        panel->open_pending = 0;
        panel->requested_until_ms = c300x_monotonic_ms() + C300X_PANEL_REQUEST_MS;
        if (panel->emit != NULL) {
            panel->emit(panel->emit_context, "display.panel_open", alarm ? "{\"alarm\":true}" : "{}");
        }
    }
    if (panel->state != C300X_PANEL_ACTIVE) {
        return;
    }
    c300x_command_job_tick(&panel->child);
    c300x_panel_control_tick(panel, &fds[3]);
    if (panel->child.pid > 0) {
        /* The station's own video, also one no bus frame told of, or a guard
         * that can no longer show the GUI. */
        if (c300x_livecam_video_busy() || !c300x_livecam_plane_armed(&panel->plane)) {
            c300x_panel_preempt(panel);
        }
        return;
    }
    /* Leave the GUI covered through the launcher's next two-second poll.
     * A call, lost guard or missing launcher must never strand the screen. */
    if (panel->screen_held && panel->child.exit_status == 5 && !panel->child.exit_signal &&
        !c300x_livecam_video_busy() && c300x_livecam_plane_armed(&panel->plane)) {
        long long now = c300x_monotonic_ms();
        if (!panel->sleep_until_ms) {
            finish_stream(panel);
            panel->sleep_until_ms = now + 2750;
        }
        if (now < panel->sleep_until_ms) return;
    }
    end_session(panel);
}

void c300x_panel_close(struct c300x_panel *panel)
{
    c300x_panel_upload_close(&panel->upload);
    if (panel->state == C300X_PANEL_ACTIVE) {
        if (panel->child.pid > 0) {
            c300x_command_job_close(&panel->child);
            panel->child.exit_status = -1;
            panel->child.exit_signal = SIGTERM;
        }
        end_session(panel);
    }
    c300x_livecam_plane_disarm(&panel->plane);
}
