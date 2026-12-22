#ifndef C300X_HUM_ANALYSIS_H
#define C300X_HUM_ANALYSIS_H

#include <stddef.h>
#include <stdint.h>

/* Finds the hum comb in the door station's sound at 8 kHz: Welch spectrum
 * (8192-point FFT, Hann, 50 % overlap), streamed block by block, then the
 * lines of 40..1000 Hz, their grid near 25 Hz (or half of it) and the notch
 * bank that matches it. Buffers are allocated by open and freed by close:
 * about 100 KB, only while a learning runs. */
#define C300X_HUM_FFT_SIZE 8192
#define C300X_HUM_RATE 8000
/* The bins kept: 1000 Hz and the neighbours its lines are measured against. */
#define C300X_HUM_BINS 1040
#define C300X_HUM_LINES_MAX 160

struct c300x_hum_line {
    double hz;
    double prominence_db;
    double power;
};

struct c300x_hum_welch {
    int16_t *window; /* the last C300X_HUM_FFT_SIZE samples */
    float *fft;      /* re, im interleaved */
    double *power;   /* summed |X|^2 of the bins kept */
    size_t filled;
    unsigned blocks;
};

struct c300x_hum_result {
    int found;
    int step_mhz;
    int top_hz;
    int lines;
    double strongest_db;
    double reduction_db;
};

int c300x_hum_welch_open(struct c300x_hum_welch *welch);
void c300x_hum_welch_close(struct c300x_hum_welch *welch);
void c300x_hum_welch_add(struct c300x_hum_welch *welch, const int16_t *samples, size_t count);
/* The lines of the mean spectrum, by frequency; returns how many. */
size_t c300x_hum_lines(const struct c300x_hum_welch *welch, struct c300x_hum_line *lines, size_t max);
void c300x_hum_analyze(const struct c300x_hum_welch *welch, struct c300x_hum_result *result);

#endif
