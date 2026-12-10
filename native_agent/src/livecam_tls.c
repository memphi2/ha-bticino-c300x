#include "livecam_tls.h"

#include <dlfcn.h>
#include <errno.h>
#include <poll.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>

#ifndef C300X_LIVECAM_CA_FILE
#define C300X_LIVECAM_CA_FILE "/etc/ssl/certs/ca-certificates.crt"
#endif

struct verify_data { int type; const unsigned char *data; unsigned size; };
struct datum { unsigned char *data; unsigned size; };
struct connection { void *session, *psk; };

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
    int (*psk_allocate_client_credentials)(void **);
    void (*psk_free_client_credentials)(void *);
    int (*psk_set_client_credentials)(void *, const char *, const struct datum *, int);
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

static void load(void)
{
    tls.lib = dlopen("libgnutls.so.30", RTLD_NOW | RTLD_LOCAL);
    if (!tls.lib) return;
#define LOAD(f) do { void *p = dlsym(tls.lib, "gnutls_" #f); if (!p) goto fail; memcpy(&tls.f, &p, sizeof(p)); } while (0)
    LOAD(global_init); LOAD(global_deinit); LOAD(init); LOAD(deinit); LOAD(priority_set_direct);
    LOAD(certificate_allocate_credentials); LOAD(certificate_free_credentials);
    LOAD(certificate_set_x509_trust_file); LOAD(certificate_verify_peers);
    LOAD(credentials_set); LOAD(transport_set_int2); LOAD(handshake);
    LOAD(record_send); LOAD(record_recv); LOAD(record_get_direction); LOAD(record_check_pending);
    LOAD(psk_allocate_client_credentials); LOAD(psk_free_client_credentials); LOAD(psk_set_client_credentials);
#undef LOAD
    if (tls.global_init() < 0) goto fail;
    return;
fail:
    dlclose(tls.lib);
    memset(&tls, 0, sizeof(tls));
}

static void *open_session(int fd, const char *identity, const char *key)
{
    static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
    pthread_mutex_lock(&lock);
    if (!tls.lib) load();
    int ready = tls.lib != NULL;
    if (ready && !identity && !tls.credentials) {
        void *credentials = NULL;
        ready = tls.certificate_allocate_credentials(&credentials) == 0;
        if (ready && tls.certificate_set_x509_trust_file(credentials, C300X_LIVECAM_CA_FILE, TLS_PEM) <= 0) {
            tls.certificate_free_credentials(credentials);
            ready = 0;
        }
        if (ready) tls.credentials = credentials;
    }
    pthread_mutex_unlock(&lock);
    if (!ready) return NULL;
    struct connection *c = calloc(1,sizeof(*c));
    if (!c) return NULL;
    if (tls.init(&c->session,TLS_CLIENT|TLS_NONBLOCK|TLS_NO_SIGNAL)<0) goto fail;
    if (identity) {
        const struct datum secret = {(unsigned char *)key,64};
        if (!key || strlen(key)!=64 || tls.psk_allocate_client_credentials(&c->psk)<0 ||
            tls.psk_set_client_credentials(c->psk,identity,&secret,1)<0 ||
            tls.priority_set_direct(c->session,"NORMAL:-VERS-ALL:+VERS-TLS1.2:-KX-ALL:+PSK:-CIPHER-ALL:+AES-128-GCM",NULL)<0 ||
            tls.credentials_set(c->session,4,c->psk)<0) goto fail;
    } else if (tls.priority_set_direct(c->session,"NORMAL:-VERS-ALL:+VERS-TLS1.2",NULL)<0 ||
               tls.credentials_set(c->session,TLS_CERTIFICATE,tls.credentials)<0) goto fail;
    tls.transport_set_int2(c->session,fd,fd);
    return c;
fail:
    c300x_livecam_tls_close(c);
    return NULL;
}

void *c300x_livecam_tls_open(int fd) { return open_session(fd,NULL,NULL); }
void *c300x_livecam_tls_pair(int fd,const char *id,const char *key)
{
    return id && *id ? open_session(fd,id,key) : NULL;
}

void c300x_livecam_tls_close(void *session)
{
    struct connection *c = session;
    if (!c) return;
    if (c->session) tls.deinit(c->session);
    if (c->psk) tls.psk_free_client_credentials(c->psk);
    free(c);
}

int c300x_livecam_tls_handshake(void *session, const char *ip)
{
    unsigned status = 0;
    struct connection *c = session;
    int result = tls.handshake(c->session);
    if (result == TLS_AGAIN || result == TLS_INTERRUPTED) return 0;
    if (result < 0) return -1;
    if (c->psk) return 1;
    static const unsigned char server_auth[] = "1.3.6.1.5.5.7.3.1";
    struct verify_data checks[] = {
        {TLS_VERIFY_HOST, (const unsigned char *)ip, 0},
        {TLS_VERIFY_PURPOSE, server_auth, 0},
    };
    return tls.certificate_verify_peers(c->session, checks, 2, &status) == 0 && !status ? 1 : -2;
}

short c300x_livecam_tls_events(void *session)
{
    return tls.record_get_direction(((struct connection *)session)->session) ? POLLOUT : POLLIN;
}

int c300x_livecam_tls_pending(void *session)
{
    return session && tls.record_check_pending(((struct connection *)session)->session) != 0;
}

ssize_t c300x_livecam_tls_read(void *session, void *data, size_t length)
{
    ssize_t result = tls.record_recv(((struct connection *)session)->session, data, length);
    if (result >= 0) return result;
    errno = result == TLS_AGAIN || result == TLS_INTERRUPTED ? EAGAIN : EIO;
    return -1;
}

ssize_t c300x_livecam_tls_write(void *session, const void *data, size_t length)
{
    ssize_t result = tls.record_send(((struct connection *)session)->session, data, length);
    if (result >= 0) return result;
    errno = result == TLS_AGAIN || result == TLS_INTERRUPTED ? EAGAIN : EIO;
    return -1;
}
