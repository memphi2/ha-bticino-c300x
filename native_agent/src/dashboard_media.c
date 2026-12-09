#include "dashboard_media.h"
#include "c300x_agent.h"
#include "livecam_tls.h"
#include "livecam_url.h"
#include "sha256.h"
#include "http_auth.h"
#include "json_util.h"
#include "time_util.h"
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/socket.h>
#include <unistd.h>

#define IMAGE_MAX (2U*1024*1024)
#define HEAD_MAX 4096U

int c300x_dashboard_media_pair(struct c300x_dashboard_media *m,const struct c300x_config *config,
                               const char *stream,const char *still)
{
    struct c300x_livecam_target a,b;
    char url[C300X_LIVECAM_URL_LEN],context[384];
    if (!config || strncmp(still,"https://",8) || strlen(still)>=sizeof(url)) return 0;
    snprintf(url,sizeof(url),"rtsps://%s",still+8);
    if (!c300x_livecam_parse_url(stream,&a) || !a.secure || strchr(stream,'@') || strchr(still,'@') ||
        !c300x_livecam_parse_url(url,&b) || strcmp(a.host,b.host) || strcmp(b.path,"/still") ||
        !strchr(still+8,':') || strlen(config->maintenance_admin_token)<32) return 0;
    const char *id=config->station_id;
    if (strncmp(id,"c300x-",6) || strlen(id)!=18 || strspn(id+6,"0123456789abcdef")!=12) return 0;
    int n=snprintf(context,sizeof(context),"c300x-dashboard-media-psk-v1\n%s\n%s",id,stream);
    if (n<0 || (size_t)n>=sizeof(context) || !c300x_hmac_sha256_hex((const unsigned char *)config->maintenance_admin_token,
        strlen(config->maintenance_admin_token),(unsigned char *)context,(size_t)n,m->key,sizeof(m->key))) return 0;
    strcpy(m->id,id); strcpy(m->host,b.host); m->still_port=b.port;
    return 1;
}

struct job { struct c300x_dashboard_media media; int gui; };
int c300x_dashboard_media_register(struct c300x_livecam *livecam,const struct request *request,const char **error)
{
    char id[C300X_LIVECAM_ID_LEN],url[C300X_LIVECAM_URL_LEN];
    if (c300x_json_string_field_checked(request->body,"id",id,sizeof(id))!=1) { *error="invalid_id"; return 0; }
    if (c300x_json_string_field_checked(request->body,"url",url,sizeof(url))!=1) { *error="invalid_url"; return 0; }
    char still[C300X_LIVECAM_URL_LEN];
    struct c300x_dashboard_media media={0};
    int dashboard=!strcmp(id,"ha_dashboard");
    int has=c300x_json_string_field_checked(request->body,"media_still",still,sizeof(still));
    if ((has==1 || (dashboard && livecam->media.still_port)) &&
        (!livecam->config || !api_bearer_authorized(livecam->config,request))) return -1;
    if (has<0 || (has && (!dashboard || !c300x_dashboard_media_pair(&media,livecam->config,url,still)))) {
        *error="invalid_media_still"; return 0;
    }
    if (!c300x_livecam_set_camera(livecam,id,url,error)) return 0;
    if (dashboard) {
        if (!strcmp(livecam->camera,id) && memcmp(&livecam->media,&media,sizeof(media)))
            c300x_livecam_stop(livecam,"replaced");
        livecam->media=media;
    }
    return 1;
}

static atomic_flag busy=ATOMIC_FLAG_INIT;

static int wait_fd(int fd,short events,long long until)
{
    struct pollfd p={.fd=fd,.events=events};
    for (;;) {
        long long left=until-c300x_monotonic_ms();
        if (left<=0) return 0;
        int n=poll(&p,1,(int)left);
        if (n<0 && errno==EINTR) continue;
        return n==1 && (p.revents&events);
    }
}

static int output(int fd,const void *bytes,size_t size,long long until)
{
    const char *p=bytes;
    while (size && wait_fd(fd,POLLOUT,until)) {
        ssize_t n=send(fd,p,size,MSG_DONTWAIT|MSG_NOSIGNAL);
        if (n<0 && (errno==EAGAIN || errno==EINTR)) continue;
        if (n<=0) break;
        p+=n; size-=(size_t)n;
    }
    return !size;
}

static int headers(char *head,size_t *size,const char **mime)
{
    char *save=NULL,*line=strtok_r(head,"\r\n",&save);
    if (!line || strncmp(line,"HTTP/1.1 200 ",13)) return 0;
    while ((line=strtok_r(NULL,"\r\n",&save))) {
        if (!strncasecmp(line,"Content-Length: ",16)) {
            const char *v=line+16;
            if (*size || !*v || strlen(v)>7 || v[strspn(v,"0123456789")]) return 0;
            *size=(size_t)atoi(v);
            if (!*size || *size>IMAGE_MAX) return 0;
        } else if (!strncasecmp(line,"Content-Type: ",14)) {
            if (*mime) return 0;
            if (!strcmp(line+14,"image/png")) *mime="image/png";
            else if (!strcmp(line+14,"image/jpeg")) *mime="image/jpeg";
            else return 0;
        } else if (!strncasecmp(line,"Transfer-Encoding:",18)) return 0;
    }
    return *size && *mime;
}

/* A single bounded worker copies only the registered renderer's /still to the GUI.
 * No QML-provided destination, redirect, remote header or credential is forwarded. */
static void *fetch(void *arg)
{
    struct job *j=arg;
    struct sockaddr_in addr={.sin_family=AF_INET,.sin_port=htons((unsigned short)j->media.still_port)};
    char head[HEAD_MAX+1],msg[256]; size_t used=0,size=0; const char *mime=NULL;
    unsigned char *image=NULL; void *tls=NULL; int ok=0,err=0; socklen_t len=sizeof(err);
    int fd=socket(AF_INET,SOCK_STREAM|SOCK_NONBLOCK|SOCK_CLOEXEC,0);
    long long until=c300x_monotonic_ms()+5000;
    if (fd<0 || !inet_pton(AF_INET,j->media.host,&addr.sin_addr) ||
        (connect(fd,(struct sockaddr *)&addr,sizeof(addr))<0 && errno!=EINPROGRESS) ||
        !wait_fd(fd,POLLOUT,until) || getsockopt(fd,SOL_SOCKET,SO_ERROR,&err,&len) || err ||
        !(tls=c300x_livecam_tls_pair(fd,j->media.id,j->media.key))) goto done;
    int h;
    while ((h=c300x_livecam_tls_handshake(tls,j->media.host))==0)
        if (!wait_fd(fd,c300x_livecam_tls_events(tls),until)) goto done;
    if (h<0) goto done;
    int count=snprintf(msg,sizeof(msg),"GET /still HTTP/1.1\r\nHost: %s:%d\r\nConnection: close\r\n\r\n",j->media.host,j->media.still_port);
    for (int sent=0;sent<count;) {
        ssize_t n=c300x_livecam_tls_write(tls,msg+sent,(size_t)(count-sent));
        if (n>0) sent+=(int)n;
        else if (n>=0 || errno!=EAGAIN || !wait_fd(fd,c300x_livecam_tls_events(tls),until)) goto done;
    }
    for (;;) {
        if (c300x_monotonic_ms()>=until) goto done;
        ssize_t n=c300x_livecam_tls_read(tls,image ? (void *)(image+used) : (void *)(head+used),
            image ? size-used : HEAD_MAX-used);
        if (n<=0) {
            if (n<0 && errno==EAGAIN && wait_fd(fd,c300x_livecam_tls_events(tls),until)) continue;
            goto done;
        }
        used+=(size_t)n;
        if (!image) {
            head[used]=0;
            char *end=strstr(head,"\r\n\r\n");
            if (!end) { if (used==HEAD_MAX) goto done; continue; }
            *end=0;
            if (!headers(head,&size,&mime) || !(image=malloc(size))) goto done;
            used-=(size_t)(end+4-head);
            if (used>size) goto done;
            memcpy(image,end+4,used);
        }
        if (used==size) break;
    }
    count=snprintf(msg,sizeof(msg),"HTTP/1.1 200 OK\r\nContent-Type: %s\r\nContent-Length: %zu\r\nCache-Control: no-store\r\nCross-Origin-Resource-Policy: same-origin\r\nConnection: close\r\n\r\n",mime,size);
    ok=1;
    if (output(j->gui,msg,(size_t)count,until)) output(j->gui,image,size,until);
done:
    if (!ok) {
        const char error[]="HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
        (void)send(j->gui,error,sizeof(error)-1,MSG_DONTWAIT|MSG_NOSIGNAL);
    }
    free(image); c300x_livecam_tls_close(tls);
    if (fd>=0) close(fd);
    close(j->gui); memset(j,0,sizeof(*j)); free(j); atomic_flag_clear(&busy);
    return NULL;
}

int c300x_dashboard_still(int gui,const struct c300x_dashboard_media *media)
{
    if (atomic_flag_test_and_set(&busy)) return 0;
    struct job *j=malloc(sizeof(*j));
    if (j) {
        j->media=*media;
        j->gui=fcntl(gui,F_DUPFD_CLOEXEC,0);
        if (j->gui>=0) {
            pthread_t t;
            if (!pthread_create(&t,NULL,fetch,j)) { pthread_detach(t); return 1; }
            close(j->gui);
        }
        free(j);
    }
    atomic_flag_clear(&busy); return 0;
}
