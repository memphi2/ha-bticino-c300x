#ifndef C300X_DASHBOARD_TOUCH_H
#define C300X_DASHBOARD_TOUCH_H
#include "http_request.h"
struct c300x_config;
struct c300x_livecam;
void c300x_dashboard_touch_close(void);
void c300x_dashboard_touch_end(const char *view);
int c300x_dashboard_touch_control(const struct c300x_livecam *livecam, const struct request *request, int start, char view[33]);
int c300x_dashboard_touch_probe(int fd,const struct request *request,const struct c300x_config *config);
int c300x_dashboard_touch_route(int fd, const struct request *request, const char *playing_view, const struct c300x_config *config);
#endif
