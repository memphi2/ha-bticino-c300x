#ifndef C300X_HTTP_MIC_CAPTURE_H
#define C300X_HTTP_MIC_CAPTURE_H

#include "http_request.h"
#include "mic_capture.h"

/* /api/v1/mic: status, start (the answer is the sound itself) and stop. It
 * also answers an announcement's play while the microphone has the sound
 * path, and so comes before the announcement routes. Called only after API
 * admission. */
int c300x_http_mic_capture_route(struct c300x_mic_capture *mic, const struct c300x_announce *announce,
    struct c300x_video *video, int fd, const struct request *request);

#endif
