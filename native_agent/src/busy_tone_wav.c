#include "busy_tone_wav.h"

#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define TWO_PI 6.283185307179586
#define LENGTH_S 1.1
#define ATTACK_S 0.008
#define FADE_S 0.08
#define PEAK 0.5

/* Two notes, the second lower and longer: start, pitch, decay in seconds, level. */
static const double NOTES[][4] = {{0.00, 330.0, 0.11, 0.80}, {0.24, 247.0, 0.30, 1.00}};
/* Overtones over each note's pitch, with their share. */
static const double PARTIALS[][2] = {{1, 1.00}, {2, 0.45}, {3, 0.22}, {4, 0.10}};

static unsigned le16(const unsigned char *at)
{
    return (unsigned)at[0] | (unsigned)at[1] << 8;
}

static uint32_t le32(const unsigned char *at)
{
    return (uint32_t)le16(at) | (uint32_t)le16(at + 2) << 16;
}

static void put16(unsigned char *at, unsigned value)
{
    at[0] = (unsigned char)(value & 0xff);
    at[1] = (unsigned char)(value >> 8 & 0xff);
}

static void put32(unsigned char *at, uint32_t value)
{
    put16(at, value & 0xffff);
    put16(at + 2, value >> 16);
}

int c300x_busy_tone_format(const unsigned char *data, size_t len, unsigned *rate, unsigned *channels)
{
    size_t at = 12;

    if (len < 12 || memcmp(data, "RIFF", 4) != 0 || memcmp(data + 8, "WAVE", 4) != 0) {
        return 0;
    }
    while (at + 8 <= len) {
        uint32_t size = le32(data + at + 4);
        if (memcmp(data + at, "fmt ", 4) == 0) {
            const unsigned char *fmt = data + at + 8;
            if (size < 16 || size > len - at - 8 || le16(fmt) != 1 || le16(fmt + 14) != 16) {
                return 0;
            }
            *channels = le16(fmt + 2);
            *rate = le32(fmt + 4);
            return *channels >= 1 && *channels <= 2 && *rate >= 8000 && *rate <= 48000;
        }
        if (size > len - at - 8) {
            return 0;
        }
        at += 8 + (size_t)size + (size & 1);
    }
    return 0;
}

static void cos_sin(double w, double *c, double *s)
{
    double term_c = 1.0, term_s = w;

    *c = 1.0;
    *s = w;
    for (int n = 1; n < 10; n++) {
        term_c *= -w * w / ((2.0 * n - 1.0) * (2.0 * n));
        term_s *= -w * w / ((2.0 * n) * (2.0 * n + 1.0));
        *c += term_c;
        *s += term_s;
    }
}

static double exp_neg(double x)
{
    double total = 1.0, term = 1.0;

    for (int n = 1; n < 12; n++) {
        term *= -x / n;
        total += term;
    }
    return total;
}

/* Each overtone turns as a rotating pair and fades with its own decay. */
static void add_note(double *out, size_t count, unsigned rate, const double *note)
{
    size_t first = (size_t)(note[0] * rate), attack = (size_t)(ATTACK_S * rate);

    if (attack == 0) {
        attack = 1;
    }
    for (size_t p = 0; p < sizeof(PARTIALS) / sizeof(PARTIALS[0]); p++) {
        double pitch = note[1] * PARTIALS[p][0], c, s, x = 1.0, y = 0.0, env = 1.0, fade;
        if (pitch >= rate / 2.5) {
            continue;
        }
        cos_sin(TWO_PI * pitch / rate, &c, &s);
        fade = exp_neg(1.0 / (note[2] / (1.0 + 0.3 * (PARTIALS[p][0] - 1.0)) * rate));
        for (size_t i = first; i < count; i++) {
            size_t j = i - first;
            double ramp = j < attack ? (double)j / (double)attack : 1.0, next;
            out[i] += note[3] * PARTIALS[p][1] * env * ramp * y;
            next = x * c - y * s;
            y = x * s + y * c;
            x = next;
            env *= fade;
        }
    }
}

unsigned char *c300x_busy_tone_wav(unsigned rate, unsigned channels, size_t *len)
{
    size_t count = (size_t)(LENGTH_S * rate), fade = (size_t)(FADE_S * rate), data_len;
    double *out, top = 0.0, scale;
    unsigned char *wav;

    if (channels < 1 || channels > 2 || rate < 8000 || rate > 48000) {
        return NULL;
    }
    if ((out = calloc(count, sizeof(*out))) == NULL) {
        return NULL;
    }
    for (size_t n = 0; n < sizeof(NOTES) / sizeof(NOTES[0]); n++) {
        add_note(out, count, rate, NOTES[n]);
    }
    for (size_t i = count - fade; i < count; i++) {
        out[i] *= (double)(count - 1 - i) / (double)fade;
    }
    for (size_t i = 0; i < count; i++) {
        double level = out[i] < 0 ? -out[i] : out[i];
        top = level > top ? level : top;
    }
    data_len = count * channels * 2;
    if (top <= 0.0 || (wav = malloc(44 + data_len)) == NULL) {
        free(out);
        return NULL;
    }
    scale = PEAK * 32767.0 / top;
    memcpy(wav, "RIFF", 4);
    put32(wav + 4, (uint32_t)(36 + data_len));
    memcpy(wav + 8, "WAVEfmt ", 8);
    put32(wav + 16, 16);
    put16(wav + 20, 1);
    put16(wav + 22, channels);
    put32(wav + 24, rate);
    put32(wav + 28, rate * channels * 2);
    put16(wav + 32, channels * 2);
    put16(wav + 34, 16);
    memcpy(wav + 36, "data", 4);
    put32(wav + 40, (uint32_t)data_len);
    for (size_t i = 0; i < count; i++) {
        double v = out[i] * scale;
        int sample = (int)(v < 0 ? v - 0.5 : v + 0.5);
        for (unsigned ch = 0; ch < channels; ch++) {
            put16(wav + 44 + (i * channels + ch) * 2, (unsigned)(sample & 0xffff));
        }
    }
    free(out);
    *len = 44 + data_len;
    return wav;
}

unsigned char *c300x_busy_tone_like(const unsigned char *original, size_t original_len, size_t *len)
{
    unsigned rate, channels;

    return c300x_busy_tone_format(original, original_len, &rate, &channels) ? c300x_busy_tone_wav(rate, channels, len) : NULL;
}
