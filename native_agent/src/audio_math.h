#ifndef C300X_AUDIO_MATH_H
#define C300X_AUDIO_MATH_H

/* The few functions the notch filters and the hum analysis need, in double
 * precision. The agent links no math library: these are series with
 * argument reduction, accurate to about 1e-15 over the ranges used here
 * (angles of a few turns, logarithms of positive finite powers, exponents
 * of up to a few hundred). */
#define C300X_PI 3.14159265358979323846
#define C300X_LN2 0.69314718055994530942
#define C300X_LN10 2.30258509299404568402

void c300x_sincos(double x, double *sine, double *cosine);
/* Natural logarithm; x must be positive and finite. */
double c300x_ln(double x);
double c300x_exp(double x);
/* Nearest integer, halves away from zero. */
long c300x_round(double x);

#endif
