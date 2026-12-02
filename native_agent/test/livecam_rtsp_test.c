/* Reads one stream with the live camera's RTSP client and writes its H.264
 * units, each after a start code, to a file: livecam_rtsp_test URL FILE SECONDS. */
#include "../src/livecam_rtsp.h"
#include "../src/time_util.h"

#include <stdio.h>
#include <stdlib.h>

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

    if (argc != 4 || (out = fopen(argv[2], "wb")) == NULL) {
        return 2;
    }
    if (argv[1][0] == '?') {
        printf("valid=%d\n", c300x_livecam_url_valid(argv[1] + 1));
        return 0;
    }
    c300x_livecam_rtsp_init(&rtsp);
    end = c300x_monotonic_ms() + atoi(argv[3]) * 1000LL;
    if (c300x_livecam_rtsp_open(&rtsp, argv[1], unit, out)) {
        while (c300x_livecam_rtsp_active(&rtsp) && c300x_monotonic_ms() < end) {
            int wait = c300x_livecam_rtsp_prepare(&rtsp, &fd);
            (void)poll(&fd, 1, wait < 0 || wait > 50 ? 50 : wait);
            c300x_livecam_rtsp_tick(&rtsp, &fd);
        }
    }
    c300x_livecam_rtsp_close(&rtsp);
    printf("error=%s dropped=%lu\n", rtsp.error, rtsp.dropped);
    fclose(out);
    return 0;
}
