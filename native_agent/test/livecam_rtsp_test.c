/* Reads one stream with the live camera's RTSP client and writes its H.264
 * units, each after a start code, to a file: livecam_rtsp_test URL FILE SECONDS. */
#include "../src/livecam_rtsp.h"
#include "../src/time_util.h"
#include "../src/dashboard_media.h"
#include "../src/c300x_agent.h"
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

#include <stdio.h>
#include <stdlib.h>
#include <errno.h>

ssize_t __real_send(int fd, const void *buf, size_t size, int flags);
ssize_t __wrap_send(int fd, const void *buf, size_t size, int flags)
{
    static int again;
    if (getenv("TEST_RTSP_BACKPRESSURE") && !(size >= 8 && !memcmp(buf, "TEARDOWN", 8))) {
        again = !again;
        if (again) { errno = EAGAIN; return -1; }
        if (size > 13) size = 13;
    }
    return __real_send(fd, buf, size, flags);
}

static void unit(void *context, const unsigned char *nal, size_t len)
{
    static const unsigned char start[] = {0, 0, 0, 1};
    fwrite(start, 1, sizeof(start), context);
    fwrite(nal, 1, len, context);
}

int main(int argc, char **argv)
{
    struct c300x_livecam_rtsp rtsp;
    struct pollfd fd;
    long long end;
    FILE *out;

    if ((argc != 4 && argc != 6) || (out = fopen(argv[2], "wb")) == NULL) {
        return 2;
    }
    if (argv[1][0] == '?') {
        printf("valid=%d\n", c300x_livecam_url_valid(argv[1] + 1));
        return 0;
    }
    c300x_livecam_rtsp_init(&rtsp);
    end = c300x_monotonic_ms() + atoi(argv[3]) * 1000LL;
    struct c300x_dashboard_media media = {0};
    if (argc == 6) {
        struct c300x_config cfg = {.station_id="c300x-000000000001",
            .maintenance_admin_token="0123456789abcdef0123456789abcdef"};
        if (!c300x_dashboard_media_pair(&media,&cfg,argv[1],argv[4])) return 2;
        if (!strcmp(argv[5],"still")) {
            int s[2]; char bytes[2048]; ssize_t n;
            if (socketpair(AF_UNIX,SOCK_STREAM,0,s) || !c300x_dashboard_still(s[0],&media)) return 3;
            close(s[0]);
            while ((n=read(s[1],bytes,sizeof(bytes)))>0) fwrite(bytes,1,(size_t)n,out);
            close(s[1]); fclose(out); return 0;
        }
    }
    if (c300x_livecam_rtsp_open_pair(&rtsp, argv[1], unit, out,argc==6 ? media.id : NULL,media.key)) {
        int early_options = getenv("TEST_RTSP_BACKPRESSURE") != NULL;
        while (c300x_livecam_rtsp_active(&rtsp) && c300x_monotonic_ms() < end) {
            int wait = c300x_livecam_rtsp_prepare(&rtsp, &fd);
            (void)poll(&fd, 1, wait < 0 || wait > 50 ? 50 : wait);
            c300x_livecam_rtsp_tick(&rtsp, &fd);
            if (getenv("TEST_OPTIONS_POLL") && rtsp.keepalive_ms && rtsp.outgoing_len) {
                rtsp.deadline_ms = c300x_monotonic_ms() - 1;
                fd.revents = 0;
                c300x_livecam_rtsp_tick(&rtsp, &fd);
                printf("pending_wait=%d\n", c300x_livecam_rtsp_prepare(&rtsp, &fd));
                break;
            }
            if (early_options && rtsp.keepalive_ms) {
                rtsp.keepalive_ms = 1;
                early_options = 0;
            }
        }
    }
    c300x_livecam_rtsp_close(&rtsp);
    printf("error=%s dropped=%lu\n", rtsp.error, rtsp.dropped);
    fclose(out);
    return 0;
}
