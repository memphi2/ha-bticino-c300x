#include "livecam_feed.h"
#include "livecam_player.h"
#include "time_util.h"

#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/uio.h>
#include <unistd.h>

/* A player that keeps up reads a picture within a frame or two. One that
 * started late or fell this far behind is put back to the present at the
 * next key frame. */
#define LAG_MAX_MS 300

static const unsigned char START[4] = {0, 0, 0, 1};

void c300x_livecam_feed_init(struct c300x_livecam_feed *feed)
{
    memset(feed, 0, sizeof(*feed));
}

long long c300x_livecam_feed_lag(const struct c300x_livecam_feed *feed, int queued, long long now)
{
    unsigned long long read = feed->written - (unsigned long long)(queued > 0 ? queued : 0);

    for (unsigned i = 0; i < feed->count; i++) {
        unsigned at = (feed->head + i) % C300X_LIVECAM_FEED_UNITS;
        if (feed->units[at].end > read) {
            return now - feed->units[at].ms;
        }
    }
    return 0;
}

/* Units the player has read are forgotten; a full log forgets its oldest. */
static void forget_read(struct c300x_livecam_feed *feed, int queued)
{
    unsigned long long read = feed->written - (unsigned long long)queued;

    while (feed->count > 0 && feed->units[feed->head].end <= read) {
        feed->head = (feed->head + 1) % C300X_LIVECAM_FEED_UNITS;
        feed->count--;
    }
}

static int put(struct c300x_livecam_player *player, const unsigned char *nal, size_t len, long long now)
{
    struct iovec parts[2] = {{(void *)START, sizeof(START)}, {(void *)nal, len}};
    struct c300x_livecam_feed *feed = &player->feed;
    unsigned at;

    if (writev(player->fd, parts, 2) != (ssize_t)(len + sizeof(START))) {
        return 0;
    }
    feed->written += len + sizeof(START);
    if (feed->count == C300X_LIVECAM_FEED_UNITS) {
        feed->head = (feed->head + 1) % C300X_LIVECAM_FEED_UNITS;
        feed->count--;
    }
    at = (feed->head + feed->count++) % C300X_LIVECAM_FEED_UNITS;
    feed->units[at].end = feed->written;
    feed->units[at].ms = now;
    return 1;
}

/* What the player has not read is taken back out of the pipe, and the key
 * frame that follows gets the parameter sets it needs in front of it. */
static int skip(struct c300x_livecam_player *player, long long now)
{
    static unsigned char waste[4096];
    struct c300x_livecam_feed *feed = &player->feed;
    ssize_t size;

    if (feed->sps_len == 0 || feed->pps_len == 0) {
        return 0;
    }
    while ((size = read(player->fd, waste, sizeof(waste))) > 0) {
    }
    if (size < 0 && errno != EAGAIN && errno != EWOULDBLOCK) {
        return 0;
    }
    feed->head = feed->count = 0;
    feed->skips++;
    return put(player, feed->sps, feed->sps_len, now) && put(player, feed->pps, feed->pps_len, now);
}

static void keep_set(struct c300x_livecam_feed *feed, const unsigned char *nal, size_t len, int type)
{
    if (len <= C300X_LIVECAM_FEED_SET_MAX) {
        memcpy(type == 7 ? feed->sps : feed->pps, nal, len);
        *(type == 7 ? &feed->sps_len : &feed->pps_len) = len;
    }
}

void c300x_livecam_player_unit(void *context, const unsigned char *nal, size_t len)
{
    struct c300x_livecam_player *player = context;
    struct c300x_livecam_feed *feed = &player->feed;
    int type = len > 0 ? nal[0] & 0x1f : 0, queued = 0;
    long long now = c300x_monotonic_ms(), lag;

    if (player->fd < 0 || len == 0) {
        return;
    }
    if (type == 7 || type == 8) {
        keep_set(feed, nal, len, type);
    }
    /* Pictures that build on one the player never got would only show errors.
     * A delimiter ends a picture that went in, and nothing else. */
    if ((player->resync && type >= 1 && type <= 4) || (type == 9 && !feed->picture)) {
        return;
    }
    if (ioctl(player->fd, FIONREAD, &queued) != 0) {
        player->resync = 1;
        player->dropped++;
        return;
    }
    forget_read(feed, queued);
    lag = c300x_livecam_feed_lag(feed, queued, now);
    feed->queued_max = queued > feed->queued_max ? queued : feed->queued_max;
    feed->lag_max_ms = lag > feed->lag_max_ms ? lag : feed->lag_max_ms;
    if (type == 5 && lag > LAG_MAX_MS && skip(player, now)) {
        queued = (int)(feed->sps_len + feed->pps_len + 2 * sizeof(START));
    }
    /* A unit goes in whole or not at all: a player that falls behind loses
     * pictures up to the next key frame, the agent never waits for it. */
    if ((size_t)queued + len + sizeof(START) + C300X_LIVECAM_PIPE_SLACK > (size_t)player->pipe_size
        || !put(player, nal, len, now)) {
        player->resync = 1;
        player->dropped++;
        return;
    }
    feed->picture = type >= 1 && type <= 5;
    if (type == 5) {
        player->resync = 0;
        player->key_frames++;
    }
}

void c300x_livecam_feed_json(const struct c300x_livecam_player *player, char *out, size_t out_len)
{
    const struct c300x_livecam_feed *feed = &player->feed;
    int queued = 0;

    if (player->fd < 0 || ioctl(player->fd, FIONREAD, &queued) != 0) {
        queued = 0;
    }
    snprintf(out, out_len, "{\"queued\":%d,\"queued_max\":%d,\"lag_ms\":%lld,\"lag_max_ms\":%lld,"
        "\"dropped\":%lu,\"skips\":%lu,\"key_frames\":%u}", queued, feed->queued_max,
        player->fd < 0 ? 0 : c300x_livecam_feed_lag(feed, queued, c300x_monotonic_ms()), feed->lag_max_ms,
        player->dropped, feed->skips, player->key_frames);
}
