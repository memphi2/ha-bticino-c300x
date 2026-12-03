#ifndef C300X_MEDIA_BASE64_H
#define C300X_MEDIA_BASE64_H

#include <stdbool.h>
#include <stddef.h>

/* What the decoder takes besides the alphabet A-Z a-z 0-9 + /. */
enum c300x_base64_mode {
    /* The whole text: groups of four, '=' only as the padding of the last
     * group; an empty text is refused. For data a client uploads. */
    C300X_BASE64_WHOLE,
    /* Up to the end or the first CR, LF, ';' or '|': the key of an SDP
     * crypto attribute. Groups of four, each may be padded. */
    C300X_BASE64_FIELD,
    /* White space is skipped, the text ends at the first '=', and a last
     * group may lack its padding: text and file pieces as clients of the
     * memo and update routes have always sent them. */
    C300X_BASE64_LENIENT,
};

bool c300x_media_base64_encode(const unsigned char *data, size_t len, char *out, size_t out_len);
bool c300x_media_base64_decode(enum c300x_base64_mode mode, const char *text, unsigned char *out, size_t out_len,
    size_t *decoded_len);

#endif
