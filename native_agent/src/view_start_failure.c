#include "view_start_failure.h"

#include <stdio.h>
#include <string.h>

#include "media_unit.h"
#include "video_rtsp.h"

void c300x_view_start_sip_failed(struct c300x_video *video, const char *reason, const char *target)
{
    char sip_error[64], where[C300X_MEDIA_DEVADDR_LEN] = "";

    if (strcmp(reason, "answer_481") == 0) {
        (void)c300x_media_target_decode(target, where, sizeof(where));
        for (char *p = where; *p != '\0'; p++) {
            if (*p == '#') *p = '_';
        }
        snprintf(sip_error, sizeof(sip_error), C300X_VIEW_UNIT_NO_ANSWER ":%s", where);
        c300x_video_bridge_unit_no_answer(video, target);
    } else {
        snprintf(sip_error, sizeof(sip_error), "ondemand_sip_setup_failed:%s", reason);
    }
    c300x_video_bridge_set_error(video, sip_error);
    if (strcmp(reason, "answer_486") == 0) {
        c300x_video_bridge_station_busy(video);
    }
}
