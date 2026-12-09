#ifndef C300X_LIVECAM_TLS_H
#define C300X_LIVECAM_TLS_H

#include <sys/types.h>

void *c300x_livecam_tls_open(int fd);
void *c300x_livecam_tls_pair(int fd,const char *id,const char *key);
void c300x_livecam_tls_close(void *session);
/* 1: authenticated, 0: wait for events, -1: failed, -2: untrusted certificate. */
int c300x_livecam_tls_handshake(void *session, const char *ip);
short c300x_livecam_tls_events(void *session);
int c300x_livecam_tls_pending(void *session);
ssize_t c300x_livecam_tls_read(void *session, void *data, size_t length);
ssize_t c300x_livecam_tls_write(void *session, const void *data, size_t length);

#endif
