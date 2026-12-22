#ifndef C300X_SCOPED_SNAPSHOT_H
#define C300X_SCOPED_SNAPSHOT_H

#include <stddef.h>

#define C300X_SCOPED_SNAPSHOT_MAX (256 * 1024)
#define C300X_SCOPED_SNAPSHOT_AGE_MS 10000

struct c300x_scoped_snapshot;

/* Called only with authenticated RTP from a single admitted dialog. */
void c300x_scoped_snapshot_feed(struct c300x_scoped_snapshot **cache,
                               const unsigned char *rtp, size_t len, size_t offset, long long now);
unsigned char *c300x_scoped_snapshot_copy(const struct c300x_scoped_snapshot *cache,
                                          long long now, size_t *len);
void c300x_scoped_snapshot_clear(struct c300x_scoped_snapshot **cache);

#endif
