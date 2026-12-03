#include "media_talk_pace.h"

int c300x_talk_pace_due(struct c300x_talk_pace *pace, long long now_ms, int *skipped) {
    long long slots;

    *skipped = 0;
    if (pace->next_ms == 0) {
        pace->next_ms = now_ms + C300X_TALK_PACE_FRAME_MS;
        return 1;
    }
    if (now_ms < pace->next_ms) {
        return 0;
    }
    slots = (now_ms - pace->next_ms) / C300X_TALK_PACE_FRAME_MS + 1;
    pace->next_ms += slots * C300X_TALK_PACE_FRAME_MS;
    if (slots > C300X_TALK_PACE_MAX_BURST) {
        long long left_out = slots - C300X_TALK_PACE_MAX_BURST;
        /* Bounded for the RTP timestamp it moves: 16 bits of slots are 21 minutes. */
        *skipped = left_out > 0xffff ? 0xffff : (int)left_out;
        slots = C300X_TALK_PACE_MAX_BURST;
    }
    return (int)slots;
}

struct timeval c300x_talk_pace_wait(const struct c300x_talk_pace *pace, long long now_ms) {
    struct timeval wait = {0, C300X_TALK_PACE_FRAME_MS * 1000};
    long long left = pace->next_ms - now_ms;

    if (pace->next_ms != 0 && left < C300X_TALK_PACE_FRAME_MS) {
        wait.tv_usec = left > 0 ? (suseconds_t)(left * 1000) : 0;
    }
    return wait;
}
