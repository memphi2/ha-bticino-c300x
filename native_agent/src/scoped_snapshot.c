#include "scoped_snapshot.h"

#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define PARAM_MAX 4096

struct c300x_scoped_snapshot {
    unsigned char images[2][C300X_SCOPED_SNAPSHOT_MAX];
    unsigned char sps[PARAM_MAX], pps[PARAM_MAX], parameter[PARAM_MAX];
    size_t sps_len, pps_len, parameter_len, used, image_len, fragment_start;
    long long at;
    uint32_t ssrc, timestamp;
    uint16_t seq;
    unsigned sps_id, pps_id, pps_sps, last_mb, fragment, build;
    bool seen, ended, bad, idr;
};

struct bits {
    const unsigned char *p;
    size_t n;
    unsigned octet, left, zeros;
};

static int bit(struct bits *b)
{
    if (!b->left) {
        if (!b->n) return -1;
        unsigned octet = *b->p++;
        --b->n;
        if (octet == 3 && b->zeros == 2) {
            if (!b->n || *b->p > 3) return -1;
            octet = *b->p++;
            --b->n;
            b->zeros = 0;
        }
        b->zeros = octet == 0 ? b->zeros + 1 : 0;
        b->octet = octet;
        b->left = 8;
    }
    return (int)((b->octet >> --b->left) & 1);
}

static bool ue(struct bits *b, unsigned *out)
{
    int v;
    unsigned n = 0, value = 1;
    while ((v = bit(b)) == 0 && ++n <= 24) {}
    if (v != 1 || n > 24) return false;
    while (n--) {
        if ((v = bit(b)) < 0) return false;
        value = (value << 1) | (unsigned)v;
    }
    *out = value - 1;
    return true;
}

static bool parameter(struct c300x_scoped_snapshot *c, const unsigned char *nal, size_t len, unsigned type)
{
    if (c->idr || len < 2 || len > PARAM_MAX) return false;
    struct bits b = {nal + 1, len - 1, 0, 0, 0};
    unsigned id, sps;
    if (type == 7) {
        for (unsigned i = 0; i < 24; ++i) if (bit(&b) < 0) return false;
        if (!ue(&b, &id) || id > 31) return false;
        if (len != c->sps_len || memcmp(c->sps, nal, len)) c->pps_len = 0;
        memcpy(c->sps, nal, len);
        c->sps_len = len;
        c->sps_id = id;
    } else {
        if (!ue(&b, &id) || id > 255 || !ue(&b, &sps) || sps > 31) return false;
        memcpy(c->pps, nal, len);
        c->pps_len = len;
        c->pps_sps = sps;
        c->pps_id = id;
    }
    return true;
}

static bool idr(struct c300x_scoped_snapshot *c, const unsigned char *nal, size_t n)
{
    if (n < 2) return false;
    struct bits b = {nal + 1, n - 1, 0, 0, 0};
    unsigned mb, type, pps;
    if (!c->sps_len || !c->pps_len || c->pps_sps != c->sps_id
        || !ue(&b, &mb) || !ue(&b, &type) || type > 9 || (type % 5 != 2 && type % 5 != 4)
        || !ue(&b, &pps) || pps != c->pps_id || (c->idr ? mb <= c->last_mb : mb != 0)) return false;
    c->idr = true;
    c->last_mb = mb;
    return true;
}

static const unsigned char startcode[] = {0, 0, 0, 1};

static bool append(struct c300x_scoped_snapshot *c, const unsigned char *p, size_t n)
{
    if (n > C300X_SCOPED_SNAPSHOT_MAX - c->used) return false;
    memcpy(c->images[c->build] + c->used, p, n);
    c->used += n;
    return true;
}

static bool nal(struct c300x_scoped_snapshot *c, const unsigned char *p, size_t n)
{
    unsigned type = *p & 31;
    if (*p & 128) return false;
    if (type == 5) return idr(c, p, n) && append(c, startcode, sizeof(startcode)) && append(c, p, n);
    if (type == 7 || type == 8) return parameter(c, p, n, type);
    /* Allow ordinary non-VCL metadata; never mix an IDR with any other VCL. */
    return type == 6 || (type >= 9 && type <= 12);
}

static bool stap(struct c300x_scoped_snapshot *c, const unsigned char *p, size_t n)
{
    for (size_t left = n; left;) {
        if (left < 3) return false;
        const unsigned char *part = p + n - left;
        size_t size = ((unsigned)part[0] << 8) | part[1];
        if (!size || size > left - 2 || (part[2] & 31) >= 24) return false;
        left -= size + 2;
    }
    while (n) {
        size_t size = ((unsigned)p[0] << 8) | p[1];
        if (!nal(c, p + 2, size)) return false;
        p += size + 2;
        n -= size + 2;
    }
    return true;
}

static bool fu(struct c300x_scoped_snapshot *c, const unsigned char *p, size_t n)
{
    if (n < 3 || (p[0] & 128) || (p[1] & 32) || (p[1] & 192) == 192) return false;
    unsigned type = p[1] & 31;
    unsigned char header = (p[0] & 224) | type;
    if (type != 5 && type != 7 && type != 8) return false;
    if (p[1] & 128) {
        if (c->fragment) return false;
        c->fragment = header;
        if (type == 5) {
            if (!append(c, startcode, sizeof(startcode))) return false;
            c->fragment_start = c->used;
            if (!append(c, &header, 1)) return false;
        } else {
            c->parameter[0] = header;
            c->parameter_len = 1;
        }
    } else if (c->fragment != header) {
        return false;
    }
    if (type == 5) {
        if (!append(c, p + 2, n - 2)) return false;
    } else {
        if (n - 2 > PARAM_MAX - c->parameter_len) return false;
        memcpy(c->parameter + c->parameter_len, p + 2, n - 2);
        c->parameter_len += n - 2;
    }
    if (!(p[1] & 64)) return true;
    c->fragment = 0;
    return type == 5 ? idr(c, c->images[c->build] + c->fragment_start, c->used - c->fragment_start)
                     : parameter(c, c->parameter, c->parameter_len, type);
}

static void publish(struct c300x_scoped_snapshot *c, long long now)
{
    /* A complete candidate replaces the last still; partial packets never do. */
    size_t prefix = 2 * sizeof(startcode) + c->sps_len + c->pps_len;
    if (now <= 0 || !c->idr || c->bad || c->fragment || prefix > C300X_SCOPED_SNAPSHOT_MAX - c->used) return;
    unsigned char *buf = c->images[c->build];
    memmove(buf + prefix, buf, c->used);
    memcpy(buf, startcode, sizeof(startcode));
    memcpy(buf + sizeof(startcode), c->sps, c->sps_len);
    memcpy(buf + sizeof(startcode) + c->sps_len, startcode, sizeof(startcode));
    memcpy(buf + 2 * sizeof(startcode) + c->sps_len, c->pps, c->pps_len);
    c->at = now;
    c->image_len = prefix + c->used;
    c->build ^= 1;
}

static uint32_t read32(const unsigned char *p)
{
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3];
}

void c300x_scoped_snapshot_feed(struct c300x_scoped_snapshot **cache,
                               const unsigned char *rtp, size_t len, size_t offset, long long now)
{
    if (offset < 12 || offset >= len) return;
    if (rtp[0] & 32) {
        const size_t padding = rtp[len - 1];
        if (!padding || padding >= len - offset) return;
        len -= padding;
    }
    if (!*cache && !(*cache = calloc(1, sizeof(**cache)))) return;
    struct c300x_scoped_snapshot *c = *cache;
    uint16_t seq = ((unsigned)rtp[2] << 8) | rtp[3];
    uint32_t ssrc = read32(rtp + 8), ts = read32(rtp + 4);
    const bool same_sender = c->seen && c->ssrc == ssrc;
    const bool gap = same_sender && (uint16_t)(c->seq + 1) != seq;
    if (!same_sender || gap) {
        c->sps_len = c->pps_len = 0;
        if (!same_sender) c->image_len = 0;
    }
    if (!same_sender || c->timestamp != ts) {
        c->used = c->fragment = 0;
        c->bad = c->ended = c->idr = false;
    }
    c->seen = true;
    c->ssrc = ssrc;
    c->timestamp = ts;
    c->seq = seq;
    const unsigned char *p = rtp + offset;
    unsigned type = p[0] & 31;
    if (gap || c->ended || (p[0] & 128)) c->bad = true;
    if (!c->bad) {
        size_t size = len - offset;
        if (type == 28) c->bad = !fu(c, p, size);
        else if (c->fragment) c->bad = true;
        else c->bad = !(type == 24 ? size > 1 && stap(c, p + 1, size - 1) : nal(c, p, size));
    }
    if (rtp[1] & 128) {
        publish(c, now);
        c->ended = true;
    }
}

unsigned char *c300x_scoped_snapshot_copy(const struct c300x_scoped_snapshot *c, long long now, size_t *len)
{
    *len = 0;
    if (!c || !c->image_len || now < c->at || now - c->at > C300X_SCOPED_SNAPSHOT_AGE_MS) return NULL;
    unsigned char *copy = malloc(c->image_len);
    if (copy) {
        memcpy(copy, c->images[c->build ^ 1], c->image_len);
        *len = c->image_len;
    }
    return copy;
}

void c300x_scoped_snapshot_clear(struct c300x_scoped_snapshot **cache)
{
    free(*cache);
    *cache = NULL;
}
