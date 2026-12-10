#include "touch_psk.h"
#include <arpa/inet.h>
#include <dlfcn.h>
#include <errno.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

/* Stable GnuTLS client ABI; older firmware has the runtime but no development headers. */
typedef struct { unsigned char *data; unsigned size; } datum;
static struct {
    void *lib;
    int (*global_init)(void);
    int (*init)(void **,unsigned);
    void (*deinit)(void *);
    int (*priority_set_direct)(void *,const char *,const char **);
    int (*psk_allocate_client_credentials)(void **);
    void (*psk_free_client_credentials)(void *);
    int (*psk_set_client_credentials)(void *,const char *,const datum *,int);
    int (*credentials_set)(void *,unsigned,void *);
    void (*transport_set_int2)(void *,int,int);
    int (*handshake)(void *);
    ssize_t (*record_send)(void *,const void *,size_t);
    ssize_t (*record_recv)(void *,void *,size_t);
    int (*record_get_direction)(void *);
} tls;

static int load_tls(void)
{
    if (tls.lib) return 1;
    tls.lib = dlopen("libgnutls.so.30",RTLD_NOW|RTLD_LOCAL);
    if (!tls.lib) return 0;
#define LOAD(f) do { void *p=dlsym(tls.lib,"gnutls_" #f); if (!p) goto fail; memcpy(&tls.f,&p,sizeof(p)); } while (0)
    LOAD(global_init); LOAD(init); LOAD(deinit); LOAD(priority_set_direct);
    LOAD(psk_allocate_client_credentials); LOAD(psk_free_client_credentials);
    LOAD(psk_set_client_credentials); LOAD(credentials_set); LOAD(transport_set_int2);
    LOAD(handshake); LOAD(record_send); LOAD(record_recv); LOAD(record_get_direction);
#undef LOAD
    if (!tls.global_init()) return 1;
fail:
    dlclose(tls.lib); memset(&tls,0,sizeof(tls)); return 0;
}

static int target(const char *url,struct sockaddr_in *addr)
{
    char host[16];
    if (strncmp(url,"https://",8)) return 0;
    const char *p=url+8;
    size_t n=strspn(p,"0123456789.");
    if (!n || n>=sizeof(host)) return 0;
    memcpy(host,p,n); host[n]=0; p+=n;
    int port=443;
    if (*p==':') {
        n=strspn(++p,"0123456789");
        if (!n || n>5) return 0;
        port=atoi(p); p+=n;
    }
    memset(addr,0,sizeof(*addr)); addr->sin_family=AF_INET; addr->sin_port=htons(port);
    return port>0 && port<=65535 && !strcmp(p,"/touch") && inet_pton(AF_INET,host,&addr->sin_addr)==1;
}

int c300x_touch_target(const char *url)
{
    struct sockaddr_in addr;
    return target(url,&addr);
}

/* One worker exclusively owns the socket. Never retry a gesture after sending it. */
static struct { void *session,*cred; int fd; int64_t last; char url[96],key[65],id[32]; } peer={.fd=-1};

void c300x_touch_disconnect(void)
{
    if (peer.session) tls.deinit(peer.session);
    if (peer.cred) tls.psk_free_client_credentials(peer.cred);
    if (peer.fd>=0) close(peer.fd);
    memset(&peer,0,sizeof(peer)); peer.fd=-1;
}

static int64_t now_ms(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC,&t);
    return (int64_t)t.tv_sec*1000+t.tv_nsec/1000000;
}

static int ready(short events,int64_t end)
{
    struct pollfd p={.fd=peer.fd,.events=events};
    for (;;) {
        int left=(int)(end-now_ms());
        if (left<=0) return 0;
        int n=poll(&p,1,left);
        if (n<0 && errno==EINTR) continue;
        return n==1 && (p.revents&events);
    }
}

static int again(ssize_t result,int64_t end)
{
    return (result==-28 || result==-52) && ready(tls.record_get_direction(peer.session)?POLLOUT:POLLIN,end);
}

/* A refusal is exactly one 409 head with an empty body, so the connection stays usable. */
static int empty_refusal(const char *res,const char *head_end,size_t used)
{
    if (strncmp(res,"HTTP/1.1 409 ",13) || (size_t)(head_end+4-res)!=used) return 0;
    for (const char *p=strstr(res,"\r\n");p && p<head_end;p=strstr(p+2,"\r\n")) {
        if (strncasecmp(p+2,"content-length:",15)) continue;
        const char *v=p+17+strspn(p+17," \t");
        return v[0]=='0' && v[1]=='\r';
    }
    return 0;
}

/* Returns 1 for 204; with refusable also 2 for an empty 409; 0 (and disconnects) otherwise. */
int c300x_touch_post(const char *url,const char *id,const char *key,const char *body,int same_peer,int refusable)
{
    struct sockaddr_in addr;
    char req[512],res[2048];
    int64_t end=now_ms()+1800;
    if (!target(url,&addr) || strlen(url)>=sizeof(peer.url) || strlen(id)>=sizeof(peer.id)
        || strlen(key)!=64 || !load_tls()) return 0;
    int matches = !strcmp(url,peer.url) && !strcmp(key,peer.key) && !strcmp(id,peer.id);
    /* A replacement renderer can share the address and PSK, but not this connection. */
    if (same_peer && (!matches || peer.fd<0)) return 0;
    if (!same_peer && (!matches || now_ms()-peer.last>3500))
        c300x_touch_disconnect();
    if (peer.fd<0) {
        int err=0; socklen_t len=sizeof(err);
        datum psk={(unsigned char *)key,64};
        peer.fd=socket(AF_INET,SOCK_STREAM|SOCK_CLOEXEC|SOCK_NONBLOCK,0);
        if (peer.fd<0 || (connect(peer.fd,(struct sockaddr *)&addr,sizeof(addr))<0 && errno!=EINPROGRESS)
            || !ready(POLLOUT,end) || getsockopt(peer.fd,SOL_SOCKET,SO_ERROR,&err,&len) || err
            || tls.init(&peer.session,2U|8U)<0
            || tls.priority_set_direct(peer.session,"NORMAL:-VERS-ALL:+VERS-TLS1.2:-KX-ALL:+PSK:-CIPHER-ALL:+AES-128-GCM",NULL)<0
            || tls.psk_allocate_client_credentials(&peer.cred)<0
            || tls.psk_set_client_credentials(peer.cred,id,&psk,1)<0
            || tls.credentials_set(peer.session,4,peer.cred)<0) goto fail;
        tls.transport_set_int2(peer.session,peer.fd,peer.fd);
        int h;
        do { h=tls.handshake(peer.session); } while (h<0 && again(h,end));
        if (h<0) goto fail;
        strcpy(peer.url,url); strcpy(peer.key,key); strcpy(peer.id,id);
    }
    int len=snprintf(req,sizeof(req),"POST /touch HTTP/1.1\r\nHost: %.*s\r\nContent-Type: application/json\r\nContent-Length: %zu\r\n\r\n%s",
        (int)(strchr(url+8,'/')-(url+8)),url+8,strlen(body),body);
    if (len<=0 || (size_t)len>=sizeof(req)) goto fail;
    for (int pos=0;pos<len;) {
        ssize_t n=tls.record_send(peer.session,req+pos,(size_t)(len-pos));
        if (n>0) pos+=(int)n; else if (!again(n,end)) goto fail;
    }
    size_t used=0;
    while (used<sizeof(res)-1) {
        ssize_t n=tls.record_recv(peer.session,res+used,sizeof(res)-1-used);
        if (n<=0) { if (again(n,end)) continue; goto fail; }
        used+=(size_t)n; res[used]=0;
        const char *head_end=strstr(res,"\r\n\r\n");
        if (!head_end) continue;
        int result=!strncmp(res,"HTTP/1.1 204 ",13) ? 1 : refusable && empty_refusal(res,head_end,used) ? 2 : 0;
        if (!result) goto fail;
        peer.last=now_ms();
        return result;
    }
fail:
    c300x_touch_disconnect(); return 0;
}
