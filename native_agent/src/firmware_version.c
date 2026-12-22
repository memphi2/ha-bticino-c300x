#include "firmware_version.h"
#include "device_detect.h"

#include <string.h>

static int firmware_version_is_safe(const char *value, size_t len)
{
    if (len == 0 || len >= C300X_MAX_VERSION_LEN) {
        return 0;
    }
    for (size_t index = 0; index < len; index++) {
        unsigned char ch = (unsigned char)value[index];
        if (
            (ch >= '0' && ch <= '9')
            || (ch >= 'A' && ch <= 'Z')
            || (ch >= 'a' && ch <= 'z')
            || ch == '.'
            || ch == '-'
            || ch == '_'
        ) {
            continue;
        }
        return 0;
    }
    return 1;
}

void resolve_device_firmware(char *out, size_t out_len)
{
    if (out_len == 0) {
        return;
    }
    c300x_device_declared_firmware(out, out_len);
    if (!firmware_version_is_safe(out, strlen(out))) {
        out[0] = '\0';
    }
}
