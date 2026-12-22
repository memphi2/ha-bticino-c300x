#ifndef C300X_AUDIO_CHIP_H
#define C300X_AUDIO_CHIP_H

#include <stddef.h>

/* The door level in the Classe 300X audio chip (ZL38005). The vendor HAL
 * loads IP_PE.cr for the audio toward the app or Home Assistant
 * (EN_AUDIO_IP_EU), sets 'ZL0 Sout Gain Volume' to 11 with it and then runs
 * /home/root/demo/Audio_State.sh, an empty stub on 1.7.19, 2.0.2 and 3.0.6.
 * Our version of that hook raises the gain by 3 dB a step in that state. The
 * other states the vendor stub lists load their own profile; any other state
 * (EN_AUDIO_OFF, EN_AUDIO_IP_IU, FAKE, an unknown one) gets the profile's 11
 * back. The hum filter is set in the same state and undone where no profile
 * is loaded:
 * mild is the high-pass on the door input, strong also turns the lowest
 * equalizer bands off. Level and filter live in the hook itself, so a change
 * rewrites that one file; stock level without the filter puts the vendor
 * stub back. */
#define C300X_AUDIO_CHIP_STOCK_SOUT 11
#define C300X_AUDIO_CHIP_MAX_SOUT 15
#define C300X_AUDIO_CHIP_DB_PER_STEP 3
#define C300X_AUDIO_CHIP_MAX_STEPS 4
#define C300X_HUM_FILTER_OFF 0
#define C300X_HUM_FILTER_MILD 1
#define C300X_HUM_FILTER_STRONG 2

enum c300x_audio_hook_state {
    C300X_AUDIO_HOOK_MISSING = 0,
    C300X_AUDIO_HOOK_STOCK,
    C300X_AUDIO_HOOK_OURS,
    C300X_AUDIO_HOOK_FOREIGN,
};

/* The hook as it is on the device; *steps and *hum are the level and the
 * filter of ours, else 0 (either may be NULL). Ours is any hook with our
 * marker line, also from another agent version. */
enum c300x_audio_hook_state c300x_audio_chip_hook_state(int *steps, int *hum);
/* The station can take the level in its chip: a C300X with the known
 * IP_PE.cr, amixer and a readable gain control. */
int c300x_audio_chip_supported(void);
/* steps 1..4 or a filter writes our hook (the stock stub backed up once);
 * 0 without one restores the stub and what a running call may have left. */
int c300x_audio_chip_apply(int steps, int hum, char *error, size_t error_len);
/* Our hook with another template than this agent's becomes this agent's at
 * its level and filter, with the write of a level change; nothing is written
 * for a current, stock, foreign or missing hook, a hook with neither, a
 * station without the lever, or while the raised or the filter mark is
 * there. */
int c300x_audio_chip_refresh(char *error, size_t error_len);
/* How many dB the chip adds right now: only while our hook has raised it in
 * the current audio state (its tmpfs mark), from the control's live value. */
int c300x_audio_chip_current_db(int *db);
size_t c300x_audio_chip_render_hook(int steps, int hum, char *out, size_t out_len);

#endif
