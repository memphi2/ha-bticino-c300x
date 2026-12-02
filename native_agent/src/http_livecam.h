#ifndef C300X_HTTP_LIVECAM_H
#define C300X_HTTP_LIVECAM_H

#include "http_request.h"
#include "livecam.h"

/* /api/v1/display/live-cameras: Home Assistant names the cameras and may end a view. */
int c300x_http_livecam_route(struct c300x_livecam *livecam, int fd, const struct request *request);
/* /ui/livecam/...: the display page starts, keeps and ends a view. Loopback only. */
int c300x_http_livecam_ui(struct c300x_livecam *livecam, int fd, const struct request *request, int loopback);
/* ,"display":{"live_camera":...} for the capabilities. */
void c300x_http_livecam_capability(const struct c300x_livecam *livecam, char *out, size_t out_len);

#endif
