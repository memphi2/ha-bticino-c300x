#include "media_ids.h"

#include "c300x_agent.h"
#include "media_base64.h"
#include "media_sip.h"
#include "sha256.h"

#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#define MEDIA_INSTANCE_UUID_NAMESPACE "ha-bticino-c300x:sip-instance:"

void fill_random_bytes(unsigned char *out, size_t len) {
    FILE *fp = fopen("/dev/urandom", "rb");
    size_t done = 0;

    if (fp != NULL) {
        done = fread(out, 1, len, fp);
        fclose(fp);
    }
    if (done < len) {
        unsigned int seed = (unsigned int)time(NULL) ^ (unsigned int)getpid() ^ (unsigned int)(uintptr_t)out;
        for (size_t index = done; index < len; index++) {
            seed = seed * 1103515245U + 12345U;
            out[index] = (unsigned char)((seed >> 16) & 0xff);
        }
    }
}

/* Call-ID, tags and branches must not be guessable from the clock and pid:
 * whoever knows them can end or take over the dialog. */
long random_sip_id(void) {
    unsigned long value = 0;
    fill_random_bytes((unsigned char *)&value, sizeof(value));
    return (long)(value & (unsigned long)LONG_MAX);
}

static bool format_uuid_bytes(const unsigned char *bytes, char *out, size_t out_len) {
    if (bytes == NULL || out == NULL || out_len < MEDIA_INSTANCE_UUID_LEN) {
        return false;
    }
    return snprintf(
        out,
        out_len,
        "%02x%02x%02x%02x-%02x%02x-%02x%02x-%02x%02x-%02x%02x%02x%02x%02x%02x",
        bytes[0],
        bytes[1],
        bytes[2],
        bytes[3],
        bytes[4],
        bytes[5],
        bytes[6],
        bytes[7],
        bytes[8],
        bytes[9],
        bytes[10],
        bytes[11],
        bytes[12],
        bytes[13],
        bytes[14],
        bytes[15]
    ) == MEDIA_INSTANCE_UUID_LEN - 1;
}

bool random_uuid_string(char *out, size_t out_len) {
    unsigned char bytes[16];

    if (out == NULL || out_len < MEDIA_INSTANCE_UUID_LEN) {
        return false;
    }
    fill_random_bytes(bytes, sizeof(bytes));
    bytes[6] = (unsigned char)((bytes[6] & 0x0f) | 0x40);
    bytes[8] = (unsigned char)((bytes[8] & 0x3f) | 0x80);
    return format_uuid_bytes(bytes, out, out_len);
}

static const char *media_instance_seed(const struct c300x_config *config) {
    if (config == NULL) {
        return NULL;
    }
    if (config->api_token[0] != '\0') {
        return config->api_token;
    }
    if (config->api_file_token[0] != '\0') {
        return config->api_file_token;
    }
    if (config->maintenance_admin_token[0] != '\0') {
        return config->maintenance_admin_token;
    }
    return NULL;
}

bool derived_uuid_string(
    const struct c300x_config *config,
    const char *mode,
    char *out,
    size_t out_len
) {
    unsigned char digest[C300X_SHA256_DIGEST_LEN];
    const char *seed = media_instance_seed(config);
    bool ok;

    if (seed == NULL || mode == NULL || out == NULL || out_len < MEDIA_INSTANCE_UUID_LEN) {
        return false;
    }
    ok = c300x_sha256_strings3(MEDIA_INSTANCE_UUID_NAMESPACE, mode, seed, digest);
    if (!ok) {
        return false;
    }
    digest[6] = (unsigned char)((digest[6] & 0x0f) | 0x40);
    digest[8] = (unsigned char)((digest[8] & 0x3f) | 0x80);
    ok = format_uuid_bytes(digest, out, out_len);
    secure_zero(digest, sizeof(digest));
    return ok;
}

bool bridge_instance_uuid(
    media_bridge_t *bridge,
    char *stored,
    const char *mode,
    char *out,
    size_t out_len
) {
    bool ok = true;

    if (bridge == NULL || stored == NULL || out == NULL || out_len == 0) {
        return false;
    }
    pthread_mutex_lock(&bridge->mutex);
    if (stored[0] == '\0') {
        ok = derived_uuid_string(bridge->config, mode, stored, MEDIA_INSTANCE_UUID_LEN)
            || random_uuid_string(stored, MEDIA_INSTANCE_UUID_LEN);
    }
    if (ok) {
        snprintf(out, out_len, "%s", stored);
    }
    pthread_mutex_unlock(&bridge->mutex);
    return ok;
}

bool generate_sdes_key(unsigned char *key, size_t key_len, char *out, size_t out_len) {
    if (key == NULL || key_len != C300X_MEDIA_SRTP_MASTER_KEY_LEN) {
        return false;
    }
    fill_random_bytes(key, key_len);
    return c300x_media_base64_encode(key, key_len, out, out_len);
}

bool generate_random_sdes_key(size_t key_len, char *out, size_t out_len) {
    unsigned char key[64];
    bool ok;

    if (key_len > sizeof(key)) {
        return false;
    }
    fill_random_bytes(key, key_len);
    ok = c300x_media_base64_encode(key, key_len, out, out_len);
    secure_zero(key, sizeof(key));
    return ok;
}

void secure_zero(void *ptr, size_t len) {
    volatile unsigned char *p = ptr;

    while (len > 0) {
        *p++ = 0;
        len--;
    }
}
