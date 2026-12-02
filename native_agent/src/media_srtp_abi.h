#ifndef C300X_MEDIA_SRTP_ABI_H
#define C300X_MEDIA_SRTP_ABI_H

#include <stdint.h>

typedef void *c300x_srtp_t;

typedef struct {
    int cipher_type;
    int cipher_key_len;
    int auth_type;
    int auth_key_len;
    int auth_tag_len;
    int sec_serv;
} c300x_srtp_crypto_policy_t;

typedef struct {
    int type;
    uint32_t value;
} c300x_srtp_ssrc_t;

typedef struct c300x_srtp_policy {
    c300x_srtp_ssrc_t ssrc;
    c300x_srtp_crypto_policy_t rtp;
    c300x_srtp_crypto_policy_t rtcp;
    unsigned char *key;
    void *ekt;
    unsigned long window_size;
    int allow_repeat_tx;
    struct c300x_srtp_policy *next;
} c300x_srtp_policy_t;

#endif
