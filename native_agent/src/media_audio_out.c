#include "media_audio_out.h"

#include <string.h>

#define FRAME_SAMPLES 160
#define PCMU_PAYLOAD_TYPE 0

static void store16(unsigned char *at, uint16_t value)
{
    at[0] = (unsigned char)(value >> 8);
    at[1] = (unsigned char)value;
}

static void store32(unsigned char *at, uint32_t value)
{
    store16(at, (uint16_t)(value >> 16));
    store16(at + 2, (uint16_t)value);
}

bool c300x_audio_out_send(struct c300x_audio_out *out, pthread_mutex_t *lock,
                          const unsigned char *source_packet, const unsigned char *payload,
                          size_t payload_len, bool marker, c300x_audio_out_send_fn send, void *context)
{
    unsigned char packet[12 + FRAME_SAMPLES];

    if (out == NULL || lock == NULL || source_packet == NULL || payload == NULL || payload_len == 0 || send == NULL)
        return false;
    for (size_t offset = 0; offset < payload_len;) {
        size_t take = payload_len - offset < FRAME_SAMPLES ? payload_len - offset : FRAME_SAMPLES;
        pthread_mutex_lock(lock);
        if (!out->started) {
            out->seq = (uint16_t)((source_packet[2] << 8) | source_packet[3]);
            out->timestamp = ((uint32_t)source_packet[4] << 24) | ((uint32_t)source_packet[5] << 16)
                | ((uint32_t)source_packet[6] << 8) | source_packet[7];
            out->started = true;
        }
        uint16_t seq = out->seq++;
        uint32_t timestamp = out->timestamp;
        out->timestamp += (uint32_t)take;
        pthread_mutex_unlock(lock);

        packet[0] = 0x80;
        packet[1] = (unsigned char)((offset + take >= payload_len && marker ? 0x80 : 0) | PCMU_PAYLOAD_TYPE);
        store16(packet + 2, seq);
        store32(packet + 4, timestamp);
        memcpy(packet + 8, source_packet + 8, 4);
        memcpy(packet + 12, payload + offset, take);
        send(context, packet, 12 + take);
        offset += take;
    }
    return true;
}
