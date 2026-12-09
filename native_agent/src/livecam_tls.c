#include "livecam_tls.h"

#include <dlfcn.h>
#include <errno.h>
#include <poll.h>
#include <string.h>

#ifndef C300X_LIVECAM_CA_FILE
#define C300X_LIVECAM_CA_FILE "/etc/ssl/certs/ca-certificates.crt"
#endif

struct verify_data { int type; const unsigned char *data; unsigned size; };

/* GnuTLS runtime ABI on the station; no newer libssl dependency. The agent
 * loop is the only owner of the media TLS sessions and trust configuration. */
static struct {
    void *lib, *credentials;
    int (*global_init)(void);
    void (*global_deinit)(void);
    int (*init)(void **, unsigned);
    void (*deinit)(void *);
    int (*priority_set_direct)(void *, const char *, const char **);
    int (*certificate_allocate_credentials)(void **);
    void (*certificate_free_credentials)(void *);
    int (*certificate_set_x509_trust_file)(void *, const char *, int);
    int (*certificate_verify_peers)(void *, struct verify_data *, unsigned, unsigned *);
    int (*credentials_set)(void *, unsigned, void *);
    void (*transport_set_int2)(void *, int, int);
    int (*handshake)(void *);
    ssize_t (*record_send)(void *, const void *, size_t);
    ssize_t (*record_recv)(void *, void *, size_t);
    int (*record_get_direction)(void *);
    size_t (*record_check_pending)(void *);
} tls;

enum {
    TLS_CLIENT = 2, TLS_NONBLOCK = 8, TLS_NO_SIGNAL = 64,
    TLS_CERTIFICATE = 1, TLS_PEM = 1, TLS_AGAIN = -28, TLS_INTERRUPTED = -52,
    TLS_VERIFY_HOST = 1, TLS_VERIFY_PURPOSE = 2,
};

static int load(void)
{
    if (tls.lib) return 1;
    int initialized = 0;
    tls.lib = dlopen("libgnutls.so.30", RTLD_NOW | RTLD_LOCAL);
    if (!tls.lib) return 0;
#define LOAD(f) do { void *p = dlsym(tls.lib, "gnutls_" #f); if (!p) goto fail; memcpy(&tls.f, &p, sizeof(p)); } while (0)
    LOAD(global_init); LOAD(global_deinit); LOAD(init); LOAD(deinit); LOAD(priority_set_direct);
    LOAD(certificate_allocate_credentials); LOAD(certificate_free_credentials);
    LOAD(certificate_set_x509_trust_file); LOAD(certificate_verify_peers);
    LOAD(credentials_set); LOAD(transport_set_int2); LOAD(handshake);
    LOAD(record_send); LOAD(record_recv); LOAD(record_get_direction); LOAD(record_check_pending);
#undef LOAD
    initialized = tls.global_init() == 0;
    if (!initialized || tls.certificate_allocate_credentials(&tls.credentials) < 0 ||
        tls.certificate_set_x509_trust_file(tls.credentials, C300X_LIVECAM_CA_FILE, TLS_PEM) <= 0) goto fail;
    return 1;
fail:
    if (tls.credentials) tls.certificate_free_credentials(tls.credentials);
    if (initialized) tls.global_deinit();
    dlclose(tls.lib);
    memset(&tls, 0, sizeof(tls));
    return 0;
}

void *c300x_livecam_tls_open(int fd)
{
    void *session = NULL;
    if (!load() || tls.init(&session, TLS_CLIENT | TLS_NONBLOCK | TLS_NO_SIGNAL) < 0) return NULL;
    if (tls.priority_set_direct(session, "NORMAL:-VERS-ALL:+VERS-TLS1.2", NULL) < 0 ||
        tls.credentials_set(session, TLS_CERTIFICATE, tls.credentials) < 0) {
        tls.deinit(session);
        return NULL;
    }
    tls.transport_set_int2(session, fd, fd);
    return session;
}

void c300x_livecam_tls_close(void *session)
{
    if (session) tls.deinit(session);
}

int c300x_livecam_tls_handshake(void *session, const char *ip)
{
    unsigned status = 0;
    int result = tls.handshake(session);
    if (result == TLS_AGAIN || result == TLS_INTERRUPTED) return 0;
    if (result < 0) return -1;
    static const unsigned char server_auth[] = "1.3.6.1.5.5.7.3.1";
    struct verify_data checks[] = {
        {TLS_VERIFY_HOST, (const unsigned char *)ip, 0},
        {TLS_VERIFY_PURPOSE, server_auth, 0},
    };
    return tls.certificate_verify_peers(session, checks, 2, &status) == 0 && !status ? 1 : -2;
}

short c300x_livecam_tls_events(void *session)
{
    return tls.record_get_direction(session) ? POLLOUT : POLLIN;
}

int c300x_livecam_tls_pending(void *session)
{
    return session && tls.record_check_pending(session) != 0;
}

ssize_t c300x_livecam_tls_read(void *session, void *data, size_t length)
{
    ssize_t result = tls.record_recv(session, data, length);
    if (result >= 0) return result;
    errno = result == TLS_AGAIN || result == TLS_INTERRUPTED ? EAGAIN : EIO;
    return -1;
}

ssize_t c300x_livecam_tls_write(void *session, const void *data, size_t length)
{
    return tls.record_send(session, data, length);
}
