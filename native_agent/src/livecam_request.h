#ifndef C300X_LIVECAM_REQUEST_H
#define C300X_LIVECAM_REQUEST_H

#include "livecam_rtsp.h"

int c300x_livecam_flush(struct c300x_livecam_rtsp *r);
void c300x_livecam_teardown(struct c300x_livecam_rtsp *r);

#endif
