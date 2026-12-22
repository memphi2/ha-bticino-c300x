#ifndef C300X_AUDIO_CODEC_H
#define C300X_AUDIO_CODEC_H

#include <stddef.h>

#include "c300x_agent.h"

/*
 * Native, in-binary switch of the on-demand/intercom audio codec between
 * speex and PCMU. It patches two device config files in lock-step —
 * stack_open.xml (<enable_speex>) and linphone.conf ([sound] rtp_map/rtp_ptnum
 * + [audio_codec_*] enabled) — because they must agree or the device emits
 * speex bytes labelled as PCMU. Both directions rewrite the same lines, laid
 * over the originals (overlay.h). A codec change only takes effect after the
 * device reboots.
 *
 * This lives in the agent binary (an already-deployed, allowlisted file) so it
 * needs no new bundle file — an older agent's auto-update allowlist rejects
 * unknown filenames, which would break the update.
 */

#define C300X_AUDIO_CODEC_STATE_LEN 16
#define C300X_AUDIO_CODEC_TEST_BUILD_BLOCKED "c100x_test_build_codec_apply_blocked"
#define C300X_AUDIO_CODEC_RECOVERY_BLOCKED "c100x_codec_recovery_requires_stock_speex_backup"

/* C100X test scope: status remains available, apply is blocked, and explicit
 * restore/removal may only recover Speex where the original is Speex. */

struct c300x_audio_codec_status {
    int supported;        /* both target files exist */
    int changed;          /* last apply/restore actually wrote device files */
    char state[C300X_AUDIO_CODEC_STATE_LEN]; /* "speex" | "pcmu" | "partial" */
    char error[C300X_MAX_ERROR_LEN];
};

/* Runtime codec mode, derived from the device itself (stack_open.xml
 * enable_speex) rather than agent config: 1 = the device emits PCMU, 0 = speex.
 * the media daemon reads the same flag at boot, so an agent that reads it at
 * startup always matches the device — no separate config value that could drift. */
int c300x_audio_codec_device_is_pcmu(void);

/* Overlay adoption: can the codec switch alone produce the current file?
 * Returns -1 if the comparison could not be made. */
int c300x_audio_codec_patch_matches(const char *original, const char *current, int linphone);

int c300x_audio_codec_read_status(struct c300x_audio_codec_status *status);
int c300x_audio_codec_reboot_required(
    const struct c300x_audio_codec_status *status,
    const char *running_state
);
void c300x_audio_codec_status_body(
    const struct c300x_audio_codec_status *status,
    const char *running_state,
    char *body,
    size_t body_len
);
void c300x_audio_codec_action_body(
    const struct c300x_audio_codec_status *status,
    const char *running_state,
    int rebooting,
    char *body,
    size_t body_len
);
int c300x_audio_codec_apply(
    struct c300x_audio_codec_status *status,
    char *error,
    size_t error_len
);
int c300x_audio_codec_restore(
    struct c300x_audio_codec_status *status,
    char *error,
    size_t error_len
);

#endif
