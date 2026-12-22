#ifndef C300X_DISPLAY_CHANNEL_H
#define C300X_DISPLAY_CHANNEL_H

#include <stddef.h>

enum {
    C300X_CHANNEL_MISMATCH = -2,
    C300X_CHANNEL_UNSUPPORTED = -1,
    C300X_CHANNEL_UNCHANGED = 0,
    C300X_CHANNEL_CHANGED = 1
};

int c300x_display_channel_prepare(unsigned char *data, size_t len, int enabled);
const char *c300x_display_channel_profile(const char *hash, int *enabled, int *routing);

#endif
