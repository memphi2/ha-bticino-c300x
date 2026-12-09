#ifndef C300X_DEVICE_USER_REPORT_H
#define C300X_DEVICE_USER_REPORT_H

#include "device_routing.h"
#include "device_user.h"

void c300x_device_user_status_body(const struct c300x_device_routing_status *routing,
    char *qml_output, int qml_ok, const struct c300x_device_user_status *status,
    char *body, size_t body_len);

#endif
