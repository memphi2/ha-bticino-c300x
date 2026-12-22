#ifndef C300X_SHA256_H
#define C300X_SHA256_H

#include <stddef.h>
#include <stdint.h>

#define C300X_SHA256_DIGEST_LEN 32

/* A digest over data that comes in parts. */
struct c300x_sha256 {
    uint32_t state[8];
    uint64_t bit_count;
    unsigned char buffer[64];
};

void c300x_sha256_begin(struct c300x_sha256 *context);
void c300x_sha256_add(struct c300x_sha256 *context, const void *data, size_t len);
/* Lowercase hex into out (at least 65 bytes). */
int c300x_sha256_end_hex(struct c300x_sha256 *context, char *out, size_t out_len);

int c300x_sha256_file_hex(const char *path, char *out, size_t out_len);
int c300x_sha256_bytes_hex(
    const unsigned char *data,
    size_t len,
    char *out,
    size_t out_len
);
int c300x_hmac_sha256_hex(
    const unsigned char *key,
    size_t key_len,
    const unsigned char *data,
    size_t data_len,
    char *out,
    size_t out_len
);
int c300x_sha256_strings3(
    const char *part1,
    const char *part2,
    const char *part3,
    unsigned char digest[C300X_SHA256_DIGEST_LEN]
);

#endif
