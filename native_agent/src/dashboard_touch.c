#define _LARGEFILE64_SOURCE 1
#include "dashboard_touch.h"
#include "http_auth.h"
#include "c300x_agent.h"
#include "sha256.h"
#include "http_util.h"
#include "touch_psk.h"
#include "json_util.h"
#include "pthread_compat.h"

#include <arpa/inet.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>

static struct {
    pthread_mutex_t lock;
    pthread_cond_t ready;
    pthread_t thread;
    int running, stopping, fd;
    char url[96], key[65], id[32], body[80];
} relay = {.lock = PTHREAD_MUTEX_INITIALIZER, .ready = PTHREAD_COND_INITIALIZER, .fd = -1};

static void *forward(void *unused)
{
    (void)unused;
    pthread_mutex_lock(&relay.lock);
    for (;;) {
        while (!relay.stopping && relay.fd < 0) pthread_cond_wait(&relay.ready, &relay.lock);
        if (relay.fd < 0) break;
        int fd = relay.fd;
        pthread_mutex_unlock(&relay.lock);
        int ok = c300x_touch_post(relay.url, relay.id, relay.key, relay.body);
        int probe = !strcmp(relay.body, "{\"type\":\"pair_check\"}");
        const char *reply = ok && probe ? "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: 11\r\n\r\n{\"ok\":true}" : ok ? "HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n"
            : "HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\nContent-Length: 0\r\n\r\n";
        pthread_mutex_lock(&relay.lock);
        relay.fd = -1;
        (void)send(fd, reply, strlen(reply), MSG_NOSIGNAL | MSG_DONTWAIT);
        close(fd);
    }
    pthread_mutex_unlock(&relay.lock);
    c300x_touch_disconnect();
    return NULL;
}

static int derive(const struct c300x_config *config, const char *url, char key[65])
{
    char context[160];
    const char *id=config->station_id, *secret=config->maintenance_admin_token;
    if (strlen(secret)<32 || strlen(id)!=18 || strncmp(id,"c300x-",6)
        || strspn(id+6,"0123456789abcdef")!=12 || !c300x_touch_target(url)) return 0;
    int n=snprintf(context,sizeof(context),"c300x-dashboard-touch-psk-v1\n%s\n%s",id,url);
    return n>0 && n<(int)sizeof(context) && c300x_hmac_sha256_hex((const unsigned char *)secret,strlen(secret),
        (const unsigned char *)context,(size_t)n,key,65);
}

static int queue(int fd,const char *url,const char *id,const char *key,const char *body)
{
    int accepted=0;
    pthread_mutex_lock(&relay.lock);
    if (!relay.running) {
        relay.stopping=0;
        relay.running=!pthread_create(&relay.thread,NULL,forward,NULL);
    }
    if (relay.running && relay.fd<0) {
        strcpy(relay.url,url); strcpy(relay.id,id); strcpy(relay.key,key); strcpy(relay.body,body);
        relay.fd=fd; pthread_cond_signal(&relay.ready); accepted=1;
    }
    pthread_mutex_unlock(&relay.lock);
    return accepted;
}

int c300x_dashboard_touch_probe(int fd,const struct request *r,const struct c300x_config *config)
{
    char url[96],key[65],proof[65],expected[65];
    const unsigned char message[]="c300x-dashboard-touch-check-v1";
    if (r->body_len>256 || !c300x_json_object_valid(r->body)
        || c300x_json_string_field_checked(r->body,"url",url,sizeof(url))!=1
        || c300x_json_string_field_checked(r->body,"proof",proof,sizeof(proof))!=1
        || !derive(config,url,key) || !c300x_hmac_sha256_hex((unsigned char *)key,64,message,sizeof(message)-1,expected,65)
        || strlen(proof)!=64) goto denied;
    unsigned diff=0;
    for (unsigned i=0;i<64;i++) diff|=(unsigned char)(proof[i]^expected[i]);
    if (diff) goto denied;
    if (queue(fd,url,config->station_id,key,"{\"type\":\"pair_check\"}")) return 0;
    c300x_http_send_json(fd,409,"Conflict","{}"); return 1;
denied:
    c300x_http_send_json(fd,403,"Forbidden","{}"); return 1;
}

void c300x_dashboard_touch_close(void)
{
    if (relay.running) {
        pthread_mutex_lock(&relay.lock);
        relay.stopping = 1;
        pthread_cond_signal(&relay.ready);
        pthread_mutex_unlock(&relay.lock);
        pthread_join(relay.thread, NULL);
        relay.running = 0;
    }
    memset(relay.key,0,sizeof(relay.key));
}

int c300x_dashboard_touch_route(int fd, const struct request *r, int local_dashboard,const struct c300x_config *config)
{
    char type[8], ui[4], url[96], key[65], origin[2];
    int x, y;
    if (!local_dashboard || strcmp(r->method, "POST") || r->query[0]
        || header_value(r, "Origin", origin, sizeof(origin))
        || !header_value(r, "X-C300X-UI", ui, sizeof(ui)) || strcmp(ui, "1")
        || !header_value(r, "X-C300X-Touch-URL", url, sizeof(url)) || !derive(config,url,key)) {
        c300x_http_send_json(fd, 403, "Forbidden", "{}");
    } else if (r->body_len > 128 || !c300x_json_object_valid(r->body)
        || c300x_json_string_field_checked(r->body, "type", type, sizeof(type)) != 1
        || (strcmp(type, "down") && strcmp(type, "move") && strcmp(type, "up"))
        || c300x_json_int_field_checked(r->body, "x", &x) != 1 || x < 0 || x >= 800
        || c300x_json_int_field_checked(r->body, "y", &y) != 1 || y < 0 || y >= 480) {
        c300x_http_send_json(fd, 400, "Bad Request", "{}");
    } else {
        char body[80];
        snprintf(body,sizeof(body),"{\"type\":\"%s\",\"x\":%d,\"y\":%d}",type,x,y);
        if (queue(fd,url,config->station_id,key,body)) return 0;
        c300x_http_send_json(fd, 409, "Conflict", "{}");
    }
    return 1;
}
