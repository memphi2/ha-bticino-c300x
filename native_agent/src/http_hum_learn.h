#ifndef C300X_HTTP_HUM_LEARN_H
#define C300X_HTTP_HUM_LEARN_H

#include <stdbool.h>

struct c300x_video;

/* {"seconds": 10..30}, a whole number; an empty body gives 20. */
bool c300x_parse_hum_learn_request(const char *body, int *seconds);
/* POST /api/v1/video/doorbell/audio/actions/learn-hum and
 * GET /api/v1/video/doorbell/audio/hum-learning; video NULL without video. */
bool c300x_http_hum_learn_route(int client_fd, struct c300x_video *video, const char *method, const char *path,
                                const char *request_body);

#endif
