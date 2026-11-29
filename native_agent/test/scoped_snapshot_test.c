#include "../src/scoped_snapshot.h"

#include <assert.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>

static struct c300x_scoped_snapshot *cache;
static unsigned seq = 65532;
static unsigned ssrc = 1;
static const unsigned char sps[] = {0x67,0x42,0xc0,0x0a,0x80};
static const unsigned char pps[] = {0x68,0xc0};
static const unsigned char idr[] = {0x65,0xb8,0x42};
static const unsigned char expected[] = {
    0,0,0,1, 0x67,0x42,0xc0,0x0a,0x80, 0,0,0,1, 0x68,0xc0, 0,0,0,1, 0x65,0xb8,0x42,
};

static void packet(const unsigned char *payload, size_t len, unsigned ts, bool end)
{
    unsigned char rtp[2048] = {
        0x80, (unsigned char)(98 | (end ? 128 : 0)), seq>>8, seq,
        ts>>24, ts>>16, ts>>8, ts, 0,0,0,ssrc,
    };
    assert(len <= sizeof(rtp) - 12);
    memcpy(rtp + 12, payload, len);
    ++seq;
    c300x_scoped_snapshot_feed(&cache, rtp, len + 12, 12, 1000);
}

static void primed(unsigned ts)
{
    packet(sps, sizeof(sps), ts, false);
    packet(pps, sizeof(pps), ts, false);
}

static void matches(long long now, bool present)
{
    size_t len = 100;
    unsigned char *copy = c300x_scoped_snapshot_copy(cache, now, &len);
    if (present) {
        assert(copy && len == sizeof(expected) && !memcmp(copy, expected, len));
    } else {
        assert(!copy && !len);
    }
    free(copy);
}

int main(void)
{
    const unsigned char start[] = {0x7c,0x85,0xb8}, end[] = {0x7c,0x45,0x42};
    primed(1);
    packet(start, sizeof(start), 1, false);
    matches(1000, false);
    packet(end, sizeof(end), 1, true);
    matches(1000, true);
    matches(1000 + C300X_SCOPED_SNAPSHOT_AGE_MS, true);
    matches(1001 + C300X_SCOPED_SNAPSHOT_AGE_MS, false);
    matches(999, false);

    /* Same dialog, another SSRC: do not reuse its last still or parameter sets. */
    ++ssrc;
    packet(idr, sizeof(idr), 2, true);
    matches(1000, false);
    c300x_scoped_snapshot_clear(&cache);

    primed(1);
    packet(start, sizeof(start), 1, false);
    ++seq;
    packet(end, sizeof(end), 1, true);
    matches(1000, false);
    packet(idr, sizeof(idr), 2, true); /* Even the next IDR cannot reuse pre-gap PS. */
    matches(1000, false);
    primed(3);
    packet(idr, sizeof(idr), 3, true);
    matches(1000, true);
    c300x_scoped_snapshot_clear(&cache);

    primed(1);
    const unsigned char wrong_pps[] = {0x65,0xb4}; /* PPS 1. */
    packet(wrong_pps, sizeof(wrong_pps), 1, true);
    matches(1000, false);
    packet(start, sizeof(start), 2, true); /* Marker is not evidence of FU completion. */
    packet(end, sizeof(end), 2, true);
    matches(1000, false);
    const unsigned char malformed_stap[] = {0x78,0,3,0x65,0xb8,0x42,0,4,0x68};
    packet(malformed_stap, sizeof(malformed_stap), 3, true);
    matches(1000, false);
    const unsigned char nonfirst_slice[] = {0x65,0x4e}; /* first_mb_in_slice=1 */
    packet(nonfirst_slice, sizeof(nonfirst_slice), 4, true);
    matches(1000, false);
    packet(idr, sizeof(idr), 5, false);
    const unsigned char nonidr[] = {0x41,0xb8};
    packet(nonidr, sizeof(nonidr), 5, true);
    matches(1000, false);

    unsigned char chunk[1024] = {0x7c,5};
    packet(start, sizeof(start), 6, false);
    for (size_t i = 0; i <= C300X_SCOPED_SNAPSHOT_MAX / (sizeof(chunk) - 2); ++i)
        packet(chunk, sizeof(chunk), 6, false);
    packet(end, sizeof(end), 6, true);
    matches(1000, false);
    packet(idr, sizeof(idr), 7, true);
    matches(1000, true);
    c300x_scoped_snapshot_clear(&cache);
    matches(1000, false);
}
