#include "media_srtp.h"

#include "c300x_agent.h"
#include "media_bridge_state.h"
#include "media_ids.h"

#include <dlfcn.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "pthread_compat.h"

static pthread_mutex_t g_srtp_mutex = PTHREAD_MUTEX_INITIALIZER;
c300x_srtp_api_t g_srtp_api;
static pthread_mutex_t g_speex_mutex = PTHREAD_MUTEX_INITIALIZER;
static c300x_speex_api_t g_speex_api;
c300x_speex_state_t g_speex_encoder;
c300x_speex_state_t g_speex_decoder;

static int srtp_load_symbol(void *handle, const char *name, void *out, size_t out_len) {
    void *symbol = dlsym(handle, name);
    if (symbol == NULL || out == NULL || out_len != sizeof(symbol)) {
        return 0;
    }
    memcpy(out, &symbol, out_len);
    return 1;
}

c300x_srtp_api_t *srtp_api(void) {
    pthread_mutex_lock(&g_srtp_mutex);
    if (!g_srtp_api.initialized) {
        void *handle = dlopen("libsrtp.so.1", RTLD_NOW | RTLD_LOCAL);
        g_srtp_api.initialized = 1;
        if (handle != NULL
            && srtp_load_symbol(handle, "srtp_init", &g_srtp_api.srtp_init, sizeof(g_srtp_api.srtp_init))
            && srtp_load_symbol(handle, "srtp_create", &g_srtp_api.srtp_create, sizeof(g_srtp_api.srtp_create))
            && srtp_load_symbol(handle, "srtp_dealloc", &g_srtp_api.srtp_dealloc, sizeof(g_srtp_api.srtp_dealloc))
            && srtp_load_symbol(handle, "srtp_protect", &g_srtp_api.srtp_protect, sizeof(g_srtp_api.srtp_protect))
            && srtp_load_symbol(
                handle,
                "srtp_protect_rtcp",
                &g_srtp_api.srtp_protect_rtcp,
                sizeof(g_srtp_api.srtp_protect_rtcp)
            )
            && srtp_load_symbol(
                handle,
                "srtp_unprotect",
                &g_srtp_api.srtp_unprotect,
                sizeof(g_srtp_api.srtp_unprotect)
            )
            && srtp_load_symbol(
                handle,
                "srtp_unprotect_rtcp",
                &g_srtp_api.srtp_unprotect_rtcp,
                sizeof(g_srtp_api.srtp_unprotect_rtcp)
            )
            && srtp_load_symbol(
                handle,
                "crypto_policy_set_rtp_default",
                &g_srtp_api.crypto_policy_set_rtp_default,
                sizeof(g_srtp_api.crypto_policy_set_rtp_default)
            )
            && srtp_load_symbol(
                handle,
                "crypto_policy_set_rtcp_default",
                &g_srtp_api.crypto_policy_set_rtcp_default,
                sizeof(g_srtp_api.crypto_policy_set_rtcp_default)
            )
            && g_srtp_api.srtp_init() == 0) {
            g_srtp_api.handle = handle;
            g_srtp_api.available = 1;
        } else {
            if (handle != NULL) {
                dlclose(handle);
            }
            memset(&g_srtp_api, 0, sizeof(g_srtp_api));
            g_srtp_api.initialized = 1;
        }
    }
    c300x_srtp_api_t *api = g_srtp_api.available ? &g_srtp_api : NULL;
    pthread_mutex_unlock(&g_srtp_mutex);
    return api;
}

c300x_speex_api_t *speex_api(void) {
    pthread_mutex_lock(&g_speex_mutex);
    if (!g_speex_api.initialized) {
        void *handle = dlopen("libspeex.so.1", RTLD_NOW | RTLD_LOCAL);
        g_speex_api.initialized = 1;
        if (handle != NULL
            && srtp_load_symbol(
                handle,
                "speex_lib_get_mode",
                &g_speex_api.speex_lib_get_mode,
                sizeof(g_speex_api.speex_lib_get_mode)
            )
            && srtp_load_symbol(
                handle,
                "speex_encoder_init",
                &g_speex_api.speex_encoder_init,
                sizeof(g_speex_api.speex_encoder_init)
            )
            && srtp_load_symbol(
                handle,
                "speex_encoder_destroy",
                &g_speex_api.speex_encoder_destroy,
                sizeof(g_speex_api.speex_encoder_destroy)
            )
            && srtp_load_symbol(
                handle,
                "speex_bits_init",
                &g_speex_api.speex_bits_init,
                sizeof(g_speex_api.speex_bits_init)
            )
            && srtp_load_symbol(
                handle,
                "speex_bits_destroy",
                &g_speex_api.speex_bits_destroy,
                sizeof(g_speex_api.speex_bits_destroy)
            )
            && srtp_load_symbol(
                handle,
                "speex_bits_reset",
                &g_speex_api.speex_bits_reset,
                sizeof(g_speex_api.speex_bits_reset)
            )
            && srtp_load_symbol(
                handle,
                "speex_bits_write",
                &g_speex_api.speex_bits_write,
                sizeof(g_speex_api.speex_bits_write)
            )
            && srtp_load_symbol(
                handle,
                "speex_bits_read_from",
                &g_speex_api.speex_bits_read_from,
                sizeof(g_speex_api.speex_bits_read_from)
            )
            && srtp_load_symbol(
                handle,
                "speex_encode_int",
                &g_speex_api.speex_encode_int,
                sizeof(g_speex_api.speex_encode_int)
            )
            && srtp_load_symbol(
                handle,
                "speex_decoder_init",
                &g_speex_api.speex_decoder_init,
                sizeof(g_speex_api.speex_decoder_init)
            )
            && srtp_load_symbol(
                handle,
                "speex_decoder_destroy",
                &g_speex_api.speex_decoder_destroy,
                sizeof(g_speex_api.speex_decoder_destroy)
            )
            && srtp_load_symbol(
                handle,
                "speex_decode_int",
                &g_speex_api.speex_decode_int,
                sizeof(g_speex_api.speex_decode_int)
            )) {
            g_speex_api.handle = handle;
            g_speex_api.available = 1;
        } else {
            if (handle != NULL) {
                dlclose(handle);
            }
            memset(&g_speex_api, 0, sizeof(g_speex_api));
            g_speex_api.initialized = 1;
        }
    }
    c300x_speex_api_t *api = g_speex_api.available ? &g_speex_api : NULL;
    pthread_mutex_unlock(&g_speex_mutex);
    return api;
}

bool speex_encode_pcm_frame(
    const int16_t *samples,
    unsigned char *out,
    size_t out_len,
    size_t *encoded_len
) {
    bool ok = false;
    c300x_speex_api_t *api = speex_api();

    if (api == NULL || samples == NULL || out == NULL || encoded_len == NULL) {
        return false;
    }
    pthread_mutex_lock(&g_speex_mutex);
    if (!g_speex_encoder.initialized) {
        const void *mode = api->speex_lib_get_mode(0);
        g_speex_encoder.state = mode != NULL ? api->speex_encoder_init(mode) : NULL;
        if (g_speex_encoder.state != NULL) {
            api->speex_bits_init(g_speex_encoder.bits.bytes);
            g_speex_encoder.initialized = 1;
        }
    }
    if (g_speex_encoder.initialized && g_speex_encoder.state != NULL) {
        int written;
        api->speex_bits_reset(g_speex_encoder.bits.bytes);
        (void)api->speex_encode_int(
            g_speex_encoder.state,
            samples,
            g_speex_encoder.bits.bytes
        );
        written = api->speex_bits_write(
            g_speex_encoder.bits.bytes,
            (char *)out,
            (int)out_len
        );
        if (written > 0 && (size_t)written <= out_len) {
            *encoded_len = (size_t)written;
            ok = true;
        }
    }
    pthread_mutex_unlock(&g_speex_mutex);
    return ok;
}

bool speex_decode_audio_frame(
    const unsigned char *payload,
    size_t payload_len,
    int16_t *samples,
    size_t sample_count
) {
    bool ok = false;
    c300x_speex_api_t *api = speex_api();

    if (
        api == NULL
        || payload == NULL
        || payload_len == 0
        || samples == NULL
        || sample_count < RTSP_AUDIO_FRAME_SAMPLES
    ) {
        return false;
    }
    pthread_mutex_lock(&g_speex_mutex);
    if (!g_speex_decoder.initialized) {
        const void *mode = api->speex_lib_get_mode(0);
        g_speex_decoder.state = mode != NULL ? api->speex_decoder_init(mode) : NULL;
        if (g_speex_decoder.state != NULL) {
            api->speex_bits_init(g_speex_decoder.bits.bytes);
            g_speex_decoder.initialized = 1;
        }
    }
    if (g_speex_decoder.initialized && g_speex_decoder.state != NULL) {
        api->speex_bits_reset(g_speex_decoder.bits.bytes);
        api->speex_bits_read_from(
            g_speex_decoder.bits.bytes,
            (char *)payload,
            (int)payload_len
        );
        ok = api->speex_decode_int(
            g_speex_decoder.state,
            g_speex_decoder.bits.bytes,
            samples
        ) == 0;
    }
    pthread_mutex_unlock(&g_speex_mutex);
    return ok;
}

static int create_srtp_session(c300x_srtp_api_t *api, const unsigned char *key, c300x_srtp_t *session) {
    c300x_srtp_policy_t policy;

    if (api == NULL || key == NULL || session == NULL) {
        return 0;
    }
    memset(&policy, 0, sizeof(policy));
    policy.ssrc.type = 3; /* ssrc_any_outbound in libsrtp 1.x. */
    api->crypto_policy_set_rtp_default(&policy.rtp);
    api->crypto_policy_set_rtcp_default(&policy.rtcp);
    policy.key = (unsigned char *)key;
    policy.window_size = 128;
    policy.allow_repeat_tx = 1;
    return api->srtp_create(session, &policy) == 0;
}

static int create_srtp_inbound_session(c300x_srtp_api_t *api, const unsigned char *key, c300x_srtp_t *session) {
    c300x_srtp_policy_t policy;

    if (api == NULL || key == NULL || session == NULL) {
        return 0;
    }
    memset(&policy, 0, sizeof(policy));
    policy.ssrc.type = 2; /* ssrc_any_inbound in libsrtp 1.x. */
    api->crypto_policy_set_rtp_default(&policy.rtp);
    api->crypto_policy_set_rtcp_default(&policy.rtcp);
    policy.key = (unsigned char *)key;
    policy.window_size = 128;
    policy.allow_repeat_tx = 1;
    return api->srtp_create(session, &policy) == 0;
}

int media_srtp_init_state(
    media_srtp_state_t *state,
    const unsigned char *audio_key,
    const unsigned char *video_key
) {
    c300x_srtp_api_t *api = srtp_api();

    if (api == NULL || state == NULL) {
        return 0;
    }
    memset(state, 0, sizeof(*state));
    if (!create_srtp_session(api, audio_key, &state->audio)) {
        return 0;
    }
    if (!create_srtp_session(api, video_key, &state->video)) {
        api->srtp_dealloc(state->audio);
        memset(state, 0, sizeof(*state));
        return 0;
    }
    fill_random_bytes((unsigned char *)&state->audio_ssrc, sizeof(state->audio_ssrc));
    fill_random_bytes((unsigned char *)&state->rtcp_sender_ssrc, sizeof(state->rtcp_sender_ssrc));
    fill_random_bytes((unsigned char *)&state->audio_seq, sizeof(state->audio_seq));
    fill_random_bytes((unsigned char *)&state->audio_timestamp, sizeof(state->audio_timestamp));
    if (state->audio_ssrc == 0) {
        state->audio_ssrc = 0x48414341U;
    }
    if (state->rtcp_sender_ssrc == 0) {
        state->rtcp_sender_ssrc = 0x48414352U;
    }
    state->available = 1;
    return 1;
}

int media_srtp_init_audio_state(media_srtp_state_t *state, const unsigned char *audio_key) {
    c300x_srtp_api_t *api = srtp_api();

    if (api == NULL || state == NULL) {
        return 0;
    }
    memset(state, 0, sizeof(*state));
    if (!create_srtp_session(api, audio_key, &state->audio)) {
        return 0;
    }
    fill_random_bytes((unsigned char *)&state->audio_ssrc, sizeof(state->audio_ssrc));
    fill_random_bytes((unsigned char *)&state->rtcp_sender_ssrc, sizeof(state->rtcp_sender_ssrc));
    fill_random_bytes((unsigned char *)&state->audio_seq, sizeof(state->audio_seq));
    fill_random_bytes((unsigned char *)&state->audio_timestamp, sizeof(state->audio_timestamp));
    if (state->audio_ssrc == 0) {
        state->audio_ssrc = 0x48414341U;
    }
    if (state->rtcp_sender_ssrc == 0) {
        state->rtcp_sender_ssrc = 0x48414352U;
    }
    state->available = 1;
    return 1;
}

void media_srtp_deinit_state(media_srtp_state_t *state) {
    c300x_srtp_api_t *api = srtp_api();

    if (api == NULL || state == NULL) {
        return;
    }
    if (state->audio != NULL) {
        api->srtp_dealloc(state->audio);
    }
    if (state->video != NULL) {
        api->srtp_dealloc(state->video);
    }
    if (state->audio_in != NULL) {
        api->srtp_dealloc(state->audio_in);
    }
    if (state->video_in != NULL) {
        api->srtp_dealloc(state->video_in);
    }
    memset(state, 0, sizeof(*state));
}

int media_srtp_init_inbound(
    media_srtp_state_t *state,
    const unsigned char *audio_key,
    const unsigned char *video_key
) {
    c300x_srtp_api_t *api = srtp_api();

    if (api == NULL || state == NULL) {
        return 0;
    }
    if (!create_srtp_inbound_session(api, audio_key, &state->audio_in)) {
        return 0;
    }
    if (!create_srtp_inbound_session(api, video_key, &state->video_in)) {
        api->srtp_dealloc(state->audio_in);
        state->audio_in = NULL;
        return 0;
    }
    return 1;
}

int media_srtp_init_audio_inbound(media_srtp_state_t *state, const unsigned char *audio_key) {
    c300x_srtp_api_t *api = srtp_api();

    if (api == NULL || state == NULL) {
        return 0;
    }
    return create_srtp_inbound_session(api, audio_key, &state->audio_in);
}
