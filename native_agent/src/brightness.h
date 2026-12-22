#ifndef C300X_BRIGHTNESS_H
#define C300X_BRIGHTNESS_H

#include "display_alerts.h"

void c300x_brightness_api(int fd, const struct request *request, const char *firmware,
                          const struct c300x_display_alerts *gui);

#endif
