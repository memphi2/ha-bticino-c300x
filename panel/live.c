#include "lvgl.h"
#include "symbols.h"
#include "live.h"
#include <errno.h>
#include <fcntl.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "entry_font.h"
#define F(n) panel_font(&lv_font_montserrat_##n)
#define WHITE 0xf6f7fa
#define MUTED 0xb2bfd1
#include "theme.h"
#define BLUE palette->accent
#define GOLD 0xffd17c
#define PEACH 0xffa77e
#define GREEN 0x72e2b7
#define BASE palette->surface
#define EQ(a, b) (!strcmp((a), (b)))
#define THERMAL(d) (EQ(d, "climate") || EQ(d, "water_heater"))
#define PICTURE(d) (EQ(d, "camera") || EQ(d, "image") || EQ(d, "visit"))
#define PAGE_COUNT 14
#define VISITOR_PAGE 13
#define VISIT_TARGET 1000
#define VISIT_GROUP 4
static int visit_total;
static int last_visit_row(void) { return LV_MAX(0, (visit_total-3)/2); }
#define POWER_PAGE 12
#define ALARM_PAGE 5
#define CAMERA_PAGE 6
static bool german;
#define TR(en, de) (german ? (de) : (en))
#define CUSTOM_FIRST 7
#define CUSTOM_BASE (16 * CUSTOM_FIRST)
#define CLIMATE_BASE (3 * 16)
#define POWER_BASE (CUSTOM_BASE + 16 * (POWER_PAGE - CUSTOM_FIRST))
#define COUNT (POWER_BASE + 16)
#define HEADER_SLOT (POWER_BASE + 1)
static int first_slot(int p)
{
    if (p < POWER_PAGE) return p * 16;
    return POWER_BASE + (p - POWER_PAGE) * 8;
}
static int slot_page(int i)
{
    if (i < POWER_BASE) return i / 16;
    return POWER_PAGE + (i - POWER_BASE) / 8;
}
static int counts[PAGE_COUNT];
static int grid_cols[PAGE_COUNT], grid_rows[PAGE_COUNT];
static int capacity(int p) { return grid_cols[p] * grid_rows[p]; }
static bool valid_bank(int p, int bank)
{
    return capacity(p) ? bank >= 0 && bank < counts[p] && !(bank % capacity(p)) :
                         bank == 0 || (p == 3 && bank > 0 && bank % 4 == 0 && bank < counts[p] - 1);
}
#define INLINE_CHOICES 16
struct feature_row {
    int inline_count, inline_pos, gauge_rgb;
    union {
        struct { char inline_keys[INLINE_CHOICES][11], inline_labels[INLINE_CHOICES][25]; };
        struct { int band_count, starts[INLINE_CHOICES], colors[INLINE_CHOICES]; };
    };
    bool inline_selected[INLINE_CHOICES], dropdown;
    unsigned style;
    int pos;
};
struct tile {
    char name[49], value[49], domain[24], icon[49], status[49], extra[49], raw[49], current[49],
        unit[49];
    int mask, pos, color;
    struct feature_row features[2];
    unsigned style, columns;
    bool hide_name, hide_icon;
    double low, high, step, target;
};
static struct tile tiles[COUNT], pending[COUNT];
static struct {
    double data[32];
    int count;
} history[COUNT];
static struct header {
    char clock[8], icon[20], value[49];
} top, next_top;
static char pages[PAGE_COUNT][23] = {"Favorites", "Lighting", "Shades", "Climate", "More", "Alarm", "Cameras"};
static const char *nav[] = {"Favorites", "Lights", "Shades", "Climate", "More", "Alarm", "Cameras"};
static char symbols[PAGE_COUNT][16] = {"star", "bulb", "shades", "temp", "more", "shield", "camera"};
static const char *actions[] = {"power", "less", "more", "open", "stop", "close", "media"};
static int controls_page, control_pages;
static bool detail_actions;
static int page = -1, detail = -1, offset, room = CLIMATE_BASE;
static bool dirty, ready, waiting, rebuild, disconnected;
static lv_obj_t *offline_layer;
static bool changed[COUNT];
static lv_obj_t *cards[COUNT], *page_body;
static int result;
static void finish(int code) { result = code; }
int live_result(void) { return result < 0 ? 0 : result; }

static uint32_t heartbeat;
static char buffer[3072];
static size_t used;
static lv_obj_t *readouts[COUNT];

static lv_obj_t *block(lv_obj_t *parent, int x, int y, int w, int h, int color, int radius)
{
    lv_obj_t *o = lv_obj_create(parent);
    lv_obj_remove_style_all(o);
    lv_obj_set_scrollable(o, false);
    lv_obj_set_clickable(o, false);
    lv_obj_set_size(o, w, h);
    lv_obj_set_pos(o, x, y);
    lv_obj_set_style_bg_color(o, lv_color_hex(color), 0);
    lv_obj_set_style_bg_opa(o, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(o, radius, 0);
    return o;
}
static lv_obj_t *text(lv_obj_t *parent, int x, int y, int w, const char *s, int color,
                      const lv_font_t *font)
{
    lv_obj_t *l = lv_label_create(parent);
    lv_obj_set_style_text_font(l, font, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(color), 0);
    lv_obj_set_width(l, w);
    lv_label_set_long_mode(l, LV_LABEL_LONG_MODE_DOTS);
    lv_label_set_text(l, s);
    lv_obj_set_height(l, lv_font_get_line_height(font) + 2);
    lv_obj_set_clickable(l, false);
    lv_obj_set_pos(l, x, y);
    return l;
}
static const lv_font_t *fit(const char *s, int width, const lv_font_t *preferred)
{
    const lv_font_t *sizes[] = {F(48), F(32), F(24), F(20), F(18)};
    for (size_t j = 0; j < sizeof sizes / sizeof sizes[0]; j++) {
        if (sizes[j]->line_height > preferred->line_height)
            continue;
        lv_point_t size;
        lv_text_get_size(&size, s, sizes[j], 0, 0, LV_COORD_MAX, LV_TEXT_FLAG_NONE);
        if (size.x <= width)
            return sizes[j];
    }
    return F(16);
}

static bool unavailable(const struct tile *t)
{
    return EQ(t->icon, "warning") && EQ(t->raw, "-") && !t->mask;
}

static void heading(lv_obj_t *o, int x, int y, int w, const char *s, const lv_font_t *font)
{
    font = fit(s, w - 1, font);
    text(o, x, y, w, s, WHITE, font);
    text(o, x + 1, y, w, s, WHITE, font);
}
static lv_obj_t *center(lv_obj_t *o, int x, int y, int w, const char *s, int color,
                        const lv_font_t *font)
{
    lv_obj_t *l = text(o, x, y, w, s, color, font);
    lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_CENTER, 0);
    return l;
}
static lv_obj_t *card(int x, int y, int w, int h, int color)
{
    lv_obj_t *o = block(page_body ? page_body : lv_screen_active(), x, y, w, h, BASE, 22);
    lv_obj_set_style_bg_grad_dir(o, LV_GRAD_DIR_VER, 0);
    lv_obj_set_style_bg_grad_color(o, lv_color_hex(BASE), 0);
    lv_obj_set_style_bg_color(o, lv_color_mix(lv_color_hex(color), lv_color_hex(BASE), 29), 0);
    lv_obj_set_style_border_width(o, 1, 0);
    lv_obj_set_style_border_color(o, lv_color_mix(lv_color_hex(color), lv_color_hex(BASE), 51), 0);
    return o;
}
static int accent(const struct tile *t) { return t->color; }
static int arg(lv_event_t *e) { return (intptr_t)lv_event_get_user_data(e); }
static void bind_page_target(lv_obj_t *obj);
static void click(lv_obj_t *o, lv_event_cb_t fn, int code)
{
    bind_page_target(o);
    lv_obj_set_clickable(o, true);
    lv_obj_set_style_bg_opa(o, LV_OPA_80, LV_STATE_PRESSED);
    lv_obj_add_event_cb(o, fn, LV_EVENT_CLICKED, (void *)(intptr_t)code);
}
enum { TILE_HIDDEN = 1 << 15, TILE_RANGE = 1 << 30 };
static int board = -1, board_serial, board_camera = -1;
static bool board_error, board_pages, map_active;
static char map_title[49];
static bool playing_visit, clip_failed;
/* Camera or visitor clip sound as HA reports it: 0 none, 1 muted, 2 playing. */
static int sound_state;
/* The volume HA keeps, in percent, and the slider that sets it. The slider
 * opens with the speaker button and closes when it is left alone. */
static int sound_level = 50, volume_sent = -1;
static bool volume_open;
static uint32_t volume_touched, volume_told;
static lv_obj_t *volume_readout;
/* The station microphone for the live camera as HA reports it: 0 none,
 * 1 offered, 2 open. It opens only by a tap here and only when HA confirms. */
static int talk_state;
static void toggle_visit(lv_event_t *e);
static void map_reset(void);
static void map_frame(int serial, unsigned char *pixels);
#include "cameras.h"
static void reset_access(void);
static int return_detail = -1;
static bool return_actions;
enum { TAB_COLUMNS = 5 };
static int tabs[PAGE_COUNT], tab_count, first_tab;
/* The page the tab bar was last drawn for, and whether the user has moved
 * the bar since: until then it shows the bank of the active tab. */
static int bar_page = -1;
static bool bar_moved;

/* Move only far enough to reveal the selected tab. */
static void show_tab(int index)
{
    first_tab = LV_CLAMP(LV_MAX(0, index - TAB_COLUMNS + 1), first_tab, index);
}
static void cancel_tap(void);
static void stop_visits(void);
static void open_view(int n, bool play)
{
    if (waiting)
        return;
    cancel_tap();
    playing_visit = play;
    clip_failed = false;
    map_active = board_pages = false;
    board_serial = 0;
    board = board_camera = -1;
    board_error = false;
    stop_visits();
    camera_reset();
    reset_access();
    if (n == -3) return_actions = detail_actions;
    detail_actions = n == -1 && detail == HEADER_SLOT && return_actions;
    if (n == -3) {
        return_detail = detail;
        detail = HEADER_SLOT;
    } else if (n == -1 && detail == HEADER_SLOT) {
        detail = return_detail;
    } else if (n == -1) {
        if (detail >= 0 && page != ALARM_PAGE) {
            detail = -1;
        } else {
            finish(-1);
        }
    } else if (n == -6 || n == -7) {
        int next = offset + (n == -6 ? -1 : 1) * capacity(page);
        if (!capacity(page) || !valid_bank(page, next)) return;
        offset = next;
    } else if (n == -4)
        offset -= 4;
    else if (n == -2)
        offset = valid_bank(page, offset + 4) ? offset + 4 : 0;
    else if (n >= VISIT_TARGET) {
        int position = n - VISIT_TARGET;
        /* Shift the overview only when the photo leaves its two visible rows. */
        if (position < offset) offset -= 2;
        else if (position >= offset + VISIT_GROUP) offset += 2;
        detail = first_slot(VISITOR_PAGE) + position - offset;
    } else if (n >= 100) {
        int i = n - 100;
        if (page == 3 && room != i && !tiles[i].style) {
            room = i;
            offset = 0;
        } else {
            if (capacity(page)) offset = (i-first_slot(page)) / capacity(page) * capacity(page);
            detail = i;
        }
    } else {
        page = n;
        offset = 0;
        detail = page == ALARM_PAGE ? first_slot(page) : -1;
    }
    if (!result) {
        waiting = true;
        if (printf("%c %d %d %d %d\n", play ? 'R' : 'V', page, offset, room, detail) < 0 || fflush(stdout))
            finish(8);
    }
}
static void navigate_to(int n) { open_view(n, false); }

static void toggle_visit(lv_event_t *e)
{
    int i = arg(e);
    if (page == VISITOR_PAGE && EQ(tiles[i].extra, "clip"))
        open_view(100+i, !playing_visit);
}

static bool video_detail(void)
{
    return detail >= 0 && (EQ(tiles[detail].domain, "camera") ||
           (playing_visit && page == VISITOR_PAGE && EQ(tiles[detail].domain, "visit")));
}

/* Open the volume slider. Muted sound comes back with the same tap; playing
 * sound is muted by a tap while the slider is open. The button changes when
 * HA confirms it. */
static void sound_clicked(lv_event_t *e)
{
    int i = arg(e);
    if (waiting || detail != i || !sound_state) return;
    bool open = volume_open;
    volume_open = true;
    volume_touched = lv_tick_get();
    dirty = rebuild = true;
    if (sound_state == 2 && !open) return;
    if (printf("S %d %d\n", i, sound_state == 1) < 0 || fflush(stdout)) finish(8);
}

/* Ask HA to open or close the microphone. The button changes when HA
 * confirms it. */
static void talk_clicked(lv_event_t *e)
{
    int i = arg(e);
    if (waiting || detail != i || !talk_state) return;
    if (printf("T %d %d\n", i, talk_state == 1) < 0 || fflush(stdout)) finish(8);
}

/* The sound follows the slider while it moves. Where it is let go is the
 * level HA keeps; let go at the bottom it mutes. */
static void volume_dragged(lv_event_t *e)
{
    int i = arg(e);
    if (waiting || detail != i || !sound_state) return;
    int level = lv_slider_get_value(lv_event_get_target_obj(e));
    bool final = lv_event_get_code(e) == LV_EVENT_RELEASED;
    volume_touched = lv_tick_get();
    if (volume_readout) lv_label_set_text_fmt(volume_readout, "%d%%", level);
    if (final) {
        if (volume_sent < 0 && level == (sound_state == 2 ? sound_level : 0)) return;
    } else if (level == volume_sent || (volume_sent >= 0 && lv_tick_elaps(volume_told) < 100))
        return;
    volume_sent = final ? -1 : level;
    if (final) {
        /* Shown at once; HA's answer corrects it. */
        sound_state = level ? 2 : 1;
        if (level) sound_level = level;
        dirty = rebuild = true;
    }
    volume_told = lv_tick_get();
    if (printf("S %d %d %d\n", i, level, final) < 0 || fflush(stdout)) finish(8);
}
static void volume_tick(void)
{
    if (volume_open && lv_tick_elaps(volume_touched) >= 4000) {
        volume_open = false;
        dirty = rebuild = true;
    }
}

static void navigate(lv_event_t *e)
{
    navigate_to(arg(e));
}
static void send_action(int i, int k)
{
    if (waiting)
        return;

    if ((tiles[i].mask & (1 << k)) && (printf("%d %s\n", i, actions[k]) < 0 || fflush(stdout)))
        finish(8);
}
static void action(lv_event_t *e)
{
    send_action(arg(e) / 8, arg(e) % 8);
}
static void toggle(lv_obj_t *o, int x, int y, int i)
{
    struct tile *t = &tiles[i];
    if (!(t->mask & 1))
        return;
    bool on = EQ(t->raw, "on");
    lv_obj_t *track = block(o, x, y, 48, 28, on ? accent(t) : 0x465161, 15);
    block(track, on ? 24 : 4, 4, 20, 20, on ? 0x121923 : 0xd9dfe9, 10);
    lv_obj_set_ext_click_area(track, 14);
    click(track, action, i * 8);
}
static void key(lv_obj_t *o, int x, int y, int size, const char *s, int i, int k)
{
    if (!(tiles[i].mask & (1 << k)))
        return;
    bool primary = k == 6;
    lv_obj_t *b = block(o, x, y, size, size, primary ? accent(&tiles[i]) : 0x354052, size / 2);
    center(b, 0, (size - 24) / 2, size, s, primary ? BASE : WHITE, F(20));
    lv_obj_set_ext_click_area(b, 7);
    click(b, action, i * 8 + k);
}
static double temperature_at(const struct tile *t, int pos)
{
    if (pos == t->pos) return t->target;
    double steps = (t->high - t->low) * pos / 1000 / t->step;
    return fmin(t->high, t->low + nearbyint(steps) * t->step);
}

static void format_temperature(char *s, size_t size, double value)
{
    int precision = fabs(value * 10 - round(value * 10)) < 0.00001 ? 1 :
                    fabs(value * 100 - round(value * 100)) < 0.00001 ? 2 : 3;
    snprintf(s, size, "%.*f°", precision, value);
}

/* One pointer owns the drag. Always compare the release with the last
 * transmission, including a return to the original setting. */
static struct {
    lv_obj_t *owner;
    int value;
    uint32_t tick;
} light_drag;

static bool light_update(lv_event_t *e, int value, int original)
{
    lv_obj_t *owner = lv_event_get_target_obj(e);
    bool final = lv_event_get_code(e) == LV_EVENT_RELEASED;
    bool same = owner == light_drag.owner;
    bool send = value != (same ? light_drag.value : original) &&
                (final || !same || lv_tick_elaps(light_drag.tick) >= 100);
    if (final)
        light_drag.owner = NULL;
    else if (send) {
        light_drag.owner = owner;
        light_drag.value = value;
        light_drag.tick = lv_tick_get();
    }
    return send;
}

static void drag(lv_event_t *e)
{
    if (waiting)
        return;
    int i = arg(e);
    struct tile *t = &tiles[i];
    lv_obj_t *o = lv_event_get_target_obj(e);
    bool arc = THERMAL(t->domain);
    int pos = arc ? lv_arc_get_value(o) : lv_slider_get_value(o);
    char s[48];
    if (arc)
        format_temperature(s, sizeof s, temperature_at(t, pos));
    else
        snprintf(s, sizeof s, "%d%%", (pos + 5) / 10);
    if (!(t->style & TILE_RANGE)) lv_label_set_text(readouts[i], s);
    if (arc && lv_event_get_code(e) == LV_EVENT_RELEASED &&
        fabs(temperature_at(t, pos) - t->target) < 0.0005) {
        lv_arc_set_value(o, t->pos);
        return;
    }
    if (EQ(t->domain, "light") ? light_update(e, pos, t->pos) :
        (lv_event_get_code(e) == LV_EVENT_RELEASED && pos != t->pos)) {
        if (printf("%d %s %d\n", i, t->style & TILE_RANGE ? "range" : "set", pos) < 0 || fflush(stdout))
            finish(8);
    }
}
static void bind_drag(lv_obj_t *o, int i)
{
    lv_obj_add_event_cb(o, drag, LV_EVENT_VALUE_CHANGED, (void *)(intptr_t)i);
    lv_obj_add_event_cb(o, drag, LV_EVENT_RELEASED, (void *)(intptr_t)i);
}
static lv_obj_t *track_bar(lv_obj_t *o, int x, int y, int w, int pos, int color)
{
    lv_obj_t *bar = lv_slider_create(o);
    lv_obj_set_pos(bar, x, y);
    lv_obj_set_size(bar, w, 22);
    lv_slider_set_range(bar, 0, 1000);
    lv_slider_set_value(bar, pos, LV_ANIM_OFF);
    const int parts[] = {LV_PART_MAIN, LV_PART_INDICATOR, LV_PART_KNOB};
    for (int j = 0; j < 3; j++) {
        lv_obj_set_style_bg_opa(bar, LV_OPA_COVER, parts[j]);
        lv_obj_set_style_radius(bar, LV_RADIUS_CIRCLE, parts[j]);
        lv_obj_set_style_bg_color(bar,
                                  lv_color_hex(j == 2 ? 0xfff9ec
                                               : j    ? color
                                                      : 0x424d5c),
                                  parts[j]);
    }
    lv_obj_set_style_pad_all(bar, 2, LV_PART_KNOB);
    lv_obj_set_ext_click_area(bar, 13);
    return bar;
}
static void slider(lv_obj_t *o, int x, int y, int w, int i, int color)
{
    bind_drag(track_bar(o, x, y, w, tiles[i].pos, color), i);
}
static bool digits(const char *s, int max);
static void degrees(char *s);
#include "charts.h"
#include "navigation.h"
enum swipe_kind { SWIPE_CONTENT, SWIPE_AGENDA, SWIPE_CONTROL, SWIPE_LIST, SWIPE_ENERGY, SWIPE_FORECAST };
static void bind_swipe(lv_obj_t *obj, enum swipe_kind kind);
static void swipe_controls(int dir);
static lv_obj_t *detail_panel;
static void detail_surface(lv_obj_t *o) { detail_panel=o; }
#include "assist.h"
#include "extras.h"

static void graph(lv_event_t *e)
{
    int i = arg(e), n = history[i].count;
    struct chart *p24 = hourly(i);
    if (p24) {
        lv_obj_t *obj = lv_event_get_target_obj(e);
        draw_hours(e,p24,accent(&tiles[i]),lv_obj_get_width(obj)-4,lv_obj_get_height(obj)-5);
        return;
    }
    if (n < 2)
        return;
    double *p = history[i].data, lo = p[0], hi = p[0];
    for (int j = 1; j < n; j++) {
        lo = fmin(lo, p[j]);
        hi = fmax(hi, p[j]);
    }
    lv_obj_t *o = lv_event_get_target_obj(e);
    int w = lv_obj_get_width(o) - 4, h = lv_obj_get_height(o) - 5, x = 0, y = 0;
    for (int j = 0; j < n; j++) {
        int u = 2 + j * w / (n - 1),
            v = 2 + (hi == lo ? h / 2 : (int)(h * ((hi - p[j]) / (hi - lo))));
        if (j) {
            if (w < 240) {
                /* Fill one trapezoid per interval, independent of pixel width. */
                lv_area_t a;
                lv_obj_get_coords(o, &a);
                lv_draw_triangle_dsc_t fill;
                lv_draw_triangle_dsc_init(&fill);
                fill.color = lv_color_mix(lv_color_hex(accent(&tiles[i])), lv_color_hex(BASE), 30);
                fill.p[0] = (lv_point_precise_t){a.x1 + x, a.y1 + y};
                fill.p[1] = (lv_point_precise_t){a.x1 + u, a.y1 + v};
                fill.p[2] = (lv_point_precise_t){a.x1 + u, a.y1 + h + 2};
                if (v < h + 2)
                    lv_draw_triangle(lv_event_get_layer(e), &fill);
                fill.p[1] = fill.p[2];
                fill.p[2].x = a.x1 + x;
                if (y < h + 2)
                    lv_draw_triangle(lv_event_get_layer(e), &fill);
            }
            stroke(e, x, y, u, v, w < 240 ? 2 : 3, accent(&tiles[i]));
        }
        x = u;
        y = v;
    }
}
static void trend(lv_obj_t *o, int x, int y, int w, int h, int i)
{
    lv_obj_t *g = block(o, x, y, w, h, BASE, 0);
    lv_obj_set_style_bg_opa(g, 0, 0);
    lv_obj_add_event_cb(g, graph, LV_EVENT_DRAW_MAIN, (void *)(intptr_t)i);
}
static void subtitle(const struct tile *t, char *s, size_t len)
{
    if (THERMAL(t->domain) && strstr(t->value, " / ")) {
        char target[32] = {0};
        sscanf(strstr(t->value, " / ") + 3, "%31s", target);
        snprintf(s, len, "%s %s%s %s", t->status,
                 EQ(t->status, TR("Heating", "Heizt")) || EQ(t->status, TR("Cooling", "Kühlt")) ? TR("to ", "auf ") : "", target,
                 t->unit);
    } else if (EQ(t->domain, "light") && t->pos > 0)
        snprintf(s, len, "%d%%  %s", (t->pos + 5) / 10, t->status);
    else
        snprintf(s, len, "%s", EQ(t->domain, "sensor") ? t->value : t->status);
}
static lv_obj_t *badge(lv_obj_t *o, int x, int y, const struct tile *t)
{
    lv_obj_t *disc = block(o, x, y, 50, 50, accent(t), 25);
    lv_obj_set_style_bg_opa(disc, 50, 0);
    const char *icon = t->icon;
    if (EQ(icon, "window") && EQ(t->raw, "on"))
        icon = "window_open";
    if (EQ(icon, "lock") && (EQ(t->raw, "unlocked") || EQ(t->raw, "open")))
        icon = "unlocked";
    symbol(disc, 10, 10, 30, accent(t), icon);
    return disc;
}

static void sensor_detail(int i)
{
    struct tile *t = &tiles[i];
    int c = accent(t), n = history[i].count;
    lv_obj_t *o = card(18, 78, 988, 424, c);
    badge(o, 30, 28, t);
    text(o, 96, 42, 320, TR("Current value", "Aktueller Wert"), MUTED, F(20));
    int value_width = hourly(i) ? 422 : 900;
    text(o, 30, 98, value_width, t->value, WHITE, fit(t->value, value_width, F(48)));
    if (!EQ(t->extra, "-"))
        text(o, 32, hourly(i) ? 157 : 169, 896, t->extra, MUTED, F(18));
    struct chart *p = hourly(i);
    if (p) {
        char label[96];
        bool fine = p->count != p->hours;
        const char *metric = p->energy ? TR("Energy change","Energiebilanz") :
            fine ? TR("10 min mean","10-Minuten-Mittel") : TR("Hourly mean","Stundenmittel");
        snprintf(label, sizeof label, TR("%s  /  %d h  /  to %s", "%s  /  %d h  /  bis %s"),
                 metric, p->hours, p->end);
        text(o, 483, 30, 475, label, MUTED, F(18));
        snprintf(label, sizeof label, "%.6g %s", p->energy ? p->sum : p->sum / p->valid,
                 EQ(p->unit, "-") ? "" : p->unit);
        text(o, 483, 66, 474, label, c, F(32));
        snprintf(label, sizeof label, TR("%d of %d intervals%s", "%d von %d Intervallen%s"), p->valid, p->count,
                 p->valid < p->count ? TR("  /  partial", "  /  unvollständig") : "");
        text(o, 483, 118, 450, label, p->valid < p->count ? GOLD : MUTED, F(16));
        for (int j = 0; j < 4; j++)
            block(o, 148, 204 + j * 54, 802, 1, 0x394554, 0);
        snprintf(label, sizeof label, "%.5g", p->high);
        text(o, 30, 195, 115, label, WHITE, F(16));
        snprintf(label, sizeof label, "%.5g", p->low);
        text(o, 30, 356, 115, label, WHITE, F(16));
        trend(o, 146, 201, 806, 173, i);
        for (int j = 0; j < 5; j++) {
            int minutes = p->hours * (4-j) * 15;
            if (minutes%60) snprintf(label,sizeof label,"-%d:%02d",minutes/60,minutes%60);
            else snprintf(label, sizeof label, "-%d h", minutes/60);
            center(o, 110 + j * 200, 386, 80, j == 4 ? p->end : label, MUTED, F(14));
        }
        return;
    }
    if (!n || EQ(t->raw, "-"))
        return;
    block(o, 32, 211, 922, 1, 0x414c5b, 0);
    text(o, 32, 229, 600, TR("Recent readings", "Letzte Messwerte"), WHITE, F(18));
    if (n == 1) {
        text(o, 32, 302, 890, TR("Waiting for a change in value", "Warte auf die nächste Wertänderung"), MUTED, F(18));
        return;
    }
    double lo = history[i].data[0], hi = lo, mean = lo / n;
    for (int j = 1; j < n; j++) {
        mean += history[i].data[j] / n;
        lo = fmin(lo, history[i].data[j]);
        hi = fmax(hi, history[i].data[j]);
    }
    char label[48];
    snprintf(label, sizeof label, TR("High  %.6g", "Max   %.6g"), hi);
    text(o, 32, 267, 181, label, c, F(16));
    snprintf(label, sizeof label, TR("Avg   %.6g", "Mittel  %.6g"), mean);
    text(o, 32, 320, 181, label, c, F(16));
    snprintf(label, sizeof label, TR("Low   %.6g", "Min   %.6g"), lo);
    text(o, 32, 374, 181, label, c, F(16));
    for (int j = 0; j < 3; j++)
        block(o, 216, 278 + j * 53, 733, 1, 0x394554, 0);
    trend(o, 214, 276, 737, 111, i);
}

static int count(int n)
{
    int size = counts[n];
    if (n == VISITOR_PAGE)
        while (size > 1 && EQ(tiles[first_slot(n) + size - 1].domain, "empty"))
            size--;
    return size;
}
static bool picture_available(int i)
{
    return PICTURE(tiles[i].domain) && !unavailable(&tiles[i]) && !(tiles[i].style & TILE_HIDDEN);
}

static int picture_target(int dir)
{
    if (page == VISITOR_PAGE) {
        int position = offset + detail % 8 + dir;
        return position >= 0 && position < visit_total ? VISIT_TARGET + position : -1;
    }
    int n = count(page);
    for (int j = 1; j < n; j++) {
        int k = first_slot(page) + (detail - first_slot(page) + dir * j + n) % n;
        if (picture_available(k)) return 100 + k;
    }
    return -1;
}

#include "visit_scroll.h"
#include "detail_slide.h"
static void content_swipe(lv_event_t *event)
{
    static lv_point_t start;
    static int from_page, from_detail, held_y;
    static bool dragged, horizontal_drag, vertical_drag, stopped;
    static struct stroke drag;
    lv_event_code_t code = lv_event_get_code(event);
    if (code == LV_EVENT_CLICKED) {
        if (dragged || stopped) lv_event_stop_processing(event);
        return;
    }
    if (waiting || !lv_indev_active()) return;
    if (code==LV_EVENT_PRESSED) lv_indev_get_point(lv_indev_active(), &start);
    /* Below the header, a page with more cards or a paged board turns
     * its own content; the header still changes the page. */
    bool local=arg(event)==SWIPE_CONTENT && detail<0 && start.y>=76 &&
               (board_pages || (capacity(page) && count(page)>capacity(page)));
    bool bank_drag=page_body && detail<0 && !board_pages &&
        (arg(event)==SWIPE_LIST || local);
    bool sliding = bank_drag || (arg(event) == SWIPE_CONTENT && page_body && !local);
    bool subview=!sliding && (local || arg(event)!=SWIPE_CONTENT || detail>=0);
    if (code == LV_EVENT_PRESS_LOST) {
        if (subview) detail_settle(false);
        if (vertical_drag && visit_strip) settle_visits(visit_y, 0, 0);
        if (sliding && horizontal_drag) settle_page(lv_obj_get_x(page_body));
        return;
    }
    lv_point_t pt;
    lv_indev_get_point(lv_indev_active(), &pt);
    if (lv_event_get_code(event) == LV_EVENT_PRESSED) {
        if (sliding) {
            stop_slide();
        }
        if (subview) detail_stop();
        stopped = false;
        held_y = 0;
        if (visit_strip && pt.y >= 76) {
            stopped = lv_anim_delete(visit_strip, move_visits);
            held_y = visit_y;
        }
        drag = (struct stroke){0};
        if (visit_strip) track_stroke(&drag, pt.y);
        vertical_drag = dragged = false;
        horizontal_drag = false;
        start = pt;
        from_page = page;
        from_detail = detail;
        return;
    }
    if (from_page != page || from_detail != detail) return;
    if (visit_strip && code == LV_EVENT_PRESSING) track_stroke(&drag, pt.y);
    int dx = pt.x - start.x, dy = pt.y - start.y;
    bool horizontal = abs(dx) > 2 * abs(dy);
    if (!dragged && (abs(dx) >= 15 || abs(dy) >= 15)) {
        dragged = true;
        cancel_tap();
        horizontal_drag = horizontal && (subview || bank_drag || tab_count > 1);
        vertical_drag = sliding && visit_strip && start.y >= 76 && abs(dy) > abs(dx);
    }
    if (stopped && !dragged && code == LV_EVENT_RELEASED && visit_strip)
        settle_visits(held_y, 0, 0);
    if (vertical_drag && visit_strip) {
        if (code == LV_EVENT_RELEASED)
            settle_visits(held_y, -dy, momentum(&drag, dy, pt.y));
        else {
            slide_rate(16);
            drag_visits(held_y - dy);
        }
        return;
    }
    if (subview && horizontal_drag) {
        detail_drag(local?SWIPE_LIST:arg(event),dx);
        if (code==LV_EVENT_RELEASED) detail_settle(horizontal);
        return;
    }
    if (sliding && horizontal_drag) {
        int direction=dx<0?1:-1;
        int next=offset+direction*(capacity(page)?capacity(page):4);
        if (bank_drag && !valid_bank(page,next)) {
            clear_neighbor();
            dx/=6;
        } else if (dx) reveal(dx,bank_drag?next:-1);
        if (code == LV_EVENT_PRESSING) slide_rate(16);
        lv_obj_set_x(page_body, dx);
    }
    if (code != LV_EVENT_RELEASED) return;
    if (subview || !horizontal_drag) return;
    if (abs(dx) < (sliding ? PAGE_THRESHOLD : 70) || !horizontal) {
        if (sliding) settle_page(dx);
        return;
    }
    int dir = dx < 0 ? 1 : -1;
    if (bank_drag) {
        slide_gap=dir*PAGE_WIDTH;
        slide_from=dx+slide_gap;
        navigate_to(capacity(page)?(dir>0?-7:-6):(dir>0?-2:-4));
        return;
    }
    if (tab_count < 2) return;
    if (sliding) {
        advance_page(dir, dx);
    } else {
        int target = beside(dir);
        show_tab(target);
        navigate_to(tabs[target]);
    }
}

/* Register before the tap callback so a drag never selects a list item. */
static void bind_swipe(lv_obj_t *obj, enum swipe_kind kind)
{
    void *data = (void *)(intptr_t)kind;
    lv_obj_set_clickable(obj, true);
    lv_obj_set_press_lock(obj, true);
    lv_obj_add_event_cb(obj, content_swipe, LV_EVENT_PRESSED, data);
    lv_obj_add_event_cb(obj, content_swipe, LV_EVENT_PRESSING, data);
    lv_obj_add_event_cb(obj, content_swipe, LV_EVENT_RELEASED, data);
    lv_obj_add_event_cb(obj, content_swipe, LV_EVENT_PRESS_LOST, data);
    lv_obj_add_event_cb(obj, content_swipe, LV_EVENT_CLICKED, data);
}

/* Only tap targets need their own handler. Empty space hits the page
 * underneath. Sliders, dials and other drag controls keep the pointer. */
static void bind_page_target(lv_obj_t *obj)
{
    if (!page_body) return;
    lv_obj_t *parent = lv_obj_get_parent(obj);
    while (parent && parent != page_body) parent = lv_obj_get_parent(parent);
    if (!parent) return;
    for (uint32_t i = 0; i < lv_obj_get_event_count(obj); i++)
        if (lv_event_dsc_get_cb(lv_obj_get_event_dsc(obj, i)) == content_swipe)
            return;
    bind_swipe(obj, SWIPE_CONTENT);
}

static lv_obj_t *swipe_area(lv_obj_t *root, int x, int y, int w, int h)
{
    lv_obj_t *area = block(root, x, y, w, h, BASE, 0);
    lv_obj_set_style_bg_opa(area, LV_OPA_TRANSP, 0);
    bind_swipe(area, SWIPE_CONTENT);
    return area;
}

static void toggle_fullscreen(lv_event_t *event)
{
    (void)event;
    if (waiting || detail != video.index || talk_state == 2 ||
        !video.decoded) return;
    video.fullscreen = !video.fullscreen;
    volume_open = false;
    volume_readout = NULL;
    dirty = rebuild = true;
}

#include "tile_style.h"
#include "tiles.h"
#include "color_wheel.h"
#include "playback.h"
#include "shades.h"
static int control_count;
static void wide(int i, int slot, bool expanded)
{
    struct tile *t = &tiles[i];
    int c = accent(t), w = expanded && !control_count ? 988 : 487, h = expanded ? 424 : 205;
    lv_obj_t *o = card(18 + (slot % 2) * 501, 78 + 219 * (slot / 2), w, h, c);
    cards[i] = o;
    if (!expanded && t->style) { styled_tile(o,i,w,h); return; }
    badge(o, 18, 17, t);

    if (!expanded && !unavailable(t))
        click(o, navigate, 100 + i);
    if (EQ(t->domain, "cover") && t->pos >= 0) {
        blind_view(o, i, w, expanded);
        return;
    }
    heading(o, 79, 29, w - 172, t->name, expanded ? F(24) : F(20));
    toggle(o, w - 76, 29, i);
    char val[120];
    bool shade = EQ(t->domain, "cover") || EQ(t->domain, "valve");
    if (t->pos >= 0)
        snprintf(val, sizeof val, "%d%%", (t->pos + 5) / 10);
    else
        snprintf(val, sizeof val, "%s", EQ(t->domain, "sensor") ? t->value : t->status);
    bool picker = expanded && EQ(t->domain, "light") && wheel.enabled && color_picker(o);
    bool playback = expanded && EQ(t->domain, "media_player") && track.duration;
    int width = picker ? 113 : expanded ? w - 54 : shade ? 200 : t->pos >= 0 ? 190 : w - 54;
    readouts[i] = text(o, 26, playback ? 85 : expanded ? 111 : 84, width, val,
                       unavailable(t) ? MUTED : WHITE, fit(val, width, F(32)));
    if (unavailable(t))
        return;
    if (!expanded && !shade && t->pos >= 0) {
        lv_obj_t *r = text(o, 222, 96, 206, t->status, MUTED, F(16));
        lv_obj_set_style_text_align(r, LV_TEXT_ALIGN_RIGHT, 0);
        symbol(o, w - 50, 95, 18, MUTED, "arrow");
    }
    if (t->pos >= 0 && !EQ(t->domain, "fan"))
        slider(o, 28, picker ? 302 : expanded ? 290 : 154, w - 56, i, c);
    if (shade) {
        for (int k = 0; k < 3; k++) {
            const char *glyph[] = {LV_SYMBOL_UP, LV_SYMBOL_STOP, LV_SYMBOL_DOWN};
            key(o, expanded ? (w - 250) / 2 + k * 95 : 249 + k * 72,
                expanded ? 339 : 73, expanded ? 60 : 48,
                glyph[k], i, 3 + k);
        }
    }
    if (expanded) {
        if ((t->mask & 1) && t->pos < 0 && !control_count) {
            lv_obj_t *power = block(o, 678, 110, 200, 200, EQ(t->raw, "on") ? c : 0x354052, 100);
            int ink = EQ(t->raw, "on") ? BASE : WHITE;
            center(power, 0, 51, 200, LV_SYMBOL_POWER, ink, F(48));
            center(power, 0, 123, 200, EQ(t->raw, "on") ? TR("Turn off", "Ausschalten") : TR("Turn on", "Einschalten"), ink, F(20));
            click(power, action, i * 8);
        }
        if (EQ(t->domain, "light")) {
            key(o, w / 2 - 105, 339, 60, LV_SYMBOL_MINUS, i, 1);
            key(o, w / 2 + 45, 339, 60, LV_SYMBOL_PLUS, i, 2);
        }
        if (playback) {
            playback_view(o, i, w, c);
            center(o, w / 2 - 80, 202, 160, EQ(t->raw, "playing") ?
                   TR("Playing", "Wiedergabe") : TR("Paused", "Pausiert"), c, F(16));
        } else if (EQ(t->domain, "media_player"))
            text(o, 26, 175, w - 54, t->value, c, F(20));
        if (t->pos >= 0 && !EQ(t->domain, "fan"))
            text(o, 26, 175, picker ? 112 : w - 54, t->status, c, picker ? F(16) : F(20));
        if (!EQ(t->extra, "-"))
            text(o, 26, playback ? 139 : 217, picker ? 112 : w - 54, t->extra, MUTED, F(18));

        if (t->mask & 64)
            key(o, (w - 76) / 2, 296, 76, EQ(t->raw, "playing") ? LV_SYMBOL_PAUSE : LV_SYMBOL_PLAY, i, 6);
    }
}
static void ticks(lv_event_t *e)
{
    int c = arg(e);
    int pos = lv_arc_get_value(lv_event_get_target_obj(e));
    for (int j = 0; j <= 60; j++) {
        double a = (135 + j * 4.5) * M_PI / 180, r = j % 5 ? 123 : 117;
        stroke(e, 149 + r * cos(a), 149 + r * sin(a), 149 + 131 * cos(a), 149 + 131 * sin(a), 2,
               j * 1000 <= pos * 60 ? c : 0x555f6a);
    }
}
static void thermostat(int i)
{
    struct tile *t = &tiles[i];
    int c = accent(t);
    lv_obj_t *o = card(18, 78, 487, 424, c);
    cards[i] = o;
    if (detail < 0 && t->style) { styled_tile(o,i,487,424); return; }
    symbol(o, 22, 23, 34, c, t->icon);
    heading(o, 64, 28, 287, t->name, F(20));
    lv_obj_t *pill = block(o, 352, 21, 114, 42, 0x353942, 21);
    center(pill, 0, 10, detail < 0 ? 90 : 114, t->status, c, F(16));
    if (detail < 0) {
        symbol(pill, 89, 12, 17, c, "arrow");
        lv_obj_t *header = block(o, 0, 0, 487, 74, BASE, 0);
        click(header, navigate, 100 + i);
        lv_obj_set_style_bg_opa(header, LV_OPA_TRANSP, 0);
    }
    char s[160];
    if (t->pos >= 0) {
        lv_obj_t *dial = lv_arc_create(o);
        lv_obj_set_size(dial, 298, 298);
        lv_obj_set_pos(dial, 94, 78);
        lv_arc_set_range(dial, 0, 1000);
        lv_arc_set_bg_angles(dial, 135, 45);
        lv_arc_set_value(dial, t->pos);
        lv_obj_set_style_arc_width(dial, 12, LV_PART_MAIN);
        lv_obj_set_style_arc_width(dial, 12, LV_PART_INDICATOR);
        lv_obj_set_style_arc_rounded(dial, true, LV_PART_MAIN);
        lv_obj_set_style_arc_rounded(dial, true, LV_PART_INDICATOR);
        lv_obj_set_style_arc_color(dial, lv_color_hex(0x454954), LV_PART_MAIN);
        lv_obj_set_style_arc_color(dial, lv_color_hex(c), LV_PART_INDICATOR);
        lv_obj_set_style_pad_all(dial, 6, LV_PART_KNOB);
        lv_obj_set_style_radius(dial, LV_RADIUS_CIRCLE, LV_PART_KNOB);
        lv_obj_set_style_bg_opa(dial, 255, LV_PART_KNOB);
        lv_obj_set_style_bg_color(dial, lv_color_hex(WHITE), LV_PART_KNOB);
        lv_obj_set_style_border_width(dial, 4, LV_PART_KNOB);
        lv_obj_set_style_border_color(dial, lv_color_hex(c), LV_PART_KNOB);
        lv_obj_add_event_cb(dial, ticks, LV_EVENT_DRAW_MAIN_END, (void *)(intptr_t)c);
        bind_drag(dial, i);
        center(o, 128, 164, 230, TR("Set temperature", "Solltemperatur"), MUTED, F(16));
        format_temperature(s, sizeof s, t->target);
        readouts[i] = center(o, 120, 195, 246, s, WHITE, F(48));
    } else
        center(o, 30, 187, 426, t->value, WHITE, F(24));
    if (!EQ(t->current, "-")) {
        snprintf(s, sizeof s, TR("Current %s %s", "Ist %s %s"), t->current, t->unit);
        center(o, 126, 262, 234, s, c, F(16));
    }
    key(o, 23, 342, 58, LV_SYMBOL_MINUS, i, 1);
    key(o, 405, 342, 58, LV_SYMBOL_PLUS, i, 2);
    if (unavailable(t))
        return;
    symbol(o, 171, 357, 25, c, EQ(t->domain, "water_heater") ? "drop" : "sun");
    center(o, 198, 359, 126, t->extra, WHITE, F(16));
}
static bool digits(const char *s, int max);
static void design_text_layer(void);
static void design_find(void);
static void design_text(const char *value);
#include "entry.h"
static bool parse_tile(char **f,char *s,char *extra_controls,int limit,struct tile *out);
#include "design.h"
#include "controls.h"
#include "access.h"

static void row(int i, int slot)
{
    struct tile *t = &tiles[i];
    int c = accent(t);
    lv_obj_t *o = card(519, 78 + 109 * slot, 487, 97, c);
    cards[i] = o;
    if (t->style) { styled_tile(o,i,487,97); return; }
    symbol(o, 24, 30, 34, c, t->icon);
    heading(o, 75, 20, 255, t->name, F(20));
    char s[164];
    subtitle(t, s, sizeof s);
    text(o, 75, 54, 255, s, MUTED, F(16));
    if (!EQ(t->current, "-")) {
        snprintf(s, sizeof s, "%s°", t->current);
        center(o, 324, 33, 110, s, WHITE, F(24));
    }
    symbol(o, 441, 38, 18, c, "arrow");
    if (count(page) > 5) bind_swipe(o, SWIPE_LIST);
    click(o, navigate, 100 + i);
}

static void back_clicked(lv_event_t *e)
{
    (void)e;
    if (waiting) return;
    if (page == POWER_PAGE && detail < 0 && energy_mode == 2 && flow_room) {
        energy_select(4);
    } else if (page == POWER_PAGE && detail < 0 && !energy_mode && hourly_view) {
        energy_select(-5);
    } else if (choice >= 0 || flags) {
        reset_access();
        dirty = rebuild = true;
    } else if (detail_actions) {
        detail_actions = false;
        dirty = rebuild = true;
    } else {
        navigate_to(-1);
    }
}

static void toggle_detail_actions(lv_event_t *e)
{
    (void)e;
    detail_actions = !detail_actions;
    dirty = rebuild = true;
}
/* The clock and the optional reading at the right of the title bar. */
static lv_obj_t *header_box;
static bool header_changed;
static bool page_swipe_enabled(void)
{
    return tab_count > 1 && (detail < 0 || (page == ALARM_PAGE && detail != HEADER_SLOT));
}

static void header_view(void)
{
    lv_obj_clean(header_box);
    if (!EQ(top.value, "-")) {
        if (detail != HEADER_SLOT) {
            lv_obj_t *hit = block(header_box, 798, 10, 124, 56, BASE, 18);
            lv_obj_set_style_bg_opa(hit, LV_OPA_TRANSP, 0);
            if (page_swipe_enabled()) bind_swipe(hit, SWIPE_CONTENT);
            click(hit, navigate, -3);
        }
        symbol(header_box, 810, 23, 30, GOLD, top.icon);
        center(header_box, 840, 27, 84, top.value, WHITE, F(18));
        block(header_box, 925, 26, 1, 26, 0x394251, 0);
    }
    center(header_box, 930, 24, 90, top.clock, WHITE, F(24));
}

/* Overview pages replace only the cards whose tiles changed. Hidden cards
 * of pages 1 to 3 wait for the next page view. */
/* Stack each column from the rendered heights, also after a state change. */
static void pack_columns(int n)
{
    if (page==VISITOR_PAGE || page==ALARM_PAGE || (page==CAMERA_PAGE && n==3)) return;
    bool wide_page=(page==1 || page==2) && !capacity(page);
    int cols=page==3?1:wide_page?2:capacity(page)?grid_cols[page]:n<=2?n:n<=4?2:n<=6?3:4;
    int first=first_slot(page);
    int top[4]={78,78,78,78}, slot=0;
    for (int i=first;i<first+n;i++) {
        if (!cards[i] || (page==3 && i==room)) continue;
        int col=slot++%cols;
        lv_obj_set_y(cards[i],top[col]);
        if (!lv_obj_is_hidden(cards[i]))
            top[col]+=lv_obj_get_style_height(cards[i],0)+(page==3?12:14);
    }
}

static bool replace_cards(bool single)
{
    int first = first_slot(page), n = count(page);
    if (page == 3) {
        if (!cards[room])
            return false;
        for (int i = first, k = 0; i < first + n; i++) {
            int slot = i == room ? -1 : k++ - offset;
            if (!changed[i])
                continue;
            changed[i] = false;
            if (i == room) {
                lv_obj_delete(cards[i]);
                thermostat(i);
            } else if (slot >= 0 && slot < 4 && cards[i]) {
                lv_obj_delete(cards[i]);
                row(i, slot);
            }
        }
        return true;
    }
    if ((page == 1 || page == 2) && !capacity(page)) {
        if (!cards[first + offset])
            return false;
        for (int k = 0; k < n; k++) {
            int i = first + k;
            if (!changed[i])
                continue;
            changed[i] = false;
            if (k >= offset && k < offset + 4 && cards[i]) {
                lv_obj_delete(cards[i]);
                wide(i, k - offset, false);
            }
        }
        return true;
    }
    if (!cards[first + (capacity(page) ? offset : 0)])
        return false;
    for (int i = first; i < first + n; i++) {
        if (!changed[i])
            continue;
        if (!cards[i]) { changed[i] = false; continue; }
        lv_obj_delete(cards[i]);
        compact(i, single ? 40 : 0);
        changed[i] = false;
    }
    return true;
}

#include "map.h"

static void board_touch(lv_event_t *e)
{
    if (waiting || page != board || !lv_indev_active() || !pictures[first_slot(page) % 16].image.data) return;
    lv_point_t pt;
    lv_indev_get_point(lv_indev_active(), &pt);
    lv_area_t box;
    lv_obj_get_coords(lv_event_get_target_obj(e), &box);
    int x = pt.x - box.x1, y = pt.y - box.y1;
    if (map_active) map_button_preview(x,y);
    if (x >= 0 && x < 988 && y >= 0 && y < 424 &&
        (printf("B %d %d %d\n", board_serial, x, y) < 0 || fflush(stdout))) finish(8);
}

static void draw_grid(int n, bool single)
{
    if (page == 3) {
        thermostat(room);
        for (int i = CLIMATE_BASE, k = 0; i < CLIMATE_BASE + n; i++)
            if (i != room) {
                if (k >= offset && k < offset + 4)
                    row(i, k - offset);
                k++;
            }
    } else if ((page == 1 || page == 2) && !capacity(page)) {
        for (int k = offset; k < n && k < offset + 4; k++)
            wide(first_slot(page) + k, k - offset, false);
    } else {
        int start = capacity(page) ? offset : 0;
        int end = capacity(page) ? LV_MIN(n, start+capacity(page)) : n;
        if (page == VISITOR_PAGE && visit_strip)
            end = LV_MIN(end, LV_MIN(VISIT_GROUP, visit_total - offset));
        for (int k = start; k < end; k++)
            compact(first_slot(page) + k, single ? 40 : 0);
    }
    pack_columns(n);
}

#include "neighbor.h"

static void visit_tap(lv_event_t *e);
static void render_content(void)
{
    int total = tab_count;
    bool single = total == 1 && (page == 0 || page >= 4) && detail < 0;
    dirty = false;
    if (!rebuild && detail < 0 && replace_cards(single)) {
        pack_columns(count(page));
        return;
    }
    rebuild = header_changed = power_changed = false;
    memset(changed, 0, sizeof changed);
    memset(cards, 0, sizeof cards);
    lv_obj_t *root = lv_screen_active();
    seek_bar = elapsed_label = NULL;
    counter = code_display = NULL;
    header_box = power_box = NULL;
    for (int j=0;j<16;j++) pictures[j].label=pictures[j].widget=NULL;
    bool scroll = page == VISITOR_PAGE && detail < 0 && last_visit_row();
    bool banks=detail<0 && ((page==3 && count(page)>5) || (capacity(page) && count(page)>capacity(page)) || page==board);
    detail_panel=NULL;
    begin_page(root, (page_swipe_enabled() || scroll || banks) && !*edit_key);
    visit_range = NULL;
    if (scroll) {
        make_visit_strip(single);
        lv_obj_t *surface = block(page_body,0,76,PAGE_WIDTH,2*visit_pitch,BASE,0);
        lv_obj_set_style_bg_opa(surface,LV_OPA_TRANSP,0);
        bind_swipe(surface,SWIPE_CONTENT);
        lv_obj_add_event_cb(surface,visit_tap,LV_EVENT_CLICKED,NULL);
    }
    if (page_body) bind_swipe(page_body, SWIPE_CONTENT);
    release_wheel();
    lv_obj_set_scrollable(root, false);
    lv_obj_set_style_bg_opa(root, 255, 0);
    lv_obj_set_style_bg_color(root, lv_color_hex(palette->canvas), 0);
    if (*edit_key) {
        for (int k=0;k<control_count;k++)
            if (EQ(controls[k].key,edit_key) && controls[k].label[0]=='=') { edit_view(root); return; }
        edit_key[0]=0;
        memset(edit_value,0,sizeof edit_value);
    }
    bool full = !map_active && detail>=0 && PICTURE(tiles[detail].domain) && !unavailable(&tiles[detail]);
    /* Never hide the active microphone indicator or its stop control. */
    bool can_expand = full && video_detail() && detail == video.index &&
                      video.decoded && talk_state != 2;
    if (!can_expand) video.fullscreen = false;
    if (full) {
        camera_view(root,detail,1024,600,true);
        detail_surface(lv_obj_get_child(root,-1));
    }
    if (video.fullscreen) {
        lv_obj_t *surface = block(root, 0, 0, 1024, 600, BASE, 0);
        lv_obj_set_style_bg_opa(surface, LV_OPA_TRANSP, 0);
        lv_obj_set_clickable(surface, true);
        lv_obj_add_event_cb(surface, toggle_fullscreen, LV_EVENT_CLICKED, NULL);
        return;
    }
    lv_obj_t *back = block(root, 20, 16, 46, 46, 0x242b36, 23);
    symbol(back, 11, 11, 24, WHITE, "back");
    lv_obj_set_ext_click_area(back, 10);
    click(back, back_clicked, -1);
    if (full) {
        int total = 0, current = 0;
        if (page == VISITOR_PAGE) {
            total = visit_total;
            current = offset + detail % 8 + 1;
        } else {
            for (int j = first_slot(page); j < first_slot(page) + count(page); j++) {
                if (!picture_available(j))
                    continue;
                total++;
                if (j == detail) current = total;
            }
        }
        lv_obj_t *title = block(root, 78, 16, 462, 46, 0x101923, 23);
        lv_obj_set_style_bg_opa(title, LV_OPA_80, 0);
        symbol(title, 14, 11, 24, BLUE, page == VISITOR_PAGE ? "person" : "camera");
        heading(title, 50, 10, total > 1 ? 285 : 390, tiles[detail].name, F(20));
        if (total > 1) {
            char pos[48];
            snprintf(pos, sizeof pos, "%d / %d", current, total);
            center(title, 339, 13, 114, pos, BLUE, F(16));
            swipe_area(root, 82, 0, 942, 76);
        }
        if (total > 1 || can_expand) {
            lv_obj_t *surface = swipe_area(root, 0, 76, 1024, 524);
            if (can_expand)
                lv_obj_add_event_cb(surface, toggle_fullscreen, LV_EVENT_CLICKED, NULL);
        }
        if (page == VISITOR_PAGE && EQ(tiles[detail].extra, "clip")) {
            int side = playing_visit ? 56 : 80;
            lv_obj_t *button = block(root, playing_visit ? 630 : 472,
                                     playing_visit ? 11 : 260, side, side, BLUE, side/2);
            center(button, playing_visit ? 0 : 3, (side-28)/2, side,
                   playing_visit ? LV_SYMBOL_STOP : LV_SYMBOL_PLAY, BASE, F(24));
            click(button, toggle_visit, detail);
        }
        if (sound_state && video_detail()) {
            bool on = sound_state == 2;
            lv_obj_t *speaker = block(root, 552, 16, 46, 46, on ? BLUE : 0x242b36, 23);
            center(speaker, 0, 12, 46, on ? LV_SYMBOL_VOLUME_MAX : LV_SYMBOL_MUTE,
                   on ? BASE : WHITE, F(20));
            lv_obj_set_ext_click_area(speaker, 10);
            click(speaker, sound_clicked, detail);
            volume_readout = NULL;
            volume_sent = -1;
            if (volume_open) {
                int level = on ? sound_level : 0;
                char percent[8];
                snprintf(percent, sizeof percent, "%d%%", level);
                lv_obj_t *box = block(root, 540, 72, 70, 292, 0x101923, 35);
                lv_obj_set_style_bg_opa(box, LV_OPA_80, 0);
                lv_obj_set_clickable(box, true);
                volume_readout = center(box, 0, 14, 70, percent, WHITE, F(16));
                lv_obj_t *bar = lv_slider_create(box);
                lv_obj_set_pos(bar, 24, 52);
                lv_obj_set_size(bar, 22, 216);
                lv_slider_set_range(bar, 0, 100);
                lv_slider_set_value(bar, level, LV_ANIM_OFF);
                const int parts[] = {LV_PART_MAIN, LV_PART_INDICATOR, LV_PART_KNOB};
                for (int j = 0; j < 3; j++) {
                    lv_obj_set_style_bg_opa(bar, LV_OPA_COVER, parts[j]);
                    lv_obj_set_style_radius(bar, LV_RADIUS_CIRCLE, parts[j]);
                    lv_obj_set_style_bg_color(bar, lv_color_hex(j == 2 ? 0xfff9ec : j ? BLUE : 0x424d5c),
                                              parts[j]);
                }
                lv_obj_set_style_pad_all(bar, 5, LV_PART_KNOB);
                lv_obj_set_ext_click_area(bar, 24);
                lv_obj_add_event_cb(bar, volume_dragged, LV_EVENT_VALUE_CHANGED, (void *)(intptr_t)detail);
                lv_obj_add_event_cb(bar, volume_dragged, LV_EVENT_RELEASED, (void *)(intptr_t)detail);
            }
        }
        if (talk_state && EQ(tiles[detail].domain, "camera")) {
            bool open = talk_state == 2;
            lv_obj_t *mic = block(root, 610, 16, 46, 46, open ? PEACH : 0x242b36, 23);
            symbol(mic, 11, 11, 24, open ? BASE : WHITE, "mic");
            lv_obj_set_ext_click_area(mic, 10);
            click(mic, talk_clicked, detail);
            if (open) {
                lv_obj_t *notice = block(root, 668, 16, 214, 46, PEACH, 23);
                center(notice, 0, 12, 214, TR("Microphone on", "Mikrofon an"), BASE, F(18));
            }
        }
        if (clip_failed) {
            lv_obj_t *notice = block(root, 342, 370, 340, 46, BASE, 22);
            center(notice, 0, 12, 340, TR("Video unavailable","Video nicht verfügbar"), PEACH, F(18));
        }
        for (int dir=-1;dir<=1;dir+=2) {
            int k = picture_target(dir);
            if (k >= 0) {
                lv_obj_t *b=block(root,dir<0?16:950,273,56,56,0x172431,28);
                center(b,0,15,56,dir<0?LV_SYMBOL_LEFT:LV_SYMBOL_RIGHT,WHITE,F(20));
                click(b,navigate,k);
            }
        }
        return;
    }
    bool calendar = detail >= 0 && EQ(tiles[detail].domain, "calendar");
    bool detail_menu = detail >= 0 && control_count && (calendar || EQ(tiles[detail].domain, "sensor")) &&
                       !unavailable(&tiles[detail]);
    if (detail_menu) {
        lv_obj_t *button = block(root, 592, 12, 190, 54, 0x203744, 16);
        center(button, 0, 15, 190, calendar ? (detail_actions ? TR("Agenda","Termine") : TR("Add event","Neuer Termin")) :
               detail_actions ? TR("History", "Verlauf") :
               TR("Scripts", "Skripte"), BLUE, F(18));
        click(button, toggle_detail_actions, 0);
    }
    heading(root, 84, 24, detail_menu ? 490 : detail >= 0 ? 705 : 490,
            map_active && detail>=0 ? map_title :
            detail >= 0 && (detail == HEADER_SLOT || EQ(tiles[detail].domain, "sensor")) ? tiles[detail].name : pages[page],
            F(24));
    /* A transparent box without input of its own: taps reach what lies below. */
    if (page_swipe_enabled()) swipe_area(root, 82, 0, 942, 76);
    header_box = block(root, 0, 0, 1024, 76, BASE, 0);
    lv_obj_set_style_bg_opa(header_box, LV_OPA_TRANSP, 0);
    header_view();
    if (assist.enabled && (detail < 0 || page == ALARM_PAGE)) {
        lv_obj_t *voice = block(root, 476, 12, 54, 54, 0x203744, 17);
        symbol(voice, 13, 13, 28, BLUE, "assist");
        click(voice, assist_clicked, 0);
    }
    if (design.enabled && (detail<0 || page==ALARM_PAGE)) {
        lv_obj_t *pencil=block(root,412,12,54,54,0x203744,17);
        center(pencil,0,14,54,LV_SYMBOL_EDIT,BLUE,F(20));
        click(pencil,design_press,-1);
    }
    int n = count(page);
    if (detail < 0 && page == 3 && n > 5) {
        lv_obj_t *b = block(root, 605, 12, 150, 54, 0x203744, 16);
        char position[32];
        snprintf(position, sizeof position, "%d / %d   %s", offset/4+1, (n+2)/4,
                 valid_bank(page, offset+4) ? LV_SYMBOL_RIGHT : LV_SYMBOL_LEFT);
        center(b, 0, 15, 150, position, BLUE, F(18));
        if (page_swipe_enabled()) bind_swipe(b, SWIPE_CONTENT);
        click(b, navigate, -2);
    }

    if (page == ALARM_PAGE && detail != HEADER_SLOT && n > 1) {
        int left = assist.enabled ? 540 : 476, width = 785 - left;
        lv_obj_t *b = block(root, left, 12, width, 54, 0x203744, 16);
        char next[64];
        int idx = detail - first_slot(page);
        snprintf(next, sizeof next, TR("Area %d / %d    Next", "Bereich %d / %d    Weiter"), idx+1,n);
        center(b, 0, 15, width, next, BLUE, F(18));
        if (page_swipe_enabled()) bind_swipe(b, SWIPE_CONTENT);
        click(b, navigate, 100 + first_slot(page) + (idx + 1)%n);
    }
    if (page == VISITOR_PAGE && detail < 0 && visit_total > VISIT_GROUP) {
        char pos[48];
        visit_range_label(pos, sizeof pos, offset, visit_total);
        visit_range = center(root, 580, 27, 200, pos, BLUE, fit(pos, 198, F(18)));
    }
    if (detail < 0 && capacity(page) && n > capacity(page)) {
        int size = capacity(page);
        int start = offset / size, total_banks = (n+size-1)/size;
        char value[24];
        snprintf(value,sizeof value,"%d / %d", start+1, total_banks);
        center(root, 621, 27, 85, value, BLUE, F(18));
        for (int k = 0; k < 2; k++) {
            if (!valid_bank(page,offset+(k?size:-size))) continue;
            lv_obj_t *b = block(root,566+144*k,12,52,52,0x203744,16);
            center(b,0,15,52,k ? LV_SYMBOL_RIGHT : LV_SYMBOL_LEFT,BLUE,F(18));
            if (page_body) bind_swipe(b,SWIPE_CONTENT);
            click(b,navigate,k ? -7 : -6);
        }
    }
    if (!single)
        navigation_bar(root);
    if (page == board && (map_active || (board >= 7 && detail < 0))) {
        lv_obj_t *o = block(page_body ? page_body : root, 18, 78, 988, 424, BASE, 0);
        center(o, 0, 192, 988, board_error ? TR("Cannot display card", "Karte nicht verfügbar") : TR("Loading...", "Laden..."), MUTED, F(20));
        struct picture *p = &pictures[first_slot(page) % 16];
        p->widget = lv_image_create(o);
        lv_obj_set_size(p->widget, 988, 424);
        lv_obj_set_clickable(p->widget, false);
        picture_source(p);
        if (map_active) bind_map(o);
        else { bind_page_target(o); if (board_pages) detail_surface(o); }
        lv_obj_set_clickable(o, true);
        lv_obj_add_event_cb(o, board_touch, LV_EVENT_CLICKED, NULL);
        return;
    }
    if (design.enabled && page>=CUSTOM_FIRST && page<POWER_PAGE && detail<0 &&
        n==1 && EQ(tiles[first_slot(page)].domain,"empty")) {
        lv_obj_t *add=block(page_body?page_body:root,302,194,420,148,0x162638,24);
        center(add,0,34,420,LV_SYMBOL_PLUS,BLUE,F(24));
        center(add,0,80,420,TR("Add card or entity","Karte oder Entität hinzufügen"),WHITE,F(20));
        click(add,design_press,-2);
        return;
    }
    if (page == POWER_PAGE && detail < 0) {
        power_view();
        return;
    }
    if (detail >= 0) {
        if (unavailable(&tiles[detail]))
            wide(detail, 0, true);
        else if ((calendar && (!detail_menu || !detail_actions)) || EQ(tiles[detail].domain,"weather"))
            agenda_view(&tiles[detail]);
        else if (*security.type && (EQ(tiles[detail].domain,"lock") || EQ(tiles[detail].domain,"alarm_control_panel")))
            render_access(&tiles[detail]);
        else if (detail_menu && !detail_actions)
            sensor_detail(detail);
        else if (control_count) {
            if (THERMAL(tiles[detail].domain))
                thermostat(detail);
            else
                wide(detail, 0, true);
            render_controls(&tiles[detail]);
        } else if (THERMAL(tiles[detail].domain)) {
            thermostat(detail);
            struct tile *t = &tiles[detail];
            lv_obj_t *o = card(519, 78, 487, 424, accent(t));
            text(o, 32, 34, 425, EQ(t->domain, "water_heater") ? TR("Hot water", "Warmwasser") : TR("Room details", "Raumdetails"), WHITE, F(24));
            text(o, 32, 108, 425, t->status, accent(t), F(20));
            text(o, 32, 160, 425, t->value, WHITE, F(32));
            text(o, 32, 236, 425, t->extra, MUTED, F(18));
        } else if (EQ(tiles[detail].domain, "sensor"))
            sensor_detail(detail);
        else
            wide(detail, 0, true);
    } else {
        draw_grid(n, single);
        if (scroll) {
            int first = first_slot(page);
            for (int k = 4; k < 8; k++) {
                int position = offset + visit_relative(k);
                if (position >= 0 && position < visit_total)
                    compact(first+k, single ? 40 : 0);
            }
        }
    }
}
/* Only the two recycled cells need rebuilding on a one-row scroll.
 * Use a stable touch surface so a late reply cannot delete a pressed cell. */
static void visit_tap(lv_event_t *e)
{
    (void)e;
    if (waiting || !visit_strip || visit_request >= 0 || !lv_indev_active()) return;
    lv_point_t pt;
    lv_indev_get_point(lv_indev_active(), &pt);
    int x = pt.x - 18, y = pt.y - 78 + visit_y;
    if (x < 0 || x >= 1000 || x%500 >= 488 || y < 0 || y%visit_pitch >= visit_pitch-14) return;
    int pos = 2*(y/visit_pitch) + x/500;
    if (pos < offset || pos >= offset + 4 || pos >= visit_total) return;
    int i = first_slot(page) + pos-offset;
    bool play = EQ(tiles[i].extra, "clip") && abs(x%500-244)<31 &&
                abs(y%visit_pitch-(visit_pitch-14)/2+4)<31;
    open_view(100+i, play);
}

static void visit_window(void)
{
    const int first = first_slot(VISITOR_PAGE);
    lv_obj_t *kept[8] = {0};
    struct picture saved[8] = {0};
    for (int k = 0; k < 8; k++) {
        int i = first + k;
        struct picture *p = &pictures[i%16];
        if (!cards[i]) continue;
        int pos = offset + visit_relative(k);
        bool reuse = false;
        for (int j = 0; j < 8; j++) {
            if (visit_request + visit_relative(j) != pos ||
                memcmp(&tiles[i], &pending[first+j], sizeof tiles[i])) continue;
            kept[j] = cards[i];
            saved[j] = *p;
            reuse = true;
            break;
        }
        if (p->image.data) lv_image_cache_drop(&p->image);
        if (!reuse) {
            lv_obj_delete(cards[i]);
            free((void *)p->image.data);
        }
        *p = (struct picture){0};
        cards[i] = NULL;
    }
    offset = visit_request;
    visit_request = -1;
    for (int k = 0; k < 8; k++) {
        int i = first+k, pos = offset + visit_relative(k);
        tiles[i] = pending[i];
        if (pos < 0 || pos >= visit_total) continue;
        if (kept[k]) {
            cards[i] = kept[k];
            pictures[i%16] = saved[k];
            picture_source(&pictures[i%16]);
        } else compact(i, tab_count == 1 ? 40 : 0);
    }
}

static void render(void)
{
    detail_stop();
    render_content();
    if (outgoing && !brake) {
        brake = block(lv_screen_active(), 0, 0, PAGE_WIDTH, 516, BASE, 0);
        lv_obj_set_style_bg_opa(brake, LV_OPA_TRANSP, 0);
        lv_obj_set_clickable(brake, true);
        lv_obj_add_event_cb(brake, brake_touch, LV_EVENT_PRESSED, NULL);
    }
}

static void sample(int i, const struct tile *t)
{
    if (!EQ(t->domain, "sensor"))
        return;
    char *end;
    double v = strtod(t->raw, &end);
    if (end == t->raw || *end || !isfinite(v) || fabs(v) > 1e18)
        return;
    int n = history[i].count;
    double *p = history[i].data;
    if (n && v == p[n - 1])
        return;
    if (n == 32) {
        memmove(p, p + 1, 31 * sizeof *p);
        n--;
    }
    p[n] = v;
    history[i].count = n + 1;
}
static bool commit(bool snapshot)
{
    /* A delta on a replacement stream must never unlock the previous page. */
    if (offline_layer && !ready) {
        if (!snapshot) return true;
        if (!tab_count) return false;
    }
    /* A healthy session renews the stall guard independently of user input. */
    alarm(12);
    heartbeat = lv_tick_get();
    access_commit();
    if (next_count >= 0) {
        wheel = next_wheel;
        track = next_track;
        controls_page = next_page;
        control_pages = next_pages;
        control_count = next_count;
        memcpy(controls, incoming, control_count * sizeof(*controls));
        next_count = -1;
        dirty = true;
    }
    if (snapshot && visit_reply) {
        visit_reply = false;
        if (visit_request >= 0 && !waiting && visit_strip && page == VISITOR_PAGE && detail < 0)
            visit_window();
        else {
            int first = first_slot(VISITOR_PAGE);
            memcpy(pending+first, tiles+first, 8*sizeof *tiles);
            return true;
        }
        snapshot = false;
    }
    if (snapshot) {
        waiting = false;
        rebuild = dirty = true;
        /* A press that began on the previous view must not act on the new one. */
        for (lv_indev_t *d = lv_indev_get_next(NULL); d; d = lv_indev_get_next(d))
            if (lv_indev_get_state(d) == LV_INDEV_STATE_PRESSED)
                lv_indev_wait_release(d);
    }
    if (memcmp(&top, &next_top, sizeof top)) {
        top = next_top;
        header_changed = true;
    }
    for (int i = 0; i < COUNT; i++) {
        if (!memcmp(&tiles[i], &pending[i], sizeof tiles[i]))
            continue;
        tiles[i] = pending[i];
        if (slot_page(i)==page && PICTURE(tiles[i].domain) && unavailable(&tiles[i]) &&
            (detail<0 || detail==i)) camera_error(i);
        sample(i, &tiles[i]);
        if (page < 0)
            page = slot_page(i);
        if (slot_page(i) == page || i == detail)
            changed[i] = dirty = true;
    }
    if (page < 0 || !count(page) || (count(page) > 8 && page != 3 && board != page && !capacity(page) && detail < 0))
        return false;
    ready = true;
    return true;
}
static bool digits(const char *s, int max)
{
    return *s && strlen(s) <= (size_t)max && strspn(s, "0123456789") == strlen(s);
}
static void degrees(char *s)
{
    for (char *p = s; (p = strstr(p, "deg ")) != NULL; p += 2) {
        memmove(p + 2, p + 4, strlen(p + 4) + 1);
        memcpy(p, "°", 2);
    }
}
static bool parse_tile(char **f,char *s,char *extra_controls,int limit,struct tile *out)
{
    unsigned hidden = 0;
    if (s) {
        size_t length = strlen(s);
        if (length == 10 && s[9] >= '1' && s[9] <= '3') {
            hidden = s[9] - '0';
            s[9] = 0;
        } else if (length != 9) return false;
        if (strspn(s,"0123456789abcdef")!=9 || !strchr("123456789abc",s[0])) return false;
    }
    if (!digits(f[0], 3) || !digits(f[2], 3) || strlen(f[1]) >= 24 ||
        (!EQ(f[8], "-1") && !digits(f[8], 4)))
        return false;
    int i = atoi(f[0]), mask = atoi(f[2]), pos = atoi(f[8]);
    if (i >= limit || mask >= 128 || pos > 1000)
        return false;
    struct tile t = {.mask = mask, .pos = pos, .low = atof(f[9]), .high = atof(f[10])};
    if (!isfinite(t.low) || !isfinite(t.high) || fabs(t.low) > 500 || fabs(t.high) > 500)
        return false;
    if (THERMAL(f[1]) && pos >= 0) {
        char extra;
        if (sscanf(f[10], "%lf:%lf:%lf%c", &t.high, &t.step, &t.target, &extra) != 3 ||
            !isfinite(t.step) || !isfinite(t.target) || t.step < 0.001 ||
            t.high <= t.low || t.target < t.low || t.target > t.high) return false;
    }
    strcpy(t.domain, f[1]);
    strcpy(t.name, f[3]);
    strcpy(t.value, f[4]);
    degrees(t.value);
    strcpy(t.icon, f[5]);
    strcpy(t.status, f[6]);
    if (EQ(t.domain, "weather")) degrees(t.status);
    strcpy(t.extra, f[7]);
    strcpy(t.raw, f[11]);
    strcpy(t.current, f[12]);
    strcpy(t.unit, f[13]);
    degrees(t.unit);
    if (strlen(f[14]) != 6 || strspn(f[14], "0123456789abcdef") != 6)
        return false;
    if (s) {
        t.columns = s[0] <= '9' ? s[0]-'0' : s[0]-'a'+10;
        t.style = strtoul(s+1,NULL,16);
        t.hide_name = hidden & 1;
        t.hide_icon = hidden & 2;
        t.features[0].style=t.style;
        t.features[0].pos=t.pos;
        if (extra_controls && !parse_features(&t,extra_controls)) return false;
        if (((t.style >> 28) & 3) > 2 || (t.style >> 31)) return false;
    }
    t.color = strtol(f[14], NULL, 16);
    *out=t;
    return true;
}

static bool applying_layout;

static void reset_layout(void)
{
    detail_stop();
    ready=false;
    visit_reply=false;
    stop_visits();
    cancel_tap();
    camera_reset();
    reset_access();
    memset(&security,0,sizeof security);
    memset(&incoming_access,0,sizeof incoming_access);
    access_pending=false;
    tab_count=first_tab=offset=visit_total=control_count=0;
    bar_page=-1;
    bar_moved=false;
    room=CLIMATE_BASE;
    next_count=detail=board=board_camera=page=-1;
    board_pages=map_active=board_error=detail_actions=false;
    board_serial=0;
    memset(grid_cols,0,sizeof grid_cols);
    memset(grid_rows,0,sizeof grid_rows);
    memset(tiles,0,sizeof tiles);
    memset(pending,0,sizeof pending);
    memset(plots,0,sizeof plots);
    memset(history,0,sizeof history);
    memset(alternate,0,sizeof alternate);
}

static bool apply_design(void)
{
    if (!design.enabled || !design.layer || !design.pending || !ready || applying_layout) return false;
    applying_layout=true;
    reset_layout();
    return true;
}

static bool line(char *s)
{
    /* The pages whose condition currently holds, in tab order. */
    if (!strncmp(s,"TABS ",5)) {
        int order[PAGE_COUNT], n=0;
        bool used[PAGE_COUNT]={false};
        for (const char *p=s+5; *p; ++p) {
            int id=page_id(*p);
            if (id<0 || id>=PAGE_COUNT || used[id] || !counts[id]) return false;
            order[n++]=id;
            used[id]=true;
        }
        if (!n) return false;
        if (n!=tab_count || memcmp(tabs,order,n*sizeof *tabs)) {
            memcpy(tabs,order,n*sizeof *tabs);
            tab_count=n;
            first_tab=0;
            for (int j=0;j<n;j++) if (page==tabs[j]) show_tab(j);
            dirty=rebuild=true;
        }
        return true;
    }
    if (!strncmp(s,"JUMP ",5)) {
        char *to=s+5, *from=strsep(&to," ");
        if (!digits(from,2) || !to || !digits(to,2)) return false;
        if (!ready || waiting || applying_layout || design.layer ||
            detail >= 0 || page != atoi(from)) return true;
        for (int j=0; j<tab_count; j++) {
            if (tabs[j]!=atoi(to)) continue;
            show_tab(j);
            navigate_to(tabs[j]);
            break;
        }
        return true;
    }
    if (EQ(s,"DESIGN SAVED")) return apply_design();
    if (!strncmp(s,"APPLY ",6)) {
        char *bank=s+6, *name=strsep(&bank," ");
        if (!applying_layout || !digits(name,2) || (bank && !digits(bank,2))) return false;
        int target=atoi(name);
        for (int j=0;j<tab_count;j++) {
            if (tabs[j]!=target) continue;
            if (bank && (!valid_bank(target,atoi(bank)) || atoi(bank)>=counts[target] ||
                         (!capacity(target)))) return false;
            offset=bank?atoi(bank):0;
            show_tab(j);
            page=target;
            detail=page==ALARM_PAGE?first_slot(page):-1;
            return true;
        }
        return false;
    }
    if (!strncmp(s, "ASSIST ", 7)) return assist_line(s + 7);
    if (!strncmp(s, "SAID ", 5)) return said_line(s + 5);
    if (!strncmp(s,"DESIGN ",7)) return design_line(s+7);
    if (!strncmp(s, "START ", 6)) {
        if (ready || !digits(s+6,2) || atoi(s+6) != ALARM_PAGE) return false;
        for (int j=0; j<tab_count; j++) {
            if (tabs[j]!=ALARM_PAGE) continue;
            show_tab(j);
            page=ALARM_PAGE;
            detail=first_slot(page);
            return true;
        }
        return false;
    }
    if (!strncmp(s, "EXTRA ",6)) {
        if (!s[6] || strlen(s+6)>48) return false;
        strcpy(extra_action, s+6);
        dirty=true;
        return true;
    }
    if (!strncmp(s, "GRID ", 5)) {
        int p, cols, rows;
        char extra;
        if (ready || sscanf(s+5,"%2d %1d %1d%c",&p,&cols,&rows,&extra)!=3 ||
            p<0 || (p==3 || p==ALARM_PAGE) || p>=POWER_PAGE || !counts[p] || cols<1 || cols>4 ||
            rows<1 || rows>4 || capacity(p)) return false;
        grid_cols[p]=cols;
        grid_rows[p]=rows;
        return true;
    }
    if (EQ(s,"BOARD_PAGES") || EQ(s,"BOARD_SINGLE")) {
        if (board==page && board>=CUSTOM_FIRST && !map_active)
            board_pages=EQ(s,"BOARD_PAGES");
        return true;
    }
    if (EQ(s, "BOARD_ERROR")) {
        if (board >= 0 && page == board && !waiting) board_failed();
        return true;
    }
    if (!strncmp(s, "MAP ", 4)) {
        char *title=s+4, *target=strsep(&title,"\t");
        if (!digits(target,2) || atoi(target)!=page || page<0 || page>=POWER_PAGE ||
            !title || strlen(title)>=sizeof map_title ||
            (detail<0 ? page<CUSTOM_FIRST : slot_page(detail)!=page)) return false;
        strcpy(map_title,title);
        board=page;
        map_active=true;
        return true;
    }
    if (!strncmp(s, "BOARD ", 6)) {
        if (!digits(s+6, 2) || atoi(s+6) != page || page < 7 ||
            page >= POWER_PAGE || detail >= 0) return false;
        board = page;
        return true;
    }
    if (!strncmp(s, "OPEN ", 5)) {
        char *row = s + 5;
        char *id = strsep(&row, " ");
        if (!digits(id, 3) || !row || (!EQ(row, "CAM") && !EQ(row, "ROW"))) return false;
        int target = atoi(id);
        if (!waiting && board == page && board >= 7 && slot_page(target) == page && target-first_slot(page) < count(page)) {
            navigate_to(100 + target);
            if (EQ(row, "CAM")) board_camera = target;
        }
        return true;
    }
    if (EQ(s, "VISIT_ROW")) {
        visit_reply = true;
        return true;
    }
    if (!strncmp(s, "VISITS ", 7)) {
        if (page != VISITOR_PAGE || !digits(s + 7, 4)) return false;
        visit_total = atoi(s + 7);
        return true;
    }
    if (EQ(s, ".") || EQ(s, "+"))
        return commit(EQ(s, "+"));
    if (!strncmp(s, "CLIP_END ", 9)) {
        int index, success;
        char extra;
        if (sscanf(s + 9, "%3d %1d%c", &index, &success, &extra) != 2 || success > 1)
            return false;
        if (!waiting && playing_visit && detail == index) {
            navigate_to(100 + index);
            clip_failed = !success;
        }
        return true;
    }
    if (!strncmp(s, "SOUND ", 6)) {
        int index, state, level;
        char extra;
        if (sscanf(s + 6, "%3d %1d %3d%c", &index, &state, &level, &extra) != 3 || index < 0 ||
            index >= COUNT || state < 0 || state > 1 || level < 0 || level > 100)
            return false;
        if (detail == index && video_detail() &&
            (sound_state != state + 1 || sound_level != level)) {
            if (!sound_state && !video.fullscreen) {
                volume_open = true;
                volume_touched = lv_tick_get();
            }
            sound_state = state + 1;
            sound_level = level;
            dirty = rebuild = true;
        }
        return true;
    }
    if (!strncmp(s, "TALK ", 5)) {
        int index, state;
        char extra;
        if (sscanf(s + 5, "%3d %1d%c", &index, &state, &extra) != 2 || index < 0 ||
            index >= COUNT || state < 0 || state > 2)
            return false;
        if (detail == index && EQ(tiles[index].domain, "camera") && talk_state != state) {
            talk_state = state;
            dirty = rebuild = true;
        }
        return true;
    }
    if (!strncmp(s, "CAMERA_END ", 11)) {
        int index;
        char extra;
        if (sscanf(s + 11, "%3d%c", &index, &extra) != 1 || index < 0 || index >= COUNT)
            return false;
        if (detail == index && EQ(tiles[index].domain, "camera"))
            navigate_to(-1);
        return true;
    }
    if (*s == '%') return camera_line(s);
    if (*s == '>' || *s == '=' || *s == '$')
        return extras_line(s);
    if (*s == '&' || *s == ':')
        return access_line(s);
    if (*s == '?')
        return control_line(s + 1);
    if (!strncmp(s, "SHOW ", 5)) {
        char *bank=s+5,*target=strsep(&bank," ");
        if (!digits(target,2) || (bank && !digits(bank,2))) return false;
        if (neighbor && neighbor_page==atoi(target) && neighbor_bank==(bank?atoi(bank):-1))
            draw_neighbor();
        return true;
    }
    bool peek = !strncmp(s, "PEEK ", 5);
    if (peek) s += 5;
    char *f[15];
    if (*s == '!' || *s == '~')
        return layout_line(s);
    if (*s == '#')
        return chart_line(s+1);
    int n = *s == '@' ? 4 : 15;
    for (int j = 0; j < n; j++) {
        f[j] = strsep(&s, "\t");
        if (!f[j] || !*f[j] || strlen(f[j]) > 48)
            return false;
    }
    char *extra_controls = s ? s : NULL;
    if (extra_controls) s = strsep(&extra_controls, "\t");
    if (s && n != 15)
        return false;
    if (n == 4) {
        if (!EQ(f[0], "@") || strlen(f[1]) >= 8 || strlen(f[2]) >= 20)
            return false;
        strcpy(next_top.clock, f[1]);
        strcpy(next_top.icon, f[2]);
        strcpy(next_top.value, f[3]);
        return true;
    }
    struct tile t;
    if (!parse_tile(f,s,extra_controls,COUNT,&t)) return false;
    int i=atoi(f[0]);
    if (!peek) pending[i] = t;
    else if (neighbor && slot_page(i)==neighbor_page) peek_tiles[i-first_slot(neighbor_page)]=t;
    return true;
}
static void refresh_view(void)
{
    if (applying_layout && ready && rebuild) {
        applying_layout=false;
        design_line("END");
        render();
        if (puts("APPLIED")<0 || fflush(stdout)) finish(8);
        return;
    }
    if (turn.timeout && turn.kind==SWIPE_LIST && board_serial!=turn.target) detail_stop();
    if (design.redraw) { detail_stop(); design_draw(); }
    if (design.layer) return;
    /* Leave a custom page whose condition no longer holds. */
    if (ready && !waiting && page>=CUSTOM_FIRST && page<POWER_PAGE && tab_count) {
        bool visible=false;
        for (int j=0;j<tab_count;j++) if (tabs[j]==page) visible=true;
        if (!visible) {
            navigate_to(tabs[0]);
            return;
        }
    }
    /* Replacing a pressed tile deletes the owner of the pending single tap. */
    if (dirty && (rebuild || !tap.timer || !changed[tap.slot])) render();
    /* The header and the power meters change in place. Views without them
     * pick up the latest values when they are drawn again. */
    if (header_changed && header_box) header_view();
    if (power_changed && power_box) { detail_stop(); power_view(); }
    header_changed = power_changed = false;
}
static bool touching(void)
{
    for (lv_indev_t *d = lv_indev_get_next(NULL); d; d = lv_indev_get_next(d))
        if (lv_indev_get_state(d) == LV_INDEV_STATE_PRESSED)
            return true;
    return false;
}
bool live_start(bool local_alpha)
{
    decoder = local_alpha ? &local_video : &legacy_video;
    select_theme(getenv("C300X_PANEL_THEME"));
    signal(SIGCHLD, SIG_DFL);
    heartbeat = lv_tick_get();
    return fcntl(0, F_SETFL, O_NONBLOCK) == 0;
}
static lv_obj_t *shade;

static bool idle_expired(uint32_t elapsed, bool pressed)
{
    if (!idle_ms || assist.state || pressed || elapsed < idle_ms - 5000) {
        /* Keep the wake tap off the controls underneath until release. */
        if (shade && !pressed) {
            lv_obj_delete(shade);
            shade = NULL;
        }
        return false;
    }
    if (elapsed >= idle_ms) return true;
    if (!shade) {
        shade = block(lv_layer_sys(), 0, 0, 1024, 600, 0, 0);
        lv_obj_set_style_bg_opa(shade, LV_OPA_60, 0);
        lv_obj_set_clickable(shade, true);
        lv_obj_set_gesture_bubble(shade, false);
    }
    return false;
}

static void leave_offline(lv_event_t *event)
{
    (void)event;
    finish(-1);
}

void live_disconnect(void)
{
    bool private_view = detail >= 0 || *edit_key || design.layer || applying_layout;
    disconnected = waiting = true;
    result = 0;
    detail_stop();
    cancel_tap();
    stop_slide();
    slide_from = 0;
    stop_visits();
    for (lv_indev_t *d = lv_indev_get_next(NULL); d; d = lv_indev_get_next(d)) {
        lv_indev_reset(d, NULL);
        lv_indev_wait_release(d);
    }
    free(payload.data);
    memset(&payload, 0, sizeof payload);
    used = 0;
    if (design.enabled) design_line("END");
    design.enabled = applying_layout = false;
    assist.state = 0;
    assist.changed = true;
    assist_tick();
    memset(&assist, 0, sizeof assist);
    *notice = 0;
    banner_changed = true;
    notice_tick();
    reset_layout();
    memset(counts, 0, sizeof counts);
    memset(pages + CUSTOM_FIRST, 0, sizeof pages - sizeof *pages * CUSTOM_FIRST);
    memset(symbols + CUSTOM_FIRST, 0, sizeof symbols - sizeof *symbols * CUSTOM_FIRST);
    board_serial = controls_page = control_pages = 0;
    wheel = next_wheel = (struct light_color){0};
    access_redraw = false;
    energy_day_changed = energy_empty = false;
    energy_mode = hidden_curves = flow_room = flow_count = 0;
    energy_mask = 1;
    profile_loaded = gauges_loaded = hourly_view = false;
    playing_visit = clip_failed = return_actions = false;
    return_detail = volume_sent = -1;
    *extra_action = *edit_key = 0;
    memset(edit_value, 0, sizeof edit_value);
    memset(&editor, 0, sizeof editor);
    entries = agenda_page = agenda_pages = forecast_mask = forecast_period = 0;
    memset(power, 0, sizeof power);
    memset(&top, 0, sizeof top);
    next_top = top;
    memset(&track, 0, sizeof track);
    next_track = track;
    if (offline_layer) return;
    offline_layer = block(lv_layer_top(), 0, 0, 1024, 600, BASE, 0);
    lv_obj_set_clickable(offline_layer, true);
    if (!private_view) lv_obj_set_style_bg_opa(offline_layer, LV_OPA_50, 0);
    lv_obj_t *bar = block(offline_layer, 0, 0, 1024, 80, BASE, 0);
    lv_obj_t *back = block(bar, 16, 10, 142, 60, 0x354551, 16);
    text(back, 16, 17, 114, TR("< Back", "< Zurück"), WHITE, F(20));
    lv_obj_set_clickable(back, true);
    lv_obj_add_event_cb(back, leave_offline, LV_EVENT_CLICKED, NULL);
    text(bar, 186, 26, 820, TR("Offline - reconnecting to Home Assistant...",
                             "Offline - verbinde mit Home Assistant..."), GOLD, F(24));
}

void live_reconnect(void)
{
    disconnected = false;
    heartbeat = lv_tick_get();
}

bool live_step(void)
{
    if (result) return false;
    if (offline_layer) {
        alarm(12);
        if (idle_expired(lv_display_get_inactive_time(NULL), touching())) return (result=5),false;
        if (disconnected) return true;
    }
    char bytes[32768];
    camera_tick();
    for (int batch=0;batch<16;batch++) {
        ssize_t n=read(0,bytes,sizeof bytes);
        if (n<0 && (errno==EAGAIN || errno==EINTR)) break;
        if (n<=0) return (result=8),false;
        for (size_t i=0;i<(size_t)n;) {
            if (payload.size) {
                size_t len=LV_MIN((size_t)n-i,payload.size-payload.received);
                memcpy(payload.data+payload.received,bytes+i,len);
                payload.received+=len;
                i+=len;
                if (payload.received==payload.size) {
                    camera_packet();
                    free(payload.data);
                    payload.data=NULL;
                    payload.size=0;
                }
                continue;
            }
            char byte=bytes[i++];
            if (byte=='\n') {
                buffer[used]=0;
                used=0;
                if (EQ(buffer, "STOP")) return (result=-1),false;
                if (!line(buffer)) return (result=6),false;
            } else if (!byte || used>=sizeof(buffer)-1) return (result=6),false;
            else buffer[used++]=byte;
        }
    }
    map_tick();
    camera_tick();
    if (!offline_layer) {
        access_tick();
        assist_tick();
        notice_tick();
        if (!touching()) volume_tick();
        if (!design.layer && !design.pending && !dirty) visit_fetch();
    }
    if (ready && !waiting && !touching()) {
        refresh_view();
        if (offline_layer && !dirty) {
            lv_obj_delete(offline_layer);
            offline_layer = NULL;
        }
        playback_tick();
    }
    if (result)
        return false;
    if (lv_tick_elaps(heartbeat) >= 8000)
        result = 7;
    else if (idle_expired(lv_display_get_inactive_time(NULL), touching()))
        result = 5;
    return result == 0;
}

bool live_loaded(void) { return ready && !dirty && !waiting && !offline_layer; }
