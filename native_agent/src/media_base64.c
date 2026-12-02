#include "media_base64.h"

#include <ctype.h>

static int base64_value(char ch)
{
    if (ch >= 'A' && ch <= 'Z') {
        return ch - 'A';
    }
    if (ch >= 'a' && ch <= 'z') {
        return ch - 'a' + 26;
    }
    if (ch >= '0' && ch <= '9') {
        return ch - '0' + 52;
    }
    if (ch == '+') {
        return 62;
    }
    if (ch == '/') {
        return 63;
    }
    return -1;
}

bool c300x_media_base64_encode(const unsigned char *data, size_t len, char *out, size_t out_len)
{
    static const char alphabet[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    size_t needed = ((len + 2) / 3) * 4;
    size_t pos = 0;

    if (out_len <= needed) {
        return false;
    }
    for (size_t index = 0; index < len; index += 3) {
        unsigned int value = ((unsigned int)data[index]) << 16;
        int remaining = (int)(len - index);
        if (remaining > 1) {
            value |= ((unsigned int)data[index + 1]) << 8;
        }
        if (remaining > 2) {
            value |= (unsigned int)data[index + 2];
        }
        out[pos++] = alphabet[(value >> 18) & 0x3f];
        out[pos++] = alphabet[(value >> 12) & 0x3f];
        out[pos++] = remaining > 1 ? alphabet[(value >> 6) & 0x3f] : '=';
        out[pos++] = remaining > 2 ? alphabet[value & 0x3f] : '=';
    }
    out[pos] = '\0';
    return true;
}

bool c300x_media_base64_decode(
    enum c300x_base64_mode mode,
    const char *text,
    unsigned char *out,
    size_t out_len,
    size_t *decoded_len
) {
    unsigned int value = 0;
    int bits = -8;
    size_t pos = 0;
    int count = 0;
    int padding = 0;

    if (text == NULL || out == NULL || decoded_len == NULL) {
        return false;
    }
    *decoded_len = 0;
    if (mode == C300X_BASE64_WHOLE && *text == '\0') {
        return false;
    }
    for (; *text != '\0'; text++) {
        if (mode == C300X_BASE64_FIELD && (*text == '\r' || *text == '\n' || *text == ';' || *text == '|')) {
            break;
        }
        if (mode == C300X_BASE64_LENIENT && isspace((unsigned char)*text)) {
            continue;
        }
        if (*text == '=') {
            if (mode == C300X_BASE64_LENIENT) {
                break;
            }
            if (count < 2) {
                return false;
            }
            padding++;
        } else {
            int sextet = base64_value(*text);
            if (sextet < 0 || padding > 0) {
                return false;
            }
            value = ((value << 6) | (unsigned int)sextet) & 0x00ffffffU;
            bits += 6;
            if (bits >= 0) {
                if (pos >= out_len) {
                    return false;
                }
                out[pos++] = (unsigned char)((value >> bits) & 0xff);
                bits -= 8;
            }
        }
        if (++count < 4) {
            continue;
        }
        if (mode == C300X_BASE64_WHOLE && padding > 0 && text[1] != '\0') {
            return false;
        }
        value = 0;
        bits = -8;
        count = 0;
        padding = 0;
    }
    if (mode != C300X_BASE64_LENIENT && count != 0) {
        return false;
    }
    *decoded_len = pos;
    return true;
}
