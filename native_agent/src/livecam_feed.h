#ifndef C300X_LIVECAM_FEED_H
#define C300X_LIVECAM_FEED_H

#include <stddef.h>

/* The units in the player's pipe that it has not read yet: when each went in.
 * More than a second of units at the most a camera sends. */
#define C300X_LIVECAM_FEED_UNITS 512
#define C300X_LIVECAM_FEED_SET_MAX 256

struct c300x_livecam_feed {
    unsigned long long written;   /* bytes put in the pipe since the player started */
    struct {
        unsigned long long end;   /* where the unit ends in that count */
        long long ms;             /* when it went in */
    } units[C300X_LIVECAM_FEED_UNITS];
    unsigned head, count;
    unsigned char sps[C300X_LIVECAM_FEED_SET_MAX], pps[C300X_LIVECAM_FEED_SET_MAX];
    size_t sps_len, pps_len;
    int picture;                  /* the last unit in the pipe was part of a picture */
    int queued_max;               /* the most bytes the pipe held */
    long long lag_max_ms;         /* the oldest unread unit's greatest age */
    unsigned long skips;          /* times the unread units were taken out for a key frame */
};

struct c300x_livecam_player;

void c300x_livecam_feed_init(struct c300x_livecam_feed *feed);
/* How long the oldest unit the player has not read has been in the pipe. */
long long c300x_livecam_feed_lag(const struct c300x_livecam_feed *feed, int queued, long long now);
/* The player's pipe as one JSON object: no address, no picture. */
void c300x_livecam_feed_json(const struct c300x_livecam_player *player, char *out, size_t out_len);

#endif
