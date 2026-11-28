#ifndef C300X_HTTP_CAMERAS_H
#define C300X_HTTP_CAMERAS_H
#include "http_calls.h"
int c300x_camera_view_frame(void *ctx, const char *where);
int c300x_http_cameras(int fd, const struct c300x_call_routes *routes, const struct request *request);
#endif
