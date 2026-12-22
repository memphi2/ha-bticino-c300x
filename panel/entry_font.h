/* Montserrat as built into LVGL has no umlauts. Each panel font size adds
 * ÄÖÜäöü, made from the size's own A O U a o u with two round dots in the
 * proportions of Montserrat's diaeresis, and ß, drawn in strokes of the
 * same weight. German labels, names from Home Assistant, messages and the
 * keyboard keep their letters at the width and height of the text. */
/* Montserrat's units: cap height 0.7 em, diaeresis dots 0.1025 em wide,
 * 0.085 em apart, 0.0975 em above a small and 0.0775 em above a capital
 * letter, centred over it. */
static float umlaut_em(const lv_font_t *base)
{
    return (float)base->cap_height / 0.7f;
}

static uint32_t umlaut_base(uint32_t letter)
{
    switch (letter) {
    case 0xc4: return 'A';
    case 0xd6: return 'O';
    case 0xdc: return 'U';
    case 0xe4: return 'a';
    case 0xf6: return 'o';
    case 0xfc: return 'u';
    default: return 0;
    }
}

/* The sharp s in em from the baseline: a stem, an upper bowl that leaves
 * it at the top and a larger lower bowl that ends near the baseline. */
enum { SHARP_MIN_X, SHARP_MAX_X, SHARP_TOP, SHARP_ADVANCE };
static const float sharp_box[] = {0.0875f, 0.6675f, 0.755f, 0.676f};
static const float sharp_stroke = 0.095f;

static float arc_distance(float x, float y, float cx, float cy, float r, float from, float to)
{
    float a = atan2f(y - cy, x - cx);
    if (a < from) a += 6.2831853f;
    if (a >= from && a <= to) return fabsf(hypotf(x - cx, y - cy) - r);
    float ax = cx + r * cosf(from), ay = cy + r * sinf(from);
    float bx = cx + r * cosf(to), by = cy + r * sinf(to);
    return fminf(hypotf(x - ax, y - ay), hypotf(x - bx, y - by));
}

static bool sharp_ink(float x, float y)
{
    float half = sharp_stroke / 2;
    float stem = x >= 0.135f - half && x <= 0.135f + half && y >= 0 && y <= 0.53f;
    return stem || arc_distance(x, y, 0.31f, 0.53f, 0.175f, -1.309f, 3.1416f) <= half ||
           arc_distance(x, y, 0.43f, 0.235f, 0.185f, -2.0944f, 1.9199f) <= half;
}

static bool umlaut_dsc(const lv_font_t *font, lv_font_glyph_dsc_t *dsc, uint32_t letter, uint32_t next)
{
    (void)next;
    const lv_font_t *base = font->user_data;
    float em = umlaut_em(base);
    uint32_t plain = umlaut_base(letter);
    if (letter == 0xdf) {
        int left = (int)floorf(sharp_box[SHARP_MIN_X] * em);
        *dsc = (lv_font_glyph_dsc_t){
            .adv_w = (uint16_t)lroundf(sharp_box[SHARP_ADVANCE] * em),
            .box_w = (uint16_t)(ceilf(sharp_box[SHARP_MAX_X] * em) - left),
            .box_h = (uint16_t)ceilf(sharp_box[SHARP_TOP] * em),
            .ofs_x = (int16_t)left, .format = LV_FONT_GLYPH_FORMAT_A8,
        };
    } else if (!plain || !lv_font_get_glyph_dsc(base, dsc, plain, 0)) {
        return false;
    } else {
        float gap = (plain < 'a' ? 0.0775f : 0.0975f) * em, size = 0.1025f * em;
        dsc->box_h += (uint16_t)ceilf(gap + size);
        dsc->format = LV_FONT_GLYPH_FORMAT_A8;
    }
    dsc->gid.index = letter;
    dsc->stride = 0;
    dsc->is_placeholder = 0;
    return true;
}

/* Fraction of a pixel inside a round dot, from 4 x 4 samples. */
static int dot_cover(float px, float py, float cx, float cy, float r)
{
    int inside = 0;
    for (int j = 0; j < 16; j++) {
        float x = px + (j % 4 + 0.5f) / 4 - cx, y = py + (j / 4 + 0.5f) / 4 - cy;
        inside += x * x + y * y <= r * r;
    }
    return inside * 255 / 16;
}

static const void *umlaut_bitmap(lv_font_glyph_dsc_t *g, lv_draw_buf_t *draw_buf)
{
    const lv_font_t *base = g->resolved_font->user_data;
    float em = umlaut_em(base);
    uint32_t letter = g->gid.index, plain = umlaut_base(letter);
    uint32_t stride = draw_buf->header.stride;
    uint8_t *out = draw_buf->data;
    memset(out, 0, (size_t)stride * g->box_h);
    if (letter == 0xdf) {
        for (int row = 0; row < g->box_h; row++)
            for (int col = 0; col < g->box_w; col++) {
                int inside = 0;
                for (int j = 0; j < 16; j++) {
                    float x = (g->ofs_x + col + (j % 4 + 0.5f) / 4) / em;
                    float y = (g->box_h - row - (j / 4 + 0.5f) / 4) / em;
                    inside += sharp_ink(x, y);
                }
                out[row * stride + col] = (uint8_t)(inside * 255 / 16);
            }
        return draw_buf;
    }
    lv_font_glyph_dsc_t letter_dsc;
    if (!plain || !lv_font_get_glyph_dsc(base, &letter_dsc, plain, 0)) return NULL;
    int extra = g->box_h - letter_dsc.box_h;
    lv_draw_buf_t below = *draw_buf;
    below.data = out + (size_t)extra * stride;
    below.header.h = letter_dsc.box_h;
    if (lv_draw_buf_width_to_stride(letter_dsc.box_w, LV_COLOR_FORMAT_A8) != stride ||
        !lv_font_get_glyph_bitmap(&letter_dsc, &below))
        return NULL;
    /* Two dots centred over the letter, their lower edge the gap above it. */
    float gap = (plain < 'a' ? 0.0775f : 0.0975f) * em, size = 0.1025f * em;
    float centre = letter_dsc.box_w / 2.0f, apart = (0.085f * em + size) / 2;
    /* Each dot centred on a pixel: one solid pixel and soft edges, also in
     * the small sizes. */
    float left = floorf(centre - apart) + 0.5f, right = floorf(centre + apart) + 0.5f;
    float cy = fmaxf(floorf(extra - gap - size / 2) + 0.5f, size / 2);
    for (int row = 0; row < extra; row++)
        for (int col = 0; col < g->box_w; col++) {
            int cover = dot_cover(col, row, left, cy, size / 2) +
                        dot_cover(col, row, right, cy, size / 2);
            out[row * stride + col] = (uint8_t)LV_MIN(255, cover);
        }
    return draw_buf;
}

static const lv_font_t *panel_font(const lv_font_t *base)
{
    static lv_font_t fonts[8], extras[8];
    static const lv_font_t *sources[8];
    size_t slot=0;
    for (; slot<8 && sources[slot]; slot++)
        if (sources[slot]==base) return &fonts[slot];
    if (slot==8) return base;
    extras[slot]=(lv_font_t){.get_glyph_dsc=umlaut_dsc, .get_glyph_bitmap=umlaut_bitmap,
        .line_height=base->line_height, .base_line=base->base_line,
        .cap_height=base->cap_height, .x_height=base->x_height, .user_data=(void *)base};
    sources[slot]=base;
    fonts[slot]=*base;
    fonts[slot].fallback=&extras[slot];
    return &fonts[slot];
}
