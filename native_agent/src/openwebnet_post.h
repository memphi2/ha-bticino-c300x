#ifndef C300X_OPENWEBNET_POST_H
#define C300X_OPENWEBNET_POST_H

#include <poll.h>

struct c300x_config;

/* An OpenWebNet command the loop sends without waiting for its reply. Its
 * command session is a non-blocking socket in the loop's poll set: the
 * station's greeting and the handshake go by as they come, the command goes
 * out, and the reply on the session is read and dropped up to the station's
 * ACK or NACK. A caller that needs the reply takes it from the monitor. The
 * session also ends on any error and openwebnet.timeoutMs after its start. */
struct c300x_openwebnet_post {
    int fd; /* -1 while no command is out */
    int stage;
    long long deadline_ms;
    const char *command; /* static storage */
    char frame[8];       /* the start of the frame being read */
    unsigned used;       /* its length so far, at most sizeof(frame) */
    char previous;       /* its last character */
};

void c300x_openwebnet_post_init(struct c300x_openwebnet_post *post);
/* Zero when one is out already or no session could be started. */
int c300x_openwebnet_post_start(struct c300x_openwebnet_post *post, const struct c300x_config *config,
                                const char *command, long long now);
static inline int c300x_openwebnet_post_out(const struct c300x_openwebnet_post *post)
{
    return post->fd >= 0;
}
/* Its poll slot: fd -1 while none is out. */
void c300x_openwebnet_post_prepare(const struct c300x_openwebnet_post *post, struct pollfd *fd);
/* Until the session ends at the latest; -1 while none is out. */
int c300x_openwebnet_post_timeout_ms(const struct c300x_openwebnet_post *post, long long now);
/* Goes on with the session as far as it can without waiting. */
void c300x_openwebnet_post_tick(struct c300x_openwebnet_post *post, long long now);
void c300x_openwebnet_post_close(struct c300x_openwebnet_post *post);

#endif
