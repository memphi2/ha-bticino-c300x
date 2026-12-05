#ifndef C300X_MEDIA_RING_SILENCE_H
#define C300X_MEDIA_RING_SILENCE_H

/* The ring preview's audio track: the station sends no door audio before
 * the ring is answered, but players that map an audio track (HomeKit's
 * ffmpeg with sound on) do not start without one. A client that sets the
 * track up gets PCMU silence, 160 bytes of 0xFF every 20 ms on the ring's
 * own loop; one that does not gets no audio packet and costs nothing. */

#include <sys/time.h>

#include "media_bridge_state.h"
#include "media_talk_pace.h"

#define C300X_RING_SILENCE_PAYLOAD_TYPE 0
#define C300X_RING_SILENCE_FRAME_BYTES 160

struct c300x_ring_silence {
    struct c300x_talk_pace pace; /* Runs while a client gets the track; 0 otherwise. */
    long long idle_until; /* With no such client: when to look again. */
};

/* SETUP of the track: its channel and a sequence, timestamp and SSRC of its own. */
void c300x_ring_silence_setup_locked(rtsp_client_slot_t *slot, int channel);

/* Sends the frames due at now_ms to the ring preview clients that set the
 * track up and play. Takes the bridge lock; call while the ring is unanswered. */
void c300x_ring_silence_tick(media_bridge_t *bridge, struct c300x_ring_silence *silence, long long now_ms);

/* The ring loop's wait: until the next frame, at most one frame. */
struct timeval c300x_ring_silence_wait(const struct c300x_ring_silence *silence, long long now_ms);

#endif
