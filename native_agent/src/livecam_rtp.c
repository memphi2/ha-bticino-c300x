#include "livecam_rtp.h"
#include "media_base64.h"

#include <stdlib.h>
#include <string.h>

int c300x_livecam_rtp_init(struct c300x_livecam_rtp *rtp, int payload_type,
    c300x_livecam_nal_fn sink, void *context)
{
    memset(rtp, 0, sizeof(*rtp));
    rtp->nal = malloc(C300X_LIVECAM_NAL_MAX);
    rtp->payload_type = payload_type;
    rtp->sequence = -1;
    rtp->sink = sink;
    rtp->context = context;
    return rtp->nal != NULL;
}

void c300x_livecam_rtp_free(struct c300x_livecam_rtp *rtp)
{
    free(rtp->nal);
    memset(rtp, 0, sizeof(*rtp));
}

/* A unit in pieces: the first piece carries its type, the last one ends it. */
static void fragment(struct c300x_livecam_rtp *rtp, const unsigned char *payload, size_t len)
{
    unsigned char piece = payload[1];

    if (piece & 0x80) {
        rtp->nal[0] = (unsigned char)((payload[0] & 0xe0) | (piece & 0x1f));
        rtp->used = 1;
        rtp->open = 1;
    }
    if (!rtp->open) {
        return;
    }
    if (len - 2 > C300X_LIVECAM_NAL_MAX - rtp->used) {
        rtp->open = 0;
        rtp->dropped++;
        return;
    }
    memcpy(rtp->nal + rtp->used, payload + 2, len - 2);
    rtp->used += len - 2;
    if (piece & 0x40) {
        rtp->open = 0;
        rtp->sink(rtp->context, rtp->nal, rtp->used);
    }
}

void c300x_livecam_rtp_packet(struct c300x_livecam_rtp *rtp, const unsigned char *packet, size_t len)
{
    static const unsigned char delimiter[] = {0x09, 0xf0}; /* access unit delimiter */
    size_t start;
    int sequence, type, last;

    if (rtp->nal == NULL || len < 12 || (packet[0] >> 6) != 2 || (packet[1] & 0x7f) != rtp->payload_type) {
        return;
    }
    start = 12 + 4 * (size_t)(packet[0] & 0x0f);
    if ((packet[0] & 0x10) && len >= start + 4) {
        start += 4 + 4 * (((size_t)packet[start + 2] << 8) | packet[start + 3]);
    }
    if (packet[0] & 0x20) {
        /* The last byte counts the padding, itself included. */
        if (packet[len - 1] == 0 || packet[len - 1] > len) {
            return;
        }
        len -= packet[len - 1];
    }
    if (len <= start) {
        return;
    }
    sequence = (packet[2] << 8) | packet[3];
    last = packet[1] & 0x80;
    if (rtp->sequence >= 0 && sequence != ((rtp->sequence + 1) & 0xffff) && rtp->open) {
        /* A piece is missing: the unit it belonged to is not passed on. */
        rtp->open = 0;
        rtp->dropped++;
    }
    rtp->sequence = sequence;
    packet += start;
    len -= start;
    type = packet[0] & 0x1f;
    if (type >= 1 && type <= 23) {
        rtp->open = 0;
        rtp->sink(rtp->context, packet, len);
    } else if (type == 24) {
        /* Several whole units, each after its length. */
        for (size_t at = 1; at + 2 < len;) {
            size_t size = ((size_t)packet[at] << 8) | packet[at + 1];
            at += 2;
            if (size == 0 || size > len - at) {
                break;
            }
            rtp->sink(rtp->context, packet + at, size);
            at += size;
        }
    } else if (type == 28 && len > 2) {
        fragment(rtp, packet, len);
    }
    /* The marker ends a picture. The parser before the decoder would
     * otherwise keep it until the next picture's first unit arrives. */
    if (last) {
        rtp->sink(rtp->context, delimiter, sizeof(delimiter));
    }
}

void c300x_livecam_rtp_parameter_sets(struct c300x_livecam_rtp *rtp, const char *sets)
{
    while (rtp->nal != NULL && *sets != '\0') {
        char text[512];
        unsigned char unit[384];
        size_t text_len = strcspn(sets, ","), len = 0;

        if (text_len > 0 && text_len < sizeof(text)) {
            memcpy(text, sets, text_len);
            text[text_len] = '\0';
            if (c300x_media_base64_decode(C300X_BASE64_FIELD, text, unit, sizeof(unit), &len) && len > 0) {
                rtp->sink(rtp->context, unit, len);
            }
        }
        sets += text_len + (sets[text_len] == ',');
    }
}
