#ifndef C300X_DASHBOARD_TOUCH_H
#define C300X_DASHBOARD_TOUCH_H
#include "http_request.h"
void c300x_dashboard_touch_init(const char *config_path);
void c300x_dashboard_touch_close(void);
int c300x_dashboard_touch_route(int fd, const struct request *request, int local_dashboard);
#endif
