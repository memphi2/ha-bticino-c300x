#include "openwebnet_post.h"

#include <arpa/inet.h>
#include <errno.h>
#include <netinet/in.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

#include "c300x_agent.h"

#define ACK "*#*1##"
#define NACK "*#*0##"
#define HANDSHAKE "*99*0##"

enum { POST_CONNECT, POST_GREETING, POST_HANDSHAKE, POST_REPLY };

void c300x_openwebnet_post_init(struct c300x_openwebnet_post *post)
{
    memset(post, 0, sizeof(*post));
    post->fd = -1;
}

void c300x_openwebnet_post_close(struct c300x_openwebnet_post *post)
{
    if (post->fd >= 0) close(post->fd);
    post->fd = -1;
}

int c300x_openwebnet_post_start(struct c300x_openwebnet_post *post, const struct c300x_config *config,
                                const char *command, long long now)
{
    struct sockaddr_in address = {.sin_family = AF_INET, .sin_port = htons(config->openwebnet_port)};
    int fd;

    if (post->fd >= 0 || inet_pton(AF_INET, config->openwebnet_host, &address.sin_addr) != 1) return 0;
    fd = socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (fd < 0) return 0;
    if (connect(fd, (struct sockaddr *)&address, sizeof(address)) != 0 && errno != EINPROGRESS) {
        close(fd);
        return 0;
    }
    post->fd = fd;
    post->stage = POST_CONNECT;
    post->deadline_ms = now + config->openwebnet_timeout_ms;
    post->command = command;
    post->used = 0;
    post->previous = '\0';
    return 1;
}

void c300x_openwebnet_post_prepare(const struct c300x_openwebnet_post *post, struct pollfd *fd)
{
    *fd = (struct pollfd){.fd = post->fd, .events = post->stage == POST_CONNECT ? POLLOUT : POLLIN};
}

int c300x_openwebnet_post_timeout_ms(const struct c300x_openwebnet_post *post, long long now)
{
    if (post->fd < 0) return -1;
    return post->deadline_ms > now ? (int)(post->deadline_ms - now) : 0;
}

/* A short frame into a fresh session's empty send buffer: all or nothing. */
static int send_frame(int fd, const char *frame)
{
    size_t length = strlen(frame);

    return send(fd, frame, length, MSG_NOSIGNAL | MSG_DONTWAIT) == (ssize_t)length;
}

/* One whole frame from the station; zero ends the session. */
static int station_frame(struct c300x_openwebnet_post *post)
{
    int ack = post->used == sizeof(ACK) - 1 && memcmp(post->frame, ACK, post->used) == 0;
    int nack = post->used == sizeof(NACK) - 1 && memcmp(post->frame, NACK, post->used) == 0;

    switch (post->stage) {
    case POST_GREETING:
        post->stage = POST_HANDSHAKE;
        return ack && send_frame(post->fd, HANDSHAKE);
    case POST_HANDSHAKE:
        post->stage = POST_REPLY;
        return ack && send_frame(post->fd, post->command);
    default:
        return !ack && !nack;
    }
}

void c300x_openwebnet_post_tick(struct c300x_openwebnet_post *post, long long now)
{
    struct pollfd ready;
    char buffer[64];
    ssize_t received;

    if (post->fd < 0) return;
    if (now >= post->deadline_ms) {
        c300x_openwebnet_post_close(post);
        return;
    }
    c300x_openwebnet_post_prepare(post, &ready);
    if (poll(&ready, 1, 0) <= 0) return;
    if (post->stage == POST_CONNECT) {
        int error = 0;
        socklen_t length = sizeof(error);

        if (getsockopt(post->fd, SOL_SOCKET, SO_ERROR, &error, &length) != 0 || error != 0) {
            c300x_openwebnet_post_close(post);
        } else {
            post->stage = POST_GREETING;
        }
        return;
    }
    received = recv(post->fd, buffer, sizeof(buffer), MSG_DONTWAIT);
    if (received < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)) return;
    for (ssize_t index = 0; index < received; index++) {
        char ch = buffer[index];
        int end = ch == '#' && post->previous == '#';

        if (post->used < sizeof(post->frame)) post->frame[post->used++] = ch;
        post->previous = end ? '\0' : ch;
        if (!end) continue;
        if (!station_frame(post)) {
            c300x_openwebnet_post_close(post);
            return;
        }
        post->used = 0;
    }
    if (received <= 0) c300x_openwebnet_post_close(post);
}
