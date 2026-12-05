#include "dashboard_touch.h"
#include "https_client.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

int main(int argc, char **argv)
{
    assert(argc == 4);
    struct request r = {0};
    strcpy(r.method, "POST");
    strcpy(r.body, "{\"type\":\"down\",\"x\":799,\"y\":479}");
    r.body_len = strlen(r.body);
    snprintf(r.headers, sizeof(r.headers), "X-C300X-UI: 1\r\nX-C300X-Touch-URL: %s\r\n", argv[2]);
    c300x_dashboard_touch_init(argv[1]);
    assert(!c300x_https_available()); /* touch does not authorize HTTPS callbacks */
    for (int i = 0; i < 2; i++) {
        int fds[2];
        assert(!socketpair(AF_UNIX, SOCK_STREAM, 0, fds));
        int close_fd = c300x_dashboard_touch_route(fds[0], &r, 1);
        if (close_fd) close(fds[0]);
        char reply[256] = {0};
        assert(read(fds[1], reply, sizeof(reply)-1) > 0 && strstr(reply, argv[3]));
        close(fds[1]);
    }
    c300x_dashboard_touch_close();
    return 0;
}
