#define _LARGEFILE64_SOURCE 1
#include "dashboard_touch.h"
#include "http_auth.h"
#include "c300x_agent.h"
#include "sha256.h"
#include "http_util.h"
#include "touch_psk.h"
#include "json_util.h"
#include "livecam.h"
#include "pthread_compat.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

enum input { PAIR_CHECK, DOWN, MOVE, UP, HOLD, BACK, ALARM };

static struct {
    pthread_mutex_t lock;
    pthread_cond_t ready;
    pthread_t thread;
    int running, stopping, fd, ending, held;
    enum input input;
    int x, y, confirmed_x, confirmed_y;
    char url[96], key[65], id[32], gesture[64];
} relay = {.lock = PTHREAD_MUTEX_INITIALIZER, .ready = PTHREAD_COND_INITIALIZER, .fd = -1};

static int continues_finger(enum input input)
{
    return input == MOVE || input == UP || input == HOLD;
}

/* Only the relay worker uses the TLS connection, including the final release.
 * Returns 0 on failure, 1 when accepted, 2 when the renderer refused navigation. */
static int post(enum input input, int x, int y)
{
    static const char *const types[] = {"pair_check", "down", "move", "up"};
    char body[80];
    if (input == BACK) strcpy(body, "{\"type\":\"back\"}");
    else if (input == ALARM) strcpy(body, "{\"type\":\"alarm\"}");
    else if (input == PAIR_CHECK || input == HOLD) strcpy(body, "{\"type\":\"pair_check\"}");
    else snprintf(body, sizeof(body), "{\"type\":\"%s\",\"x\":%d,\"y\":%d}", types[input], x, y);
    return c300x_touch_post(relay.url, relay.id, relay.key, body, continues_finger(input), input == BACK || input == ALARM);
}

static int in_view(const char *gesture, const char *view)
{
    return view && *view && !strncmp(gesture, view, strlen(view)) && gesture[strlen(view)] == '/';
}

static int valid_gesture(const char *gesture, const char *view)
{
    if (!in_view(gesture, view)) return 0;
    const char *finger = gesture + strlen(view) + 1;
    size_t n = strlen(finger);
    return n && n <= 10 && *finger != '0' && strspn(finger, "0123456789") == n;
}

/* Page 0 also pins stop and keepalive: an old request must not end the replacement's finger. */
int c300x_dashboard_touch_control(const struct c300x_livecam *livecam, const struct request *r, int start, char view[33])
{
    char header[sizeof(livecam->touch_view) + 1]; /* header_value truncates */
    view[0] = '\0';
    if (header_value(r, "X-C300X-Touch-View", header, sizeof(header))) {
        if (strlen(header) != 32 || strspn(header, "0123456789abcdef") != 32) return 0;
        strcpy(view, header);
    }
    return start || livecam->state == C300X_LIVECAM_IDLE || !strcmp(view, livecam->touch_view);
}

void c300x_dashboard_touch_end(const char *view)
{
    pthread_mutex_lock(&relay.lock);
    if ((relay.held || (relay.fd >= 0 && relay.input == DOWN)) && in_view(relay.gesture, view)) {
        relay.ending = 1;
        pthread_cond_signal(&relay.ready);
    }
    pthread_mutex_unlock(&relay.lock);
}

static void *forward(void *unused)
{
    (void)unused;
    pthread_mutex_lock(&relay.lock);
    for (;;) {
        while (!relay.stopping && !relay.ending && relay.fd < 0) pthread_cond_wait(&relay.ready, &relay.lock);
        if (relay.fd < 0) {
            if (relay.ending && relay.held) {
                pthread_mutex_unlock(&relay.lock);
                (void)post(UP, relay.confirmed_x, relay.confirmed_y);
                pthread_mutex_lock(&relay.lock);
                relay.held = 0;
            }
            relay.ending = 0;
            if (relay.stopping) break;
            continue;
        }
        int fd = relay.fd;
        int stale = relay.ending, ok = 0;
        if (!stale) {
            pthread_mutex_unlock(&relay.lock);
            ok = post(relay.input, relay.x, relay.y);
            pthread_mutex_lock(&relay.lock);
            if (relay.input == UP) relay.held = 0; /* Never replay an attempted release. */
            else if (ok && (relay.input == DOWN || relay.input == MOVE)) {
                relay.held = 1;
                relay.confirmed_x = relay.x;
                relay.confirmed_y = relay.y;
            }
        }
        const char *reply;
        if (stale || (relay.input == ALARM && ok == 2))
            reply = "HTTP/1.1 409 Conflict\r\nConnection: close\r\nContent-Length: 0\r\n\r\n";
        else if (!ok) reply = "HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\nContent-Length: 0\r\n\r\n";
        else if (relay.input == PAIR_CHECK) reply = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            "Connection: close\r\nContent-Length: 11\r\n\r\n{\"ok\":true}";
        else if (relay.input == BACK) reply = ok == 1 ? "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            "Connection: close\r\nContent-Length: 23\r\n\r\n{\"ok\":true,\"back\":true}"
            : "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            "Connection: close\r\nContent-Length: 24\r\n\r\n{\"ok\":true,\"back\":false}";
        else reply = "HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n";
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

static int queue(int fd, const char *url, const char *id, const char *key, const char *gesture,
    enum input input, int x, int y)
{
    int accepted=0;
    pthread_mutex_lock(&relay.lock);
    if (relay.fd >= 0 || relay.ending) goto done;
    if (continues_finger(input)) {
        if (!relay.held || strcmp(relay.gesture, gesture) || strcmp(relay.url, url)
            || strcmp(relay.id, id) || strcmp(relay.key, key)) goto done;
    } else if (relay.held) goto done;
    if (input == DOWN) {
        size_t prefix = strcspn(gesture, "/") + 1;
        if (!strncmp(relay.gesture, gesture, prefix)
            && strtoull(gesture + prefix, NULL, 10) <= strtoull(relay.gesture + prefix, NULL, 10)) goto done;
    }
    if (!relay.running) {
        relay.stopping=0;
        relay.running=!pthread_create(&relay.thread,NULL,forward,NULL);
    }
    if (relay.running && !relay.stopping) {
        strcpy(relay.url,url); strcpy(relay.id,id); strcpy(relay.key,key);
        if (input == DOWN) strcpy(relay.gesture, gesture);
        relay.input = input; relay.x = x; relay.y = y;
        relay.fd=fd; pthread_cond_signal(&relay.ready); accepted=1;
    }
done:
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
    if (queue(fd,url,config->station_id,key,"",PAIR_CHECK,0,0)) return 0;
    c300x_http_send_json(fd,409,"Conflict","{}"); return 1;
denied:
    c300x_http_send_json(fd,403,"Forbidden","{}"); return 1;
}

void c300x_dashboard_touch_close(void)
{
    if (relay.running) {
        pthread_mutex_lock(&relay.lock);
        relay.stopping = 1;
        relay.ending = 1;
        pthread_cond_signal(&relay.ready);
        pthread_mutex_unlock(&relay.lock);
        pthread_join(relay.thread, NULL);
        relay.running = 0;
    }
    memset(relay.key,0,sizeof(relay.key));
}

static int gesture_input(const struct request *r, enum input *input, int *x, int *y)
{
    char type[8];
    if (r->body_len > 128 || !c300x_json_object_valid(r->body)
        || c300x_json_string_field_checked(r->body, "type", type, sizeof(type)) != 1) return 0;
    if (!strcmp(type, "alarm")) {
        *input = ALARM;
        return 1;
    }
    if (!strcmp(type, "hold") || !strcmp(type, "back")) {
        *input = *type == 'h' ? HOLD : BACK;
        return 1;
    }
    if (!strcmp(type, "down")) *input = DOWN;
    else if (!strcmp(type, "move")) *input = MOVE;
    else if (!strcmp(type, "up")) *input = UP;
    else return 0;
    return c300x_json_int_field_checked(r->body, "x", x) == 1 && *x >= 0 && *x < 800
        && c300x_json_int_field_checked(r->body, "y", y) == 1 && *y >= 0 && *y < 480;
}

int c300x_dashboard_touch_route(int fd, const struct request *r, const char *playing_view, const struct c300x_config *config)
{
    char ui[4], url[96], key[65], origin[2], gesture[sizeof(relay.gesture)];
    enum input input;
    int x = 0, y = 0;
    if (!playing_view || !*playing_view || strcmp(r->method, "POST") || r->query[0]
        || header_value(r, "Origin", origin, sizeof(origin))
        || !header_value(r, "X-C300X-UI", ui, sizeof(ui)) || strcmp(ui, "1")
        || !header_value(r, "X-C300X-Gesture", gesture, sizeof(gesture)) || !valid_gesture(gesture, playing_view)
        || !header_value(r, "X-C300X-Touch-URL", url, sizeof(url)) || !derive(config,url,key)) {
        c300x_http_send_json(fd, 403, "Forbidden", "{}");
    } else if (!gesture_input(r, &input, &x, &y)) {
        c300x_http_send_json(fd, 400, "Bad Request", "{}");
    } else {
        if (queue(fd,url,config->station_id,key,gesture,input,x,y)) return 0;
        c300x_http_send_json(fd, 409, "Conflict", "{}");
    }
    return 1;
}
