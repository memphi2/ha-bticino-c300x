#include "http_panel.h"
#include "announce.h"
#include "announce_device.h"
#include "announce_file.h"
#include "http_calls.h"
#include "http_util.h"
#include "panel_access.h"
#include "time_util.h"

#include <errno.h>
#include <fcntl.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

static int active(const struct c300x_panel *panel)
{
    return c300x_panel_active(panel) && panel->session_fd >= 0 && panel->child.pid > 0 && !panel->child.kill_ms;
}

/* The same job and gain as a 50% announcement. The private socket carries
 * PCM to stdin and the ordinary gain/started messages back to job_tick. */
static int start(struct c300x_announce *sound)
{
    char *argv[] = {"/bin/sh", "-c", (char *)c300x_announce_play_script(), "c300x-announce",
        (char *)c300x_announce_file(), "47", "live", NULL};
    int pair[2], limit = 8192;

    if (socketpair(AF_UNIX, SOCK_STREAM, 0, pair) != 0) return 0;
    set_fd_cloexec(pair[0]);
    if (fcntl(pair[0], F_SETFL, O_NONBLOCK) < 0
        || setsockopt(pair[0], SOL_SOCKET, SO_SNDBUF, &limit, sizeof(limit)) < 0
        || !c300x_command_job_start_socket(&sound->job, argv[0], argv, pair[1])) {
        close(pair[0]);
        close(pair[1]);
        return 0;
    }
    close(pair[1]);
    sound->job.output_fd = pair[0];
    sound->live = 1;
    sound->audio_progress_ms = c300x_monotonic_ms();
    sound->job.deadline_ms = sound->audio_progress_ms + 3600000;
    sound->gain = -1;
    sound->result = "";
    return 1;
}

int c300x_http_panel_audio(struct c300x_announce *sound, const struct c300x_livecam *livecam,
    struct c300x_call_hub *calls, int fd, const struct request *request)
{
    const struct c300x_panel *panel = &livecam->panel;
    static const char reply[] =
        "HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: c300x-audio\r\n\r\n";

    if (strcmp(request->path, "/api/v1/panel/audio")) return 0;
    if (!c300x_panel_bearer(livecam, fd, request)) return 1;
    if (strcmp(request->method, "POST")) {
        c300x_http_send_json(fd, 405, "Method Not Allowed", "{\"ok\":false,\"error\":\"method_not_allowed\"}");
    } else if (request->body_len || !c300x_panel_upgrade(request, "c300x-audio")) {
        c300x_http_send_json(fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"panel_upgrade_required\"}");
    } else if (!active(panel) || !c300x_announce_supported(sound) || c300x_announce_busy(sound)
        || sound->ring_until_ms > c300x_monotonic_ms() || c300x_call_hub_busy(calls)) {
        c300x_http_send_json(fd, 409, "Conflict", "{\"ok\":false,\"error\":\"panel_audio_unavailable\"}");
    } else if (!start(sound)) {
        c300x_http_send_json(fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"panel_audio_failed\"}");
    } else if (send(fd, reply, sizeof(reply) - 1, MSG_DONTWAIT | MSG_NOSIGNAL) != sizeof(reply) - 1) {
        c300x_announce_stop(sound);
    } else {
        set_fd_cloexec(fd);
        sound->audio_fd = fd;
    }
    return 1;
}

static int retryable(void)
{
    return errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR;
}

/* At most one chunk per turn (the job wakes at least every 50 ms).
 * Leave unsent bytes in TCP so a slow player applies backpressure. */
static int pump(struct c300x_announce *sound)
{
    char pcm[4096];
    ssize_t n = recv(sound->audio_fd, pcm, sizeof(pcm), MSG_PEEK | MSG_DONTWAIT);
    if (n <= 0) return n < 0 && retryable();
    n = send(sound->job.output_fd, pcm, (size_t)n, MSG_DONTWAIT | MSG_NOSIGNAL);
    if (n <= 0) return n < 0 && retryable();
    sound->audio_progress_ms = c300x_monotonic_ms();
    return recv(sound->audio_fd, pcm, (size_t)n, MSG_DONTWAIT) == n;
}

void c300x_panel_audio_tick(struct c300x_announce *sound, const struct c300x_panel *panel)
{
    if (sound->audio_fd < 0) return;
    if (active(panel) && c300x_announce_playing(sound) && !sound->ending
        && c300x_monotonic_ms() - sound->audio_progress_ms < 5000 && pump(sound)) return;
    c300x_announce_stop(sound);
    close_agent_socket(sound->audio_fd);
    sound->audio_fd = -1;
}
