#ifndef C300X_LIVECAM_URL_H
#define C300X_LIVECAM_URL_H

#include "livecam_rtsp.h"

struct c300x_livecam_target {
    char host[16];
    char path[C300X_LIVECAM_URL_LEN];
    char user[96];
    int port;
    int secure;
};

int c300x_livecam_parse_url(const char *url, struct c300x_livecam_target *target);

#endif
