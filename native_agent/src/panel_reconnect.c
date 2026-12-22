#include "livecam.h"
#include "http_util.h"
#include "panel_access.h"
#include "time_util.h"

#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

/* Only this child inherits the other end. No address or public listener. */
int c300x_panel_launch(struct c300x_panel *panel, char *argv[], char *env[])
{
    int pair[2];
    if (socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC | SOCK_NONBLOCK, 0, pair)) return 0;
    int ok = c300x_command_job_start_socket_env(&panel->child, argv[0], argv, panel->session_fd, pair[1], env);
    close(pair[1]);
    if (ok) panel->control_fd = pair[0];
    else close(pair[0]);
    return ok;
}

int c300x_panel_offline(const struct c300x_panel *panel)
{
    return c300x_panel_active(panel) && panel->control_fd >= 0 && panel->session_fd < 0
        && panel->child.pid > 0 && !panel->child.kill_ms;
}

void c300x_panel_control_tick(struct c300x_panel *panel, const struct pollfd *control)
{
    int fd = panel->control_fd;
    if (fd < 0) return;
    if (panel->child.pid <= 0 || (control->fd == fd && (control->revents & (POLLERR | POLLHUP | POLLNVAL)))) {
        close(fd);
        panel->control_fd = -1;
        return;
    }
    if (control->fd == fd && (control->revents & POLLIN)) {
        char msg;
        if (recv(fd, &msg, 1, MSG_DONTWAIT) == 1 && msg == 'D' && panel->session_fd >= 0) {
            shutdown(panel->session_fd, SHUT_RDWR);
            close_agent_socket(panel->session_fd);
            panel->session_fd = -1;
            panel->next_keepalive_ms = 0;
        }
    }
    if (c300x_panel_offline(panel)) {
        long long now = c300x_monotonic_ms();
        if (now >= panel->next_keepalive_ms) {
            panel->next_keepalive_ms = now + 1000;
            if (send(fd, "K", 1, MSG_NOSIGNAL) != 1) c300x_panel_preempt(panel);
        }
    }
}

static int pass_stream(int control, int fd)
{
    union { struct cmsghdr align; char data[CMSG_SPACE(sizeof(int))]; } buf = {0};
    char byte = 'R';
    struct iovec iov = {&byte, 1};
    struct msghdr msg = {.msg_iov = &iov, .msg_iovlen = 1,
        .msg_control = buf.data, .msg_controllen = sizeof(buf.data)};
    struct cmsghdr *rights = CMSG_FIRSTHDR(&msg);
    rights->cmsg_level = SOL_SOCKET;
    rights->cmsg_type = SCM_RIGHTS;
    rights->cmsg_len = CMSG_LEN(sizeof(fd));
    memcpy(CMSG_DATA(rights), &fd, sizeof(fd));
    return sendmsg(control, &msg, MSG_NOSIGNAL) == 1;
}

const char *c300x_panel_resume(struct c300x_livecam *livecam, int fd, const char *sha256)
{
    struct c300x_panel *panel = &livecam->panel;
    if (!c300x_panel_offline(panel)) return c300x_panel_active(panel) ? "panel_busy" : "panel_closed";
    if (!c300x_panel_supported(livecam) || !c300x_livecam_plane_armed(&panel->plane)
        || c300x_livecam_video_busy()) return "panel_unavailable";
    if (!c300x_panel_pinned_binary(&panel->upload) ||
        strcmp(c300x_panel_binary(&panel->upload), sha256)) return "panel_binary_mismatch";
    if (!c300x_panel_switch_protocol(fd)) return "panel_send_failed";
    set_socket_timeout(fd, 0);
    set_fd_cloexec(fd);
    panel->session_fd = fd;
    /* After 101 the agent owns the stream even if the child has just exited. */
    if (!pass_stream(panel->control_fd, fd)) c300x_panel_preempt(panel);
    return NULL;
}
