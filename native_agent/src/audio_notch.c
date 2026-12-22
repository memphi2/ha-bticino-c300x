#include "audio_notch.h"

#include "audio_math.h"

#include <string.h>

/* Below this a state is noise of the arithmetic: dropped, so a silent input
 * never leaves the filters in subnormal numbers. */
#define STATE_FLOOR 1e-20f

int c300x_notch_bank_valid(int step_mhz, int top_hz)
{
    return step_mhz >= C300X_HUM_NOTCH_STEP_MIN_MHZ && step_mhz <= C300X_HUM_NOTCH_STEP_MAX_MHZ
        && top_hz >= C300X_HUM_NOTCH_TOP_MIN_HZ && top_hz <= C300X_HUM_NOTCH_TOP_MAX_HZ;
}

/* RBJ peaking filter, the bandwidth given in Hz and taken in octaves. */
static void design(struct c300x_notch *notch, double hz)
{
    double w0 = 2.0 * C300X_PI * hz / C300X_HUM_NOTCH_RATE;
    double half = C300X_HUM_NOTCH_WIDTH_HZ / 2.0;
    double octaves = c300x_ln((hz + half) / (hz - half)) / C300X_LN2;
    double amplitude = c300x_exp(C300X_HUM_NOTCH_DEPTH_DB / 40.0 * C300X_LN10);
    double sine;
    double cosine;
    double x;
    double alpha;
    double a0;

    c300x_sincos(w0, &sine, &cosine);
    x = C300X_LN2 / 2.0 * octaves * w0 / sine;
    alpha = sine * (c300x_exp(x) - c300x_exp(-x)) / 2.0;
    a0 = 1.0 + alpha / amplitude;
    notch->b0 = (float)((1.0 + alpha * amplitude) / a0);
    notch->b1 = (float)(-2.0 * cosine / a0);
    notch->b2 = (float)((1.0 - alpha * amplitude) / a0);
    notch->a1 = notch->b1;
    notch->a2 = (float)((1.0 - alpha / amplitude) / a0);
    notch->z1 = 0.0f;
    notch->z2 = 0.0f;
}

void c300x_notch_bank_init(struct c300x_notch_bank *bank, int step_mhz, int top_hz)
{
    memset(bank, 0, sizeof(*bank));
    if (!c300x_notch_bank_valid(step_mhz, top_hz)) {
        return;
    }
    bank->step_mhz = step_mhz;
    bank->top_hz = top_hz;
    for (long mhz = step_mhz; mhz <= top_hz * 1000L && bank->count < C300X_HUM_NOTCH_MAX; mhz += step_mhz) {
        if (mhz >= C300X_HUM_NOTCH_LOW_HZ * 1000L) {
            design(&bank->notch[bank->count++], mhz / 1000.0);
        }
    }
}

void c300x_notch_bank_reset(struct c300x_notch_bank *bank)
{
    for (int index = 0; index < bank->count; index++) {
        bank->notch[index].z1 = 0.0f;
        bank->notch[index].z2 = 0.0f;
    }
}

void c300x_notch_bank_run(struct c300x_notch_bank *bank, int16_t *samples, size_t count)
{
    struct c300x_notch *notch;

    for (size_t at = 0; at < count; at++) {
        float value = samples[at];
        for (int index = 0; index < bank->count; index++) {
            float in = value;
            notch = &bank->notch[index];
            value = notch->b0 * in + notch->z1;
            notch->z1 = notch->b1 * in - notch->a1 * value + notch->z2;
            notch->z2 = notch->b2 * in - notch->a2 * value;
        }
        value += value >= 0.0f ? 0.5f : -0.5f;
        samples[at] = value >= 32767.0f ? INT16_MAX : value <= -32768.0f ? INT16_MIN : (int16_t)value;
    }
    for (int index = 0; index < bank->count; index++) {
        notch = &bank->notch[index];
        if (notch->z1 < STATE_FLOOR && notch->z1 > -STATE_FLOOR) {
            notch->z1 = 0.0f;
        }
        if (notch->z2 < STATE_FLOOR && notch->z2 > -STATE_FLOOR) {
            notch->z2 = 0.0f;
        }
    }
}

double c300x_notch_bank_power_gain(const struct c300x_notch_bank *bank, double hz)
{
    double w = 2.0 * C300X_PI * hz / C300X_HUM_NOTCH_RATE;
    double s1, c1, s2, c2;
    double gain = 1.0;

    c300x_sincos(w, &s1, &c1);
    c300x_sincos(2.0 * w, &s2, &c2);
    for (int index = 0; index < bank->count; index++) {
        const struct c300x_notch *notch = &bank->notch[index];
        double num_re = notch->b0 + notch->b1 * c1 + notch->b2 * c2;
        double num_im = -(notch->b1 * s1 + notch->b2 * s2);
        double den_re = 1.0 + notch->a1 * c1 + notch->a2 * c2;
        double den_im = -(notch->a1 * s1 + notch->a2 * s2);
        gain *= (num_re * num_re + num_im * num_im) / (den_re * den_re + den_im * den_im);
    }
    return gain;
}
