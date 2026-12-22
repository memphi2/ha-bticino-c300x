/* Bilinear down-scaling from the layout size to the station screen. */
#include "scale.h"

struct tap {
    uint16_t index; /* first source pixel */
    uint16_t weight; /* weight of the second pixel, 0..256 */
};
static struct tap columns[SCREEN_WIDTH], rows[SCREEN_HEIGHT];

/* The source position of each screen pixel center, in 1/256 pixels. */
static void prepare(struct tap *taps, int screen, int source)
{
    for (int i = 0; i < screen; i++) {
        int position = ((2 * i + 1) * source * 128) / screen - 128;
        if (position < 0)
            position = 0;
        int index = position >> 8;
        int weight = position & 255;
        if (index >= source - 1) {
            index = source - 2;
            weight = 256;
        }
        taps[i] = (struct tap){(uint16_t)index, (uint16_t)weight};
    }
}

static inline uint32_t mix(uint32_t a, uint32_t b, uint32_t weight)
{
    uint32_t keep = 256 - weight;
    uint32_t rb = ((a & 0xff00ff) * keep + (b & 0xff00ff) * weight) >> 8;
    uint32_t g = (((a >> 8) & 0xff) * keep + ((b >> 8) & 0xff) * weight) >> 8;
    return (rb & 0xff00ff) | (g & 0xff) << 8;
}

/* The first and last screen pixel whose two taps reach the source range. */
static void span(const struct tap *taps, int count, int first, int last, int *from, int *to)
{
    int lo = 0, hi = count - 1;
    while (lo < count && taps[lo].index + 1 < first)
        lo++;
    while (hi >= 0 && taps[hi].index > last)
        hi--;
    *from = lo;
    *to = hi;
}

void scale_area(const uint32_t *source, uint32_t *screen, int screen_stride, int x1, int y1,
                int x2, int y2)
{
    if (!rows[SCREEN_HEIGHT - 1].index) {
        prepare(columns, SCREEN_WIDTH, SOURCE_WIDTH);
        prepare(rows, SCREEN_HEIGHT, SOURCE_HEIGHT);
    }
    int left, right, top, bottom;
    span(columns, SCREEN_WIDTH, x1, x2, &left, &right);
    span(rows, SCREEN_HEIGHT, y1, y2, &top, &bottom);
    for (int y = top; y <= bottom; y++) {
        const uint32_t *upper = source + rows[y].index * SOURCE_WIDTH;
        const uint32_t *lower = upper + SOURCE_WIDTH;
        uint32_t fy = rows[y].weight;
        uint32_t *out = screen + y * screen_stride;
        for (int x = left; x <= right; x++) {
            int i = columns[x].index;
            uint32_t fx = columns[x].weight;
            uint32_t a = mix(upper[i], upper[i + 1], fx);
            uint32_t b = mix(lower[i], lower[i + 1], fx);
            out[x] = mix(a, b, fy) | 0xff000000u;
        }
    }
}
