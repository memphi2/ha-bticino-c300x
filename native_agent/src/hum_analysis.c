#include "hum_analysis.h"

#include "audio_math.h"
#include "audio_notch.h"

#include <stdlib.h>
#include <string.h>

#define HOP (C300X_HUM_FFT_SIZE / 2)
#define LOW_HZ 40.0
#define HIGH_HZ 1000.0
#define MIN_PROMINENCE_DB 8.0
/* The neighbours a line is measured against: b-12..b-4 and b+4..b+12. */
#define NEAR 4
#define FAR 12
#define GRID_HZ 25.0
#define GRID_TOLERANCE_HZ 0.5
#define F0_MIN_HZ 24.5
#define F0_MAX_HZ 25.5

int c300x_hum_welch_open(struct c300x_hum_welch *welch)
{
    memset(welch, 0, sizeof(*welch));
    welch->window = malloc(C300X_HUM_FFT_SIZE * sizeof(*welch->window));
    welch->fft = malloc(2 * C300X_HUM_FFT_SIZE * sizeof(*welch->fft));
    welch->power = calloc(C300X_HUM_BINS, sizeof(*welch->power));
    if (welch->window == NULL || welch->fft == NULL || welch->power == NULL) {
        c300x_hum_welch_close(welch);
        return 0;
    }
    return 1;
}

void c300x_hum_welch_close(struct c300x_hum_welch *welch)
{
    free(welch->window);
    free(welch->fft);
    free(welch->power);
    memset(welch, 0, sizeof(*welch));
}

/* Iterative radix-2, decimation in time, in place. */
static void fft(float *data, size_t size)
{
    for (size_t i = 1, j = 0; i < size; i++) {
        size_t bit = size >> 1;
        for (; j & bit; bit >>= 1) {
            j ^= bit;
        }
        j |= bit;
        if (i < j) {
            float re = data[2 * i];
            float im = data[2 * i + 1];
            data[2 * i] = data[2 * j];
            data[2 * i + 1] = data[2 * j + 1];
            data[2 * j] = re;
            data[2 * j + 1] = im;
        }
    }
    for (size_t length = 2; length <= size; length <<= 1) {
        size_t half = length / 2;
        for (size_t k = 0; k < half; k++) {
            double sine;
            double cosine;
            float w_re;
            float w_im;

            c300x_sincos(-2.0 * C300X_PI * (double)k / (double)length, &sine, &cosine);
            w_re = (float)cosine;
            w_im = (float)sine;
            for (size_t start = 0; start < size; start += length) {
                float *a = &data[2 * (start + k)];
                float *b = &data[2 * (start + k + half)];
                float t_re = b[0] * w_re - b[1] * w_im;
                float t_im = b[0] * w_im + b[1] * w_re;
                b[0] = a[0] - t_re;
                b[1] = a[1] - t_im;
                a[0] += t_re;
                a[1] += t_im;
            }
        }
    }
}

static void add_block(struct c300x_hum_welch *welch)
{
    for (size_t i = 0; i < C300X_HUM_FFT_SIZE; i++) {
        double sine;
        double cosine;

        c300x_sincos(2.0 * C300X_PI * (double)i / (C300X_HUM_FFT_SIZE - 1), &sine, &cosine);
        welch->fft[2 * i] = (float)((0.5 - 0.5 * cosine) * welch->window[i]);
        welch->fft[2 * i + 1] = 0.0f;
    }
    fft(welch->fft, C300X_HUM_FFT_SIZE);
    for (size_t bin = 0; bin < C300X_HUM_BINS; bin++) {
        double re = welch->fft[2 * bin];
        double im = welch->fft[2 * bin + 1];
        welch->power[bin] += re * re + im * im;
    }
    welch->blocks++;
}

void c300x_hum_welch_add(struct c300x_hum_welch *welch, const int16_t *samples, size_t count)
{
    while (count > 0) {
        size_t take = C300X_HUM_FFT_SIZE - welch->filled;
        if (take > count) {
            take = count;
        }
        memcpy(welch->window + welch->filled, samples, take * sizeof(*samples));
        welch->filled += take;
        samples += take;
        count -= take;
        if (welch->filled == C300X_HUM_FFT_SIZE) {
            add_block(welch);
            memmove(welch->window, welch->window + HOP, HOP * sizeof(*welch->window));
            welch->filled = HOP;
        }
    }
}

static double median(double *values, size_t count)
{
    for (size_t i = 1; i < count; i++) {
        double value = values[i];
        size_t j = i;
        for (; j > 0 && values[j - 1] > value; j--) {
            values[j] = values[j - 1];
        }
        values[j] = value;
    }
    return count % 2 ? values[count / 2] : (values[count / 2 - 1] + values[count / 2]) / 2.0;
}

size_t c300x_hum_lines(const struct c300x_hum_welch *welch, struct c300x_hum_line *lines, size_t max)
{
    const double resolution = (double)C300X_HUM_RATE / C300X_HUM_FFT_SIZE;
    const double *p = welch->power;
    size_t first = (size_t)(LOW_HZ / resolution);
    size_t last = (size_t)(HIGH_HZ / resolution);
    size_t found = 0;

    if (welch->blocks == 0) {
        return 0;
    }
    /* The sum of the blocks stands for their mean: only ratios are read. */
    for (size_t b = first; b < last && found < max; b++) {
        double around[2 * (FAR - NEAR + 1)];
        size_t count = 0;
        double floor;
        double a;
        double c;
        double d;
        double curve;

        if (!(p[b] > p[b - 1] && p[b] >= p[b + 1]) || p[b - 1] <= 0.0 || p[b + 1] <= 0.0) {
            continue;
        }
        for (size_t offset = NEAR; offset <= FAR; offset++) {
            around[count++] = p[b - offset];
            around[count++] = p[b + offset];
        }
        floor = median(around, count);
        if (floor <= 0.0) {
            continue;
        }
        lines[found].prominence_db = 10.0 * c300x_ln(p[b] / floor) / C300X_LN10;
        if (lines[found].prominence_db < MIN_PROMINENCE_DB) {
            continue;
        }
        a = c300x_ln(p[b - 1]);
        c = c300x_ln(p[b]);
        d = c300x_ln(p[b + 1]);
        curve = a - 2.0 * c + d;
        lines[found].hz = ((double)b + (curve != 0.0 ? 0.5 * (a - d) / curve : 0.0)) * resolution;
        lines[found].power = p[b];
        found++;
    }
    return found;
}

/* Within the tolerance of a multiple of grid; *multiple gets which. */
static int on_grid(double hz, double grid, long *multiple)
{
    long n = c300x_round(hz / grid);
    double off = hz - (double)n * grid;

    *multiple = n;
    return n >= 1 && off <= GRID_TOLERANCE_HZ && off >= -GRID_TOLERANCE_HZ;
}

static double tenths(double value)
{
    return (double)c300x_round(value * 10.0) / 10.0;
}

void c300x_hum_analyze(const struct c300x_hum_welch *welch, struct c300x_hum_result *result)
{
    struct c300x_hum_line lines[C300X_HUM_LINES_MAX];
    struct c300x_notch_bank bank;
    size_t count = c300x_hum_lines(welch, lines, C300X_HUM_LINES_MAX);
    double num = 0.0;
    double den = 0.0;
    double f0;
    double step;
    double before = 0.0;
    double after = 0.0;
    int fitted = 0;
    int halves = 0;
    long n;

    memset(result, 0, sizeof(*result));
    for (size_t i = 0; i < count; i++) {
        if (on_grid(lines[i].hz, GRID_HZ, &n)) {
            num += lines[i].prominence_db * lines[i].hz * (double)n;
            den += lines[i].prominence_db * (double)n * (double)n;
            fitted++;
        }
    }
    if (fitted < 2) {
        return;
    }
    f0 = num / den;
    if (f0 < F0_MIN_HZ || f0 > F0_MAX_HZ) {
        return;
    }
    for (size_t i = 0; i < count; i++) {
        if (on_grid(lines[i].hz, f0 / 2.0, &n) && n % 2 == 1) {
            halves++;
        }
    }
    step = halves >= 2 ? f0 / 2.0 : f0;
    /* The hum's lines: those on the grid the bank cuts. */
    for (size_t i = 0; i < count; i++) {
        if (on_grid(lines[i].hz, step, &n)) {
            result->lines++;
            if (lines[i].prominence_db > result->strongest_db) {
                result->strongest_db = lines[i].prominence_db;
            }
        }
    }
    result->found = 1;
    result->step_mhz = (int)c300x_round(step * 1000.0);
    /* The comb runs on above the lines a learning sees: weaker ones show only
     * at times, so the bank always reaches the top. */
    result->top_hz = C300X_HUM_NOTCH_TOP_MAX_HZ;
    result->strongest_db = tenths(result->strongest_db);
    c300x_notch_bank_init(&bank, result->step_mhz, result->top_hz);
    for (size_t i = 0; i < count; i++) {
        if (on_grid(lines[i].hz, step, &n)) {
            before += lines[i].power;
            after += lines[i].power * c300x_notch_bank_power_gain(&bank, lines[i].hz);
        }
    }
    result->reduction_db = after > 0.0 ? tenths(10.0 * c300x_ln(before / after) / C300X_LN10) : 0.0;
}
