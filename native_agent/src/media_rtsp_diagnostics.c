#include "media_bridge_state.h"
#include <stdio.h>

/* Publish the local reason and its counter together, including when the
 * client socket was closed by revocation before it could read a response. */
static void note_reject(media_bridge_t *bridge, unsigned long long *counter, const char *reason) {
    pthread_mutex_lock(&bridge->mutex);
    if (counter) ++*counter;
    snprintf(bridge->last_rtsp_reject_reason, sizeof(bridge->last_rtsp_reject_reason), "%s", reason);
    pthread_mutex_unlock(&bridge->mutex);
}

void rtsp_note_reject_reason(media_bridge_t *bridge, const char *reason) {
    note_reject(bridge, NULL, reason);
}

void rtsp_note_describe_reject(media_bridge_t *bridge, const char *reason) {
    note_reject(bridge, &bridge->rtsp_rejected_describes, reason);
}

void rtsp_note_play_failure(media_bridge_t *bridge, const char *reason) {
    note_reject(bridge, &bridge->rtsp_play_failures, reason);
}
