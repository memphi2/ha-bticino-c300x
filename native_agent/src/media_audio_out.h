#ifndef C300X_MEDIA_AUDIO_OUT_H
#define C300X_MEDIA_AUDIO_OUT_H

#include <pthread.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

/* The RTP numbering of one audio output: the shared clients, or one fixed
 * view. Each output counts on its own, from the first source packet after
 * its reset, so two outputs never share or skip numbers. */
struct c300x_audio_out {
    bool started;
    uint16_t seq;
    uint32_t timestamp;
};

typedef void (*c300x_audio_out_send_fn)(void *context, const unsigned char *packet, size_t len);

static inline void c300x_audio_out_reset(struct c300x_audio_out *out) { memset(out, 0, sizeof(*out)); }

/* PCMU payload as packets of at most 160 samples, numbered by out under
 * lock and handed to send outside it. The source's SSRC is kept; only the
 * last packet carries the marker. */
bool c300x_audio_out_send(struct c300x_audio_out *out, pthread_mutex_t *lock,
                          const unsigned char *source_packet, const unsigned char *payload,
                          size_t payload_len, bool marker, c300x_audio_out_send_fn send, void *context);

#endif
