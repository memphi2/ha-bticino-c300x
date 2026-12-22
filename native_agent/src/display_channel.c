#include "display_channel.h"
#include "sha256.h"

#include <string.h>

static const struct {
    size_t offset;
    unsigned char original_first;
    const char *hash[2];
} profiles[] = {
#ifdef C300X_DISPLAY_CHANNEL_TEST_PROFILES
    C300X_DISPLAY_CHANNEL_TEST_PROFILES
#else
    {0x1501c, 0x3a, {"605a808f1ed0c826c06bbf1eb4131b9198007a7ab822e7541a6666e79816c810",
                     "28a1792882be01581dc9eeec667a32d5ecc289f8318a29e6ca3d094b5c4b87a4" }},
    {0x1501c, 0x3a, {"8f6e45d4c5f94bab74fa1dc8bd9ce06ca76a3a499dc664a9c6dbd934943e1c13",
                     "57835199d14fd6657e1aa2b1201f2f02c635363f50b79347e0855932625b79e2" }},
    {0x15024, 0x3a, {"18a555afcfb3c1d163cdb649cdd7a61e9526e08aec8275f88dd78df4bc5f2ec7",
                     "6a9faf31c2750e141cf223fc913a785101089e6829b091c33d7674c4d31d0582" }},
    {0x15024, 0x3a, {"93d7071fe2e4759bd03039ce282a918cc20be0f0ea33f88dc9e0a8d6a71eec0a",
                     "d6063a7f9b4ab3d3d48bc7383c42c1aee4961e4cd9842be5471b8b9d9cbdc497" }},
    {0x136fc, 0x8e, {"7f7b28e1579c93d1c752ecab220801f639a4c5fc7eb845d79fe76563e7c9f1cb",
                     "85bb88fa4dc82870b6c8c20548d13960efaad6aa8a1c7e0f20e7ec35843ccc72" }},
    {0x136fc, 0x8e, {"c3344938b733ad82fe361430f9e2d652b215eec3db80ba78c1a554f6b193dceb",
                     "9ea20d4918b66f455001e6feddbbaf1f5929616e2518fb38f4f328010228a309" }},
    {0x141dc, 0x3a, {"cc53dd834361e8a76268b108ce2562b8447d597798dd2f136ce4707142485e12",
                     "77ebeeb4f5f842d061169b99ed3cee78aa3548565a4e5968a7b9b45d502128a4" }},
    {0x141dc, 0x3a, {"86caa9773895063b44e680e2508c7a9fb5579b89e2a484180d4c6a3536afa6b3",
                     "b487fda6b88942fcfac2e126fa9377493496614ae1950c406012ba01709a7edc" }},
#endif
};

/* Each factory profile is followed by the same version with routing enabled. */
const char *c300x_display_channel_profile(const char *hash, int *enabled, int *routing)
{
    for (size_t i = 0; i < sizeof(profiles) / sizeof(profiles[0]); ++i) {
        for (int state = 0; state < 2; ++state) {
            if (!strcmp(hash, profiles[i].hash[state])) {
                *enabled = state;
                *routing = (int)(i % 2);
                return profiles[i - i % 2].hash[0];
            }
        }
    }
    return NULL;
}

int c300x_display_channel_prepare(unsigned char *data, size_t len, int enabled)
{
    static const unsigned char active[] = {0, 0xf0, 0x20, 0xe3};
    char hash[65];

    if (!data || (enabled != 0 && enabled != 1)
        || !c300x_sha256_bytes_hex(data, len, hash, sizeof(hash))) {
        return C300X_CHANNEL_UNSUPPORTED;
    }
    for (size_t i = 0; i < sizeof(profiles) / sizeof(profiles[0]); ++i) {
        const unsigned char original[] = {profiles[i].original_first, 0, 0, 0x0a};
        const size_t offset = profiles[i].offset;
        int was_active = !strcmp(profiles[i].hash[1], hash);
        if (!was_active && strcmp(profiles[i].hash[0], hash)) {
            continue;
        }
        const unsigned char *before = was_active ? active : original;
        if (offset > len || len - offset < sizeof(active)
            || memcmp(data + offset, before, sizeof(active))) {
            return C300X_CHANNEL_MISMATCH;
        }
        if (was_active == enabled) {
            return C300X_CHANNEL_UNCHANGED;
        }
        memcpy(data + offset, enabled ? active : original, sizeof(active));
        if (!c300x_sha256_bytes_hex(data, len, hash, sizeof(hash))
            || strcmp(hash, profiles[i].hash[enabled])) {
            memcpy(data + offset, before, sizeof(active));
            return C300X_CHANNEL_MISMATCH;
        }
        return C300X_CHANNEL_CHANGED;
    }
    return C300X_CHANNEL_UNSUPPORTED;
}
