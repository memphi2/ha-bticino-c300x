#include "lvgl.h"
#include "view.h"
#include <stdio.h>
#include <stdint.h>

#define FONT(n) (&lv_font_montserrat_##n)
#define WHITE 0xf6f7fa
#define MUTED 0xb2bfd1
#define BLUE 0x92dfff
#define GOLD 0xffd17c
#define PEACH 0xffa77e
#define GREEN 0x78dfb2
#define BASE 0x1c232e

struct light {
    const char *name, *tone, *symbol;
    int accent, brightness, saved;
    lv_obj_t *slider, *value, *toggle;
};
static struct light lights[] = {
    {"Dining table", "Warm white", LV_SYMBOL_POWER, GOLD, 75, 75, NULL, NULL, NULL},
    {"Living room", "Evening", LV_SYMBOL_HOME, PEACH, 42, 42, NULL, NULL, NULL},
    {"Kitchen", "Neutral white", LV_SYMBOL_POWER, BLUE, 90, 90, NULL, NULL, NULL},
    {"Garden lights", "Outdoor", LV_SYMBOL_POWER, GREEN, 0, 60, NULL, NULL, NULL}};
struct room {
    const char *name;
    int current, target;
};
static struct room rooms[] = {{"Living room", 43, 44},
                              {"Bathroom", 46, 48},
                              {"Bedroom", 37, 36},
                              {"Kitchen", 42, 42},
                              {"Dining room", 41, 44}};
static enum page active;
static int selected;
static bool closed;
static lv_obj_t *target, *dial, *state;

static lv_obj_t *box(lv_obj_t *p, int x, int y, int w, int h, int bg, int radius)
{
    lv_obj_t *o = lv_obj_create(p);
    lv_obj_remove_style_all(o);
    lv_obj_set_scrollable(o, false);
    lv_obj_set_clickable(o, false);
    lv_obj_set_size(o, w, h);
    lv_obj_set_pos(o, x, y);
    lv_obj_set_style_bg_opa(o, LV_OPA_COVER, 0);
    lv_obj_set_style_bg_color(o, lv_color_hex(bg), 0);
    lv_obj_set_style_radius(o, radius, 0);
    return o;
}

static lv_obj_t *label(lv_obj_t *p, int x, int y, const lv_font_t *font, int color, const char *s)
{
    lv_obj_t *l = lv_label_create(p);
    lv_obj_set_style_text_font(l, font, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(color), 0);
    lv_label_set_text(l, s);
    lv_obj_set_pos(l, x, y);
    return l;
}

static void click(lv_obj_t *o, lv_event_cb_t fn, int arg)
{
    lv_obj_set_clickable(o, true);
    lv_obj_add_event_cb(o, fn, LV_EVENT_CLICKED, (void *)(intptr_t)arg);
    lv_obj_set_style_bg_opa(o, LV_OPA_70, LV_STATE_PRESSED);
}

static int argument(lv_event_t *e) { return (int)(intptr_t)lv_event_get_user_data(e); }
static void navigate(lv_event_t *e) { panel_show(argument(e)); }
static void back(lv_event_t *e)
{
    (void)e;
    if (active == FAVORITES)
        closed = true;
    else
        panel_show(FAVORITES);
}
bool panel_closed(void) { return closed; }

static lv_obj_t *card(int x, int y, int w, int h, int accent)
{
    lv_obj_t *o = box(lv_screen_active(), x, y, w, h, BASE, 22);
    lv_obj_set_style_bg_grad_dir(o, LV_GRAD_DIR_VER, 0);
    lv_obj_set_style_bg_grad_color(o, lv_color_hex(BASE), 0);
    lv_obj_set_style_bg_color(o, lv_color_mix(lv_color_hex(accent), lv_color_hex(BASE), 25), 0);
    return o;
}

static void favorites(void)
{
    const char *names[] = {"Dining table",  "Shades",  "Living room", "Garage",
                           "Garden lights", "Kitchen", "Power usage", "Alarm system"};
    const char *icons[] = {LV_SYMBOL_POWER, LV_SYMBOL_BARS,  LV_SYMBOL_HOME,   LV_SYMBOL_HOME,
                           LV_SYMBOL_POWER, LV_SYMBOL_AUDIO, LV_SYMBOL_CHARGE, LV_SYMBOL_EYE_OPEN};
    const int accents[] = {GOLD, BLUE, PEACH, MUTED, GREEN, 0xc9afff, GREEN, GREEN};
    const char *values[] = {"", "40% open", "", "Closed", "", "Jazz radio", "0.84 kW", "Disarmed"};
    for (int i = 0; i < 8; i++) {
        int c = accents[i];
        struct light *l = i == 0 ? &lights[0] : i == 4 ? &lights[3] : NULL;
        if (l && !l->brightness)
            c = MUTED;
        lv_obj_t *o = card(24 + 248 * (i % 4), 78 + 219 * (i / 4), 232, 205, c);
        label(o, 22, 22, FONT(32), c, icons[i]);
        label(o, 22, 78, FONT(20), WHITE, names[i]);
        lv_obj_t *v = label(o, 22, 114, FONT(18), MUTED, values[i]);
        if (l) {
            if (l->brightness)
                lv_label_set_text_fmt(v, "%d%%", l->brightness);
            else
                lv_label_set_text(v, "Off");
            box(o, 22, 174, 188, 7, 0x394252, 4);
            if (l->brightness)
                box(o, 22, 174, 188 * l->brightness / 100, 7, c, 4);
            click(o, navigate, LIGHTS);
        }
        if (i == 2) {
            lv_label_set_text_fmt(v, "%d.%d °C", rooms[0].current / 2, rooms[0].current % 2 * 5);
            lv_label_set_text_fmt(label(o, 22, 157, FONT(16), c, ""), "Target %d.%d °C",
                                  rooms[0].target / 2, rooms[0].target % 2 * 5);
            click(o, navigate, CLIMATE);
        }
        if (l || i == 2)
            label(o, 190, 26, FONT(20), MUTED, LV_SYMBOL_RIGHT);
    }
}

static void update_light(struct light *l)
{
    if (l->brightness)
        l->saved = l->brightness;
    lv_label_set_text_fmt(l->value, "%d%%", l->brightness);
    lv_slider_set_value(l->slider, l->brightness, LV_ANIM_OFF);
    lv_obj_set_checked(l->toggle, l->brightness > 0);
}

static void light_change(lv_event_t *e)
{
    struct light *l = lv_event_get_user_data(e);
    l->brightness = lv_event_get_target(e) == l->slider             ? lv_slider_get_value(l->slider)
                    : lv_obj_has_state(l->toggle, LV_STATE_CHECKED) ? l->saved
                                                                    : 0;
    update_light(l);
}

static void lighting(void)
{
    for (int i = 0; i < 4; i++) {
        struct light *l = &lights[i];
        lv_obj_t *o = card(24 + 495 * (i % 2), 78 + 219 * (i / 2), 481, 205, l->accent);
        label(o, 24, 24, FONT(24), l->accent, l->symbol);
        label(o, 68, 25, FONT(20), WHITE, l->name);
        l->value = label(o, 25, 90, FONT(32), WHITE, "");
        label(o, 285, 101, FONT(18), MUTED, l->tone);
        l->toggle = lv_switch_create(o);
        lv_obj_set_pos(l->toggle, 395, 19);
        lv_obj_set_size(l->toggle, 62, 36);
        l->slider = lv_slider_create(o);
        lv_obj_set_pos(l->slider, 33, 157);
        lv_obj_set_size(l->slider, 415, 14);
        lv_slider_set_range(l->slider, 0, 100);
        for (int j = 0; j < 2; j++) {
            lv_obj_t *w = j ? l->slider : l->toggle;
            const int parts[] = {LV_PART_MAIN, LV_PART_INDICATOR, LV_PART_KNOB};
            for (int k = 0; k < 3; k++) {
                lv_obj_set_style_bg_opa(w, LV_OPA_COVER, parts[k]);
                lv_obj_set_style_radius(w, LV_RADIUS_CIRCLE, parts[k]);
                lv_obj_set_style_bg_color(w,
                                          lv_color_hex(k == 2   ? WHITE
                                                       : k == 1 ? l->accent
                                                                : 0x424d5c),
                                          parts[k]);
            }
            if (!j)
                lv_obj_set_style_bg_color(w, lv_color_hex(0x424d5c), LV_PART_INDICATOR);
            if (!j)
                lv_obj_set_style_bg_color(w, lv_color_hex(l->accent),
                                          LV_PART_INDICATOR | LV_STATE_CHECKED);
            lv_obj_set_style_pad_all(w, j ? 7 : -4, LV_PART_KNOB);
            lv_obj_set_ext_click_area(w, 15);
            lv_obj_add_event_cb(w, light_change, LV_EVENT_VALUE_CHANGED, l);
        }
        update_light(l);
    }
}

static void update_room(void)
{
    struct room r = rooms[selected];
    lv_label_set_text_fmt(target, "%d.%d°", r.target / 2, r.target % 2 * 5);
    lv_label_set_text(state, r.current < r.target ? "Heating" : "Idle");
    lv_arc_set_value(dial, r.target);
}

static void adjust(lv_event_t *e)
{
    int v = rooms[selected].target + argument(e);
    if (v >= 32 && v <= 56)
        rooms[selected].target = v;
    update_room();
}

static void select_room(lv_event_t *e)
{
    selected = argument(e);
    panel_show(CLIMATE);
}

static void climate(void)
{
    lv_obj_t *o = card(24, 78, 481, 424, PEACH);
    label(o, 24, 24, FONT(24), WHITE, rooms[selected].name);
    state = label(o, 355, 26, FONT(18), PEACH, "");
    dial = lv_arc_create(o);
    lv_obj_set_size(dial, 298, 298);
    lv_obj_set_pos(dial, 91, 62);
    lv_obj_set_clickable(dial, false);
    lv_arc_set_range(dial, 32, 56);
    lv_arc_set_bg_angles(dial, 135, 45);
    lv_obj_set_style_arc_width(dial, 12, LV_PART_MAIN);
    lv_obj_set_style_arc_width(dial, 12, LV_PART_INDICATOR);
    lv_obj_set_style_arc_color(dial, lv_color_hex(0x454954), LV_PART_MAIN);
    lv_obj_set_style_arc_color(dial, lv_color_hex(PEACH), LV_PART_INDICATOR);
    lv_obj_t *caption = label(dial, 0, 0, FONT(16), MUTED, "Set temperature");
    lv_obj_align(caption, LV_ALIGN_CENTER, 0, -49);
    target = label(dial, 0, 0, FONT(48), WHITE, "");
    lv_obj_center(target);
    struct room r = rooms[selected];
    lv_obj_t *current = label(dial, 0, 0, FONT(18), PEACH, "");
    lv_label_set_text_fmt(current, "Current %d.%d °C", r.current / 2, r.current % 2 * 5);
    lv_obj_align(current, LV_ALIGN_CENTER, 0, 50);
    for (int i = 0; i < 2; i++) {
        lv_obj_t *b = box(o, 25 + 367 * i, 334, 64, 64, 0x394252, 32);
        lv_obj_center(label(b, 0, 0, FONT(24), WHITE, i ? LV_SYMBOL_PLUS : LV_SYMBOL_MINUS));
        click(b, adjust, i ? 1 : -1);
    }
    update_room();
    for (int i = 0, j = 0; i < 5; i++) {
        if (i == selected)
            continue;
        r = rooms[i];
        lv_obj_t *row = card(519, 78 + 109 * j++, 481, 96, r.current < r.target ? PEACH : BLUE);
        label(row, 24, 17, FONT(20), WHITE, r.name);
        lv_label_set_text_fmt(label(row, 24, 52, FONT(16), MUTED, ""), "Target %d.%d °C",
                              r.target / 2, r.target % 2 * 5);
        lv_label_set_text_fmt(label(row, 335, 32, FONT(24), WHITE, ""), "%d.%d°", r.current / 2,
                              r.current % 2 * 5);
        label(row, 439, 36, FONT(18), MUTED, LV_SYMBOL_RIGHT);
        click(row, select_room, i);
    }
}

void panel_show(enum page page)
{
    active = page;
    lv_obj_t *root = lv_screen_active();
    lv_obj_clean(root);
    lv_obj_set_scrollable(root, false);
    lv_obj_set_style_bg_color(root, lv_color_hex(0x0e1219), 0);
    lv_obj_set_style_bg_opa(root, LV_OPA_COVER, 0);
    lv_obj_t *b = box(root, 24, 13, 52, 52, 0x242b36, 26);
    lv_obj_center(label(b, 0, 0, FONT(24), WHITE, LV_SYMBOL_LEFT));
    click(b, back, 0);
    const char *titles[] = {"Favorites", "Lighting", "Climate"};
    label(root, 94, 23, FONT(24), WHITE, titles[page]);
    label(root, 815, 26, FONT(20), MUTED, "Demo   18:42");
    if (page == FAVORITES)
        favorites();
    else if (page == LIGHTS)
        lighting();
    else
        climate();
    box(root, 0, 516, 1024, 84, 0x131821, 0);
    for (int i = 0; i < DEMO_PAGES; i++) {
        b = box(root, 24 + 330 * i, 530, 316, 56, i == (int)page ? 0x213746 : 0x131821, 18);
        lv_obj_center(label(b, 0, 0, FONT(20), i == (int)page ? BLUE : MUTED, titles[i]));
        click(b, navigate, i);
    }
}

static lv_indev_data_t sample;
static void read_touch(lv_indev_t *dev, lv_indev_data_t *data)
{
    (void)dev;
    data->point = sample.point;
    data->state = sample.state;
}

static void tap(lv_indev_t *dev, int x, int y)
{
    lv_obj_update_layout(lv_screen_active());
    sample.point = (lv_point_t){x, y};
    sample.state = LV_INDEV_STATE_PRESSED;
    lv_indev_read(dev);
    lv_tick_inc(40);
    sample.state = LV_INDEV_STATE_RELEASED;
    lv_indev_read(dev);
    lv_tick_inc(100);
}

int panel_test(void)
{
    lv_indev_t *dev = lv_indev_create();
    lv_indev_set_type(dev, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(dev, read_touch);
    panel_show(FAVORITES);
    tap(dev, 110, 190);
    if (active != LIGHTS)
        return 10;
    tap(dev, 450, 114);
    if (lights[0].brightness != 0)
        return 11;
    tap(dev, 450, 114);
    if (lights[0].brightness != 75)
        return 12;
    tap(dev, 260, 242);
    if (lights[0].brightness < 47 || lights[0].brightness > 52)
        return 13;
    tap(dev, 840, 560);
    if (active != CLIMATE)
        return 14;
    tap(dev, 790, 114);
    if (selected != 1)
        return 15;
    for (int i = 0; i < 30; i++)
        tap(dev, 450, 440);
    if (rooms[1].target != 56)
        return 16;
    for (int i = 0; i < 30; i++)
        tap(dev, 80, 440);
    if (rooms[1].target != 32 || rooms[0].target != 44)
        return 17;
    tap(dev, 54, 38);
    if (active != FAVORITES || closed)
        return 18;
    tap(dev, 54, 38);
    lv_indev_delete(dev);
    return closed ? 0 : 19;
}
