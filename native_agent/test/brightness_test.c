#include "brightness.h"
#include "device_profile.h"
#include "http_util.h"

#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static int model;
enum c300x_device_model c300x_device_model(void)
{
    return model == 1 ? C300X_DEVICE_MODEL_C100X : C300X_DEVICE_MODEL_C300X;
}
int c300x_device_identity_allows_writes(void) { return model != 2; }
int c300x_device_display_features(void) { return 1; }

void c300x_http_send_json(int fd, int status, const char *reason, const char *body)
{
    (void)fd;
    (void)reason;
    printf("%d %s", status, body);
}

int main(int argc, char **argv)
{
    assert(argc == 5);
    int pair[2];
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, pair) == 0);
    model = atoi(argv[1]);
    struct c300x_display_alerts gui = {.gui_fd = pair[0], .screen_state = atoi(argv[3])};
    if (!strcmp(argv[3], "1closed")) close(pair[1]);
    static struct request request;
    strcpy(request.method, *argv[4] ? "POST" : "GET");
    snprintf(request.body, sizeof(request.body), "%s", argv[4]);
    request.body_len = strlen(request.body);
    c300x_brightness_api(1, &request, argv[2], &gui);
    return 0;
}
