#ifndef C300X_HTTP_WIFI_H
#define C300X_HTTP_WIFI_H

#include "c300x_agent.h"
#include "http_request.h"

/* GET and POST /api/v1/wifi; 0 for any other path. */
int c300x_http_wifi_route(struct c300x_config *config, int fd, const struct request *request);

#endif
