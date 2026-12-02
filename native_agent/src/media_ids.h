#ifndef C300X_MEDIA_IDS_H
#define C300X_MEDIA_IDS_H

/* Random SIP ids, instance UUIDs and SDES keys of the media bridge. */

#include "media_bridge_state.h"

#include <stdbool.h>
#include <stddef.h>

void fill_random_bytes(unsigned char *out, size_t len);
long random_sip_id(void);
bool random_uuid_string(char *out, size_t out_len);
bool derived_uuid_string(
    const struct c300x_config *config,
    const char *mode,
    char *out,
    size_t out_len
);
bool bridge_instance_uuid(
    media_bridge_t *bridge,
    char *stored,
    const char *mode,
    char *out,
    size_t out_len
);
bool generate_sdes_key(unsigned char *key, size_t key_len, char *out, size_t out_len);
bool generate_random_sdes_key(size_t key_len, char *out, size_t out_len);
void secure_zero(void *ptr, size_t len);

#endif
