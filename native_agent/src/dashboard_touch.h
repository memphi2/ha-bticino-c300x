#ifndef C300X_DASHBOARD_TOUCH_H
#define C300X_DASHBOARD_TOUCH_H
#include "http_request.h"
struct c300x_config;
void c300x_dashboard_touch_close(void);
int c300x_dashboard_touch_probe(int fd,const struct request *request,const struct c300x_config *config);
int c300x_dashboard_touch_route(int fd, const struct request *request, int local_dashboard,const struct c300x_config *config);
#endif
