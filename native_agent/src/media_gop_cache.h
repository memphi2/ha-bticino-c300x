#ifndef C300X_MEDIA_GOP_CACHE_H
#define C300X_MEDIA_GOP_CACHE_H

#include "media_rtsp_clients.h"

#include <stddef.h>

/* Bounds of the cached keyframe group: bytes of whole RTP packets, packets,
 * and RTP time from its IDR access unit (90 kHz clock). The station's
 * groups reach 562 KB in 461 packets on the high stream (190 KB on the low
 * one), and its IDRs come up to 1.93 s apart, the group's last frame 1.87 s
 * after its IDR. Only the bytes a group fills are resident. */
#define C300X_MEDIA_GOP_CACHE_BYTES (1024u * 1024u)
#define C300X_MEDIA_GOP_CACHE_PACKETS 1024u
#define C300X_MEDIA_GOP_CACHE_MAX_MS 3000u

/* Where a video packet comes from: a ring's call or an on-demand view. */
enum c300x_media_gop_source {
    C300X_MEDIA_GOP_RING = 1,
    C300X_MEDIA_GOP_ONDEMAND = 2,
};

/* Sends one RTP packet of the station's H.264 video to the RTSP targets.
 * A target that has not had video yet starts with the cached group (SPS, PPS
 * and IDR first) or waits for the next IDR; each one gets its own sequence
 * numbers and timestamps. The first `direct` targets instead take every
 * packet as it comes, as the station numbers it (a fixed view's own client on
 * Low). A stream's first group that is noise instead of a picture starts no
 * target of either kind. The cache and the targets follow one source at a
 * time: the other one's packets go nowhere until the first has been reset or
 * idle for a second; a direct target gets them as they come. Consumes the
 * targets' descriptors and writer references, also for a packet it drops.
 * Call without the bridge lock. */
void c300x_media_gop_forward(enum c300x_media_gop_source source, const rtsp_send_target_t *targets,
                             size_t count, size_t direct, const unsigned char *packet, size_t packet_len);

/* That source's session ended: forget its stream and free the cache. A
 * cache that follows the other source stays. */
void c300x_media_gop_reset(enum c300x_media_gop_source source);

/* The video status' "first_keyframe": the first keyframe of the last stream
 * whose first keyframe came whole, and whether its group was kept from the
 * clients as noise; null before the first one. Kept in memory. */
#define C300X_MEDIA_GOP_START_JSON_SIZE 192
void c300x_media_gop_start_json(char *out, size_t out_len);

#endif
