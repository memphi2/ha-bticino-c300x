/* The hum notch bank: the math the agent brings itself and the bank's
 * response through its float filters. Built with -lm: libm is the reference
 * here, never in the agent. argv[1] names the case. */
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

#include "../src/audio_math.c"
#include "../src/audio_notch.c"

#define RATE 8000.0

static void test_math(void)
{
    for (double x = -20.0; x <= 20.0; x += 0.001) {
        double s;
        double c;
        c300x_sincos(x, &s, &c);
        assert(fabs(s - sin(x)) < 1e-14 && fabs(c - cos(x)) < 1e-14);
        assert(fabs(c300x_exp(x) - exp(x)) <= 1e-14 * exp(x));
    }
    for (double x = 1e-12; x < 1e15; x *= 1.37) {
        assert(fabs(c300x_ln(x) - log(x)) < 1e-13);
    }
    assert(c300x_round(2.5) == 3 && c300x_round(-2.5) == -3 && c300x_round(2.49) == 2 && c300x_round(0.0) == 0);
}

/* The gain of the float filter for a sine at hz, measured after it settled. */
static double sine_gain_db(struct c300x_notch_bank *bank, double hz)
{
    static int16_t block[16000];
    double in = 0.0;
    double out = 0.0;

    c300x_notch_bank_reset(bank);
    for (size_t at = 0; at < 16000; at++) {
        block[at] = (int16_t)lrint(10000.0 * sin(2.0 * M_PI * hz * (double)at / RATE));
    }
    for (size_t at = 8000; at < 16000; at++) {
        in += (double)block[at] * block[at];
    }
    for (size_t at = 0; at < 16000; at += 160) {
        c300x_notch_bank_run(bank, block + at, 160);
    }
    for (size_t at = 8000; at < 16000; at++) {
        out += (double)block[at] * block[at];
    }
    return 10.0 * log10(out / in);
}

static void test_bank(void)
{
    struct c300x_notch_bank bank;
    static int16_t silence[1600];

    assert(c300x_notch_bank_valid(12000, 100) && c300x_notch_bank_valid(26000, 800));
    assert(!c300x_notch_bank_valid(11999, 400) && !c300x_notch_bank_valid(26001, 400));
    assert(!c300x_notch_bank_valid(25000, 99) && !c300x_notch_bank_valid(25000, 801));
    c300x_notch_bank_init(&bank, 0, 0);
    assert(bank.count == 0 && bank.step_mhz == 0);
    /* Every multiple from 60 Hz to the top, both ends included. */
    c300x_notch_bank_init(&bank, 25036, 651);
    assert(bank.count == 26 - 3 + 1 && bank.step_mhz == 25036 && bank.top_hz == 651);
    c300x_notch_bank_init(&bank, 12000, 800);
    assert(bank.count == 62);
    c300x_notch_bank_init(&bank, 20000, 100);
    assert(bank.count == 3);
    c300x_notch_bank_init(&bank, 26000, 100);
    assert(bank.count == 1);
    c300x_notch_bank_init(&bank, 25000, 800);
    assert(bank.count == 30);
    c300x_notch_bank_init(&bank, 12518, 626);
    assert(bank.count == 50 - 5 + 1);

    c300x_notch_bank_init(&bank, 25036, 651);
    for (int k = 3; k <= 24; k++) {
        double hz = 25.036 * k;
        double designed = 10.0 * log10(c300x_notch_bank_power_gain(&bank, hz));
        assert(designed < -17.5 && designed > -18.5);
        assert(sine_gain_db(&bank, hz) <= -15.0);
    }
    /* Speech above 1 kHz passes, in the design and through the float filter. */
    for (double hz = 1000.0; hz <= 3400.0; hz += 5.0) {
        assert(fabs(10.0 * log10(c300x_notch_bank_power_gain(&bank, hz))) <= 0.3);
    }
    for (double hz = 1000.0; hz <= 3400.0; hz += 100.0) {
        assert(fabs(sine_gain_db(&bank, hz)) <= 0.3);
    }
    /* Half-way between two lines little is left of the cut. */
    assert(10.0 * log10(c300x_notch_bank_power_gain(&bank, 25.036 * 10.5)) > -1.5);

    /* Silence after sound leaves no subnormal state behind, and reset rests. */
    sine_gain_db(&bank, 300.0);
    for (int round = 0; round < 200; round++) {
        memset(silence, 0, sizeof(silence));
        c300x_notch_bank_run(&bank, silence, sizeof(silence) / sizeof(silence[0]));
    }
    for (size_t at = 0; at < sizeof(silence) / sizeof(silence[0]); at++) {
        assert(silence[at] == 0);
    }
    for (int index = 0; index < bank.count; index++) {
        assert(bank.notch[index].z1 == 0.0f && bank.notch[index].z2 == 0.0f);
    }
    sine_gain_db(&bank, 300.0);
    c300x_notch_bank_reset(&bank);
    for (int index = 0; index < bank.count; index++) {
        assert(bank.notch[index].z1 == 0.0f && bank.notch[index].z2 == 0.0f);
    }
    /* Full scale stays in range. */
    for (size_t at = 0; at < 1600; at++) {
        silence[at] = at % 2 ? INT16_MAX : INT16_MIN;
    }
    c300x_notch_bank_run(&bank, silence, 1600);
    memset(silence, 0, sizeof(silence));
}

int main(int argc, char **argv)
{
    assert(argc == 2);
    if (strcmp(argv[1], "math") == 0) {
        test_math();
    } else if (strcmp(argv[1], "bank") == 0) {
        test_bank();
    } else {
        return 2;
    }
    puts("ok");
    return 0;
}
