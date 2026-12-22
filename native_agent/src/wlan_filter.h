#ifndef C300X_WLAN_FILTER_H
#define C300X_WLAN_FILTER_H

#include "http_maintenance.h"

void c300x_wlan_filter_start(const struct c300x_config *config);
void c300x_wlan_filter_stop(void);
int c300x_http_wlan_filter(struct c300x_http_maintenance *owner, int fd,
    const struct c300x_config *config, const struct request *request);

#endif
