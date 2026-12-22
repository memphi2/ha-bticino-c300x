#ifndef C300X_HTTP_BUSY_TONE_H
#define C300X_HTTP_BUSY_TONE_H

#include "http_request.h"

/* GET and POST /api/v1/station/busy-tone; 0 for any other path. */
int c300x_http_busy_tone_route(int fd, const struct request *request);

#endif
