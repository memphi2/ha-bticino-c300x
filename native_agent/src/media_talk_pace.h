#ifndef C300X_MEDIA_TALK_PACE_H
#define C300X_MEDIA_TALK_PACE_H

/* The 20 ms grid of the talk audio toward the station, on the monotonic
 * clock: one frame per slot, 50 a second, however often the media loop
 * wakes for other packets. */

#include <sys/time.h>

#define C300X_TALK_PACE_FRAME_MS 20
/* Slots a late loop sends back to back; older ones are left out. */
#define C300X_TALK_PACE_MAX_BURST 5

struct c300x_talk_pace {
    long long next_ms; /* The next slot; 0 before the first. */
};

/* The slots to send at now_ms, 0 to C300X_TALK_PACE_MAX_BURST, and in
 * *skipped the older ones a longer delay left out. The grid keeps its phase. */
int c300x_talk_pace_due(struct c300x_talk_pace *pace, long long now_ms, int *skipped);

/* The loop's wait until the next slot, at most one frame. */
struct timeval c300x_talk_pace_wait(const struct c300x_talk_pace *pace, long long now_ms);

#endif
