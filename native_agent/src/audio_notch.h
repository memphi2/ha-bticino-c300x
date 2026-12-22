#ifndef C300X_AUDIO_NOTCH_H
#define C300X_AUDIO_NOTCH_H

#include <stddef.h>
#include <stdint.h>

/* The hum notch bank for the door station's sound at 8 kHz: a cut at every
 * multiple k * step of the hum's grid from 60 Hz up to top_hz, each a
 * peaking filter of -18 dB and 3 Hz bandwidth (RBJ), in float, transposed
 * direct form II. The ranges keep a bank at 62 notches or fewer. */
#define C300X_HUM_NOTCH_STEP_MIN_MHZ 12000
#define C300X_HUM_NOTCH_STEP_MAX_MHZ 26000
#define C300X_HUM_NOTCH_TOP_MIN_HZ 100
#define C300X_HUM_NOTCH_TOP_MAX_HZ 800
#define C300X_HUM_NOTCH_LOW_HZ 60
#define C300X_HUM_NOTCH_MAX 64
#define C300X_HUM_NOTCH_DEPTH_DB (-18.0)
#define C300X_HUM_NOTCH_WIDTH_HZ 3.0
#define C300X_HUM_NOTCH_RATE 8000

struct c300x_notch {
    float b0, b1, b2, a1, a2;
    float z1, z2;
};

struct c300x_notch_bank {
    int step_mhz; /* 0: no bank */
    int top_hz;
    int count;
    struct c300x_notch notch[C300X_HUM_NOTCH_MAX];
};

int c300x_notch_bank_valid(int step_mhz, int top_hz);
/* step_mhz 0 empties the bank; anything else must be valid. The state starts at rest. */
void c300x_notch_bank_init(struct c300x_notch_bank *bank, int step_mhz, int top_hz);
void c300x_notch_bank_reset(struct c300x_notch_bank *bank);
/* In place, rounded and held to the 16-bit range. */
void c300x_notch_bank_run(struct c300x_notch_bank *bank, int16_t *samples, size_t count);
/* |H(f)|^2 of the whole bank at hz. */
double c300x_notch_bank_power_gain(const struct c300x_notch_bank *bank, double hz);

#endif
