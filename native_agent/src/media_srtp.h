#ifndef C300X_MEDIA_SRTP_H
#define C300X_MEDIA_SRTP_H

/* libsrtp and libspeex as the station has them, loaded at first use; see media_srtp.c. */

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define RTSP_BACKCHANNEL_SPEEX_BITS_STORAGE 2048

#include "media_srtp_abi.h"

typedef struct {
    void *handle;
    int initialized;
    int available;
    int (*srtp_init)(void);
    int (*srtp_create)(c300x_srtp_t *session, const c300x_srtp_policy_t *policy);
    int (*srtp_dealloc)(c300x_srtp_t session);
    int (*srtp_protect)(c300x_srtp_t session, void *packet, int *len);
    int (*srtp_protect_rtcp)(c300x_srtp_t session, void *packet, int *len);
    int (*srtp_unprotect)(c300x_srtp_t session, void *packet, int *len);
    int (*srtp_unprotect_rtcp)(c300x_srtp_t session, void *packet, int *len);
    void (*crypto_policy_set_rtp_default)(c300x_srtp_crypto_policy_t *policy);
    void (*crypto_policy_set_rtcp_default)(c300x_srtp_crypto_policy_t *policy);
} c300x_srtp_api_t;

typedef struct {
    c300x_srtp_t audio;
    c300x_srtp_t video;
    c300x_srtp_t audio_in;
    c300x_srtp_t video_in;
    uint16_t audio_seq;
    uint32_t audio_timestamp;
    uint32_t audio_ssrc;
    uint32_t rtcp_sender_ssrc;
    int available;
} media_srtp_state_t;

typedef struct {
    void *handle;
    int initialized;
    int available;
    const void *(*speex_lib_get_mode)(int mode);
    void *(*speex_encoder_init)(const void *mode);
    void (*speex_encoder_destroy)(void *state);
    void (*speex_bits_init)(void *bits);
    void (*speex_bits_destroy)(void *bits);
    void (*speex_bits_reset)(void *bits);
    void (*speex_bits_read_from)(void *bits, char *bytes, int len);
    int (*speex_bits_write)(void *bits, char *bytes, int max_len);
    int (*speex_encode_int)(void *state, const int16_t *in, void *bits);
    void *(*speex_decoder_init)(const void *mode);
    void (*speex_decoder_destroy)(void *state);
    int (*speex_decode_int)(void *state, void *bits, int16_t *out);
} c300x_speex_api_t;

typedef union {
    long double align;
    unsigned char bytes[RTSP_BACKCHANNEL_SPEEX_BITS_STORAGE];
} c300x_speex_bits_storage_t;

typedef struct {
    void *state;
    c300x_speex_bits_storage_t bits;
    int initialized;
} c300x_speex_state_t;

extern c300x_srtp_api_t g_srtp_api;
extern c300x_speex_state_t g_speex_encoder;
extern c300x_speex_state_t g_speex_decoder;

c300x_srtp_api_t *srtp_api(void);
c300x_speex_api_t *speex_api(void);
bool speex_encode_pcm_frame(
    const int16_t *samples,
    unsigned char *out,
    size_t out_len,
    size_t *encoded_len
);
bool speex_decode_audio_frame(
    const unsigned char *payload,
    size_t payload_len,
    int16_t *samples,
    size_t sample_count
);
int media_srtp_init_state(
    media_srtp_state_t *state,
    const unsigned char *audio_key,
    const unsigned char *video_key
);
int media_srtp_init_audio_state(media_srtp_state_t *state, const unsigned char *audio_key);
void media_srtp_deinit_state(media_srtp_state_t *state);
int media_srtp_init_inbound(
    media_srtp_state_t *state,
    const unsigned char *audio_key,
    const unsigned char *video_key
);
int media_srtp_init_audio_inbound(media_srtp_state_t *state, const unsigned char *audio_key);

#endif
