#include "dashboard_touch.h"
#include "c300x_agent.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

int main(int argc, char **argv)
{
    assert(argc == 4 || argc == 5);
    int deny_probe = argc == 5 && !strcmp(argv[4], "deny_probe");
    struct request r = {0};
    strcpy(r.method, "POST");
    strcpy(r.body, "{\"type\":\"down\",\"x\":799,\"y\":479}");
    r.body_len = strlen(r.body);
    snprintf(r.headers, sizeof(r.headers), "X-C300X-UI: 1\r\nX-C300X-Touch-URL: %s\r\nX-C300X-Gesture: view/1\r\n", argv[2]);
    static struct c300x_config config;
    strcpy(config.station_id,"c300x-000000000001");
    strcpy(config.maintenance_admin_token,"0123456789abcdef0123456789abcdef");
    for (int i = 0; !deny_probe && i < (!strcmp(argv[3], "204") ? 2 : 1); i++) {
        if (i && !strcmp(argv[3], "204")) {
            strcpy(r.body, "{\"type\":\"up\",\"x\":799,\"y\":479}");
            r.body_len = strlen(r.body);
        }
        int fds[2];
        assert(!socketpair(AF_UNIX, SOCK_STREAM, 0, fds));
        int close_fd = c300x_dashboard_touch_route(fds[0], &r, "view", &config);
        if (close_fd) close(fds[0]);
        char reply[256] = {0};
        assert(read(fds[1], reply, sizeof(reply)-1) > 0 && strstr(reply, argv[3]));
        close(fds[1]);
    }
    if (deny_probe || !strcmp(argv[3], "204")) {
        int fds[2];
        char reply[256] = {0};
        assert(!socketpair(AF_UNIX, SOCK_STREAM, 0, fds));
        snprintf(r.body,sizeof(r.body),"{\"url\":\"%s\",\"proof\":\"%s\"}",argv[2],argv[1]);
        r.body_len=strlen(r.body);
        assert(c300x_dashboard_touch_probe(fds[0],&r,&config) == deny_probe);
        if (deny_probe) close(fds[0]);
        assert(read(fds[1], reply, sizeof(reply)-1) > 0);
        if (deny_probe) assert(!strncmp(reply, "HTTP/1.1 403 Forbidden\r\n", 24));
        else assert(strstr(reply, "{\"ok\":true}"));
        close(fds[1]);
    }
    c300x_dashboard_touch_close();
    return 0;
}
