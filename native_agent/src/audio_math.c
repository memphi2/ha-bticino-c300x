#include "audio_math.h"

#include <stdint.h>
#include <string.h>

/* pi/2 in two parts: the reduction keeps its precision for a few turns. */
#define PIO2_HI 1.5707963267948965580
#define PIO2_LO 6.1232339957367658e-17

long c300x_round(double x)
{
    return x >= 0.0 ? (long)(x + 0.5) : -(long)(-x + 0.5);
}

/* Taylor series on [-pi/4, pi/4], then the quadrant. */
void c300x_sincos(double x, double *sine, double *cosine)
{
    long quadrant = c300x_round(x / PIO2_HI);
    double r = (x - (double)quadrant * PIO2_HI) - (double)quadrant * PIO2_LO;
    double r2 = r * r;
    double s = r;
    double c = 1.0;
    double term_s = r;
    double term_c = 1.0;

    for (int n = 1; n <= 8; n++) {
        term_s *= -r2 / ((2.0 * n) * (2.0 * n + 1.0));
        term_c *= -r2 / ((2.0 * n - 1.0) * (2.0 * n));
        s += term_s;
        c += term_c;
    }
    switch (quadrant & 3) {
    case 0:
        *sine = s;
        *cosine = c;
        break;
    case 1:
        *sine = c;
        *cosine = -s;
        break;
    case 2:
        *sine = -s;
        *cosine = -c;
        break;
    default:
        *sine = -c;
        *cosine = s;
        break;
    }
}

/* x = m * 2^e with m in [sqrt(1/2), sqrt(2)); ln m = 2 atanh((m-1)/(m+1)). */
double c300x_ln(double x)
{
    uint64_t bits;
    double m;
    double z;
    double z2;
    double sum = 0.0;
    double power;
    int exponent;

    memcpy(&bits, &x, sizeof(bits));
    exponent = (int)((bits >> 52) & 0x7ff) - 1023;
    bits = (bits & 0x000fffffffffffffULL) | 0x3ff0000000000000ULL;
    memcpy(&m, &bits, sizeof(m));
    if (m > 1.4142135623730951) {
        m *= 0.5;
        exponent++;
    }
    z = (m - 1.0) / (m + 1.0);
    z2 = z * z;
    power = z;
    for (int n = 1; n <= 25; n += 2) {
        sum += power / n;
        power *= z2;
    }
    return exponent * C300X_LN2 + 2.0 * sum;
}

/* e^x = 2^k e^r with |r| <= ln2/2. */
double c300x_exp(double x)
{
    long k = c300x_round(x / C300X_LN2);
    double r = x - (double)k * C300X_LN2;
    double sum = 1.0;
    double term = 1.0;
    uint64_t bits;
    double scale;

    for (int n = 1; n <= 16; n++) {
        term *= r / n;
        sum += term;
    }
    if (k < -1022) {
        return 0.0;
    }
    if (k > 1023) {
        k = 1023;
    }
    bits = (uint64_t)(k + 1023) << 52;
    memcpy(&scale, &bits, sizeof(scale));
    return sum * scale;
}
