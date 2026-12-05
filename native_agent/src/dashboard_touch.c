#define _LARGEFILE64_SOURCE 1
#include "dashboard_touch.h"
#include "http_auth.h"
#include "file_stat.h"
#include "http_util.h"
#include "https_client.h"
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
    int running, stopping, fd, ca;
    char url[96], bearer[72], body[80], ca_path[48];
} relay = {.lock = PTHREAD_MUTEX_INITIALIZER, .ready = PTHREAD_COND_INITIALIZER, .fd = -1, .ca = -1};

static int open_file(int dir, const char *name)
{
    c300x_file_stat st;
    int fd = openat(dir, name, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd >= 0 && (!c300x_fd_stat(fd, &st) && S_ISREG(st.st_mode) && st.st_uid == geteuid()
        && !(st.st_mode & 0022) && (strcmp(name, "station.token") || !(st.st_mode & 0077)))) return fd;
    if (fd >= 0) close(fd);
    return -1;
}

static int read_line(int dir, const char *name, char *out, size_t cap)
{
    int fd = open_file(dir, name);
    if (fd < 0) return 0;
    ssize_t n = read(fd, out, cap);
    close(fd);
    if (n <= 0 || (size_t)n == cap || memchr(out, 0, (size_t)n)) return 0;
    if (out[n-1] == '\n') n--;
    out[n] = 0;
    return n > 0;
}

static int valid_url(const char *url)
{
    struct in_addr ip;
    char host[16];
    if (strncmp(url, "https://", 8)) return 0;
    const char *p = url + 8;
    size_t n = strspn(p, "0123456789.");
    if (!n || n >= sizeof(host)) return 0;
    memcpy(host, p, n);
    host[n] = 0;
    if (inet_pton(AF_INET, host, &ip) != 1) return 0;
    p += n;
    if (*p == ':') {
        n = strspn(++p, "0123456789");
        if (!n || n > 5 || atoi(p) < 1 || atoi(p) > 65535) return 0;
        p += n;
    }
    return !strcmp(p, "/touch");
}

static void *forward(void *unused)
{
    (void)unused;
    pthread_mutex_lock(&relay.lock);
    for (;;) {
        while (!relay.stopping && relay.fd < 0) pthread_cond_wait(&relay.ready, &relay.lock);
        if (relay.fd < 0) break;
        int fd = relay.fd;
        pthread_mutex_unlock(&relay.lock);
        int ok = c300x_https_touch_post(relay.url, relay.bearer, relay.body, relay.ca_path);
        const char *reply = ok ? "HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n"
            : "HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\nContent-Length: 0\r\n\r\n";
        pthread_mutex_lock(&relay.lock);
        relay.fd = -1;
        (void)send(fd, reply, strlen(reply), MSG_NOSIGNAL | MSG_DONTWAIT);
        close(fd);
    }
    pthread_mutex_unlock(&relay.lock);
    c300x_https_touch_close();
    return NULL;
}

void c300x_dashboard_touch_init(const char *config_path)
{
    char path[PATH_MAX], token[66] = {0};
    c300x_file_stat st;
    const char *slash = strrchr(config_path, '/');
    if (snprintf(path, sizeof(path), "%.*srenderer-touch", slash ? (int)(slash-config_path+1) : 0,
        config_path) >= (int)sizeof(path)) return;
    int dir = open(path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (dir < 0) return;
    if (c300x_fd_stat(dir, &st) || st.st_uid != geteuid() || (st.st_mode & 0077)
        || !read_line(dir, "url", relay.url, sizeof(relay.url)) || !valid_url(relay.url)
        || !read_line(dir, "station.token", token, sizeof(token)) || strlen(token) != 64
        || strspn(token, "0123456789abcdef") != 64) goto done;
    relay.ca = open_file(dir, "ca.pem");
    if (relay.ca < 0) goto done;
    snprintf(relay.ca_path, sizeof(relay.ca_path), "/proc/self/fd/%d", relay.ca);
    memcpy(relay.bearer, "Bearer ", 7);
    memcpy(relay.bearer + 7, token, 65);
    relay.running = c300x_https_touch_init() && !pthread_create(&relay.thread, NULL, forward, NULL);
done:
    memset(token, 0, sizeof(token));
    close(dir);
    if (!relay.running) c300x_dashboard_touch_close();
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
    if (relay.ca >= 0) close(relay.ca);
    relay.ca = -1;
    memset(relay.bearer, 0, sizeof(relay.bearer));
}

int c300x_dashboard_touch_route(int fd, const struct request *r, int local_dashboard)
{
    char type[8], ui[4], url[128], origin[2];
    int x, y;
    if (!local_dashboard || !relay.running || strcmp(r->method, "POST") || r->query[0]
        || header_value(r, "Origin", origin, sizeof(origin))
        || !header_value(r, "X-C300X-UI", ui, sizeof(ui)) || strcmp(ui, "1")
        || !header_value(r, "X-C300X-Touch-URL", url, sizeof(url)) || strcmp(url, relay.url)) {
        c300x_http_send_json(fd, 403, "Forbidden", "{}");
    } else if (r->body_len > 128 || !c300x_json_object_valid(r->body)
        || c300x_json_string_field_checked(r->body, "type", type, sizeof(type)) != 1
        || (strcmp(type, "down") && strcmp(type, "move") && strcmp(type, "up"))
        || c300x_json_int_field_checked(r->body, "x", &x) != 1 || x < 0 || x >= 800
        || c300x_json_int_field_checked(r->body, "y", &y) != 1 || y < 0 || y >= 480) {
        c300x_http_send_json(fd, 400, "Bad Request", "{}");
    } else {
        pthread_mutex_lock(&relay.lock);
        if (relay.fd < 0) {
            snprintf(relay.body, sizeof(relay.body), "{\"type\":\"%s\",\"x\":%d,\"y\":%d}", type, x, y);
            relay.fd = fd;
            pthread_cond_signal(&relay.ready);
            pthread_mutex_unlock(&relay.lock);
            return 0;
        }
        pthread_mutex_unlock(&relay.lock);
        c300x_http_send_json(fd, 409, "Conflict", "{}");
    }
    return 1;
}
