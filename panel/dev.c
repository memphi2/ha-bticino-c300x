/* The development build: demo window, screenshots and self-tests. It
 * compiles the live window code into the same unit so the tests reach it. */
#include "live.c"
#include "scale.h"
#include "view.h"

#define WIDTH 1024
#define HEIGHT 600

static bool has_label(lv_obj_t *parent, const char *text)
{
    if (lv_obj_check_type(parent, &lv_label_class) && EQ(lv_label_get_text(parent), text))
        return true;
    for (uint32_t i = 0; i < lv_obj_get_child_count(parent); i++)
        if (has_label(lv_obj_get_child(parent, i), text)) return true;
    return false;
}

/* A map picture that arrives after Back is dropped, not a protocol error. */
static bool late_map_test(void)
{
    bool saved_map = map_active;
    int saved_board = board;
    map_active = false;
    board = -1;
    char line[] = "%000 B 988 424 1 4";
    bool ok = camera_line(line) && payload.data && payload.size == 4;
    if (ok) {
        memset(payload.data, 0, 4);
        camera_packet();
    }
    free(payload.data);
    memset(&payload, 0, sizeof payload);
    map_active = saved_map;
    board = saved_board;
    return ok;
}

static bool idle_test(void)
{
    uint32_t limit = idle_ms;
    if (idle_expired(limit - 5001, false) || shade ||
        idle_expired(limit - 5000, false) || !shade ||
        !lv_obj_is_clickable(shade) ||
        idle_expired(limit, true) || !shade ||
        idle_expired(0, false) || shade ||
        !idle_expired(limit, false)) return false;
    idle_ms = 0;
    bool ok = !idle_expired(limit, false) && !shade;
    idle_ms = limit;
    return ok;
}

static bool theme_test(void)
{
    const char *names[] = {"home", "infinite", "iron", "maze", "rain", "security", "wave"};
    for (size_t i = 0; i < sizeof(names)/sizeof(names[0]); ++i) {
        select_theme(names[i]);
        if (!EQ(palette->name, names[i]) || palette->selected == palette->bar) return false;
    }
    select_theme("unknown");
    return palette == themes;
}

/* "Paket für Zimmer" in a message showed "fu r": every size had the same
 * small umlauts, 14 pixels wide whatever the text, with the dots apart from
 * the letter. Now an umlaut is its letter of the same size with the dots
 * above it, as wide as the letter; ß is as tall as an l and as wide as a u. */
static bool umlaut_size_test(const lv_font_t *const *fonts, size_t count)
{
    static const uint32_t pairs[][2] = {{0xc4,'A'},{0xd6,'O'},{0xdc,'U'},{0xe4,'a'},{0xf6,'o'},{0xfc,'u'}};
    static uint8_t with[64 * 64], without[64 * 64];
    for (size_t f = 0; f < count; f++) {
        const lv_font_t *font = fonts[f];
        int ascent = font->line_height - font->base_line;
        lv_font_glyph_dsc_t mark, plain, l;
        for (size_t p = 0; p < sizeof pairs / sizeof *pairs; p++) {
            if (!lv_font_get_glyph_dsc(font, &mark, pairs[p][0], 0) ||
                !lv_font_get_glyph_dsc(font, &plain, pairs[p][1], 0) ||
                mark.adv_w != plain.adv_w || mark.box_w != plain.box_w || mark.ofs_x != plain.ofs_x ||
                mark.ofs_y != plain.ofs_y || mark.box_h <= plain.box_h ||
                mark.ofs_y + mark.box_h > ascent)
                return false;
            uint32_t stride = lv_draw_buf_width_to_stride(mark.box_w, LV_COLOR_FORMAT_A8);
            lv_draw_buf_t a, b;
            if (lv_draw_buf_init(&a, mark.box_w, mark.box_h, LV_COLOR_FORMAT_A8, stride, with, sizeof with) != LV_RESULT_OK ||
                lv_draw_buf_init(&b, plain.box_w, plain.box_h, LV_COLOR_FORMAT_A8, stride, without, sizeof without) != LV_RESULT_OK ||
                !lv_font_get_glyph_bitmap(&mark, &a) || !lv_font_get_glyph_bitmap(&plain, &b))
                return false;
            int extra = mark.box_h - plain.box_h, ink = 0;
            for (int row = 0; row < plain.box_h; row++)
                if (memcmp(with + (extra + row) * stride, without + row * stride, plain.box_w)) return false;
            for (int row = 0; row < extra; row++)
                for (int col = 0; col < mark.box_w; col++) ink += with[row * stride + col] > 128;
            if (!ink) return false;
        }
        if (!lv_font_get_glyph_dsc(font, &mark, 0xdf, 0) || !lv_font_get_glyph_dsc(font, &plain, 'u', 0) ||
            !lv_font_get_glyph_dsc(font, &l, 'l', 0) || abs(mark.adv_w - plain.adv_w) > 1 ||
            abs(mark.box_h - l.box_h) > 1 || mark.ofs_y + mark.box_h > ascent)
            return false;
    }
    return true;
}

/* Montserrat has no umlauts: every panel font size adds them, so German
 * labels and names from Home Assistant keep their letters. */
static bool umlaut_test(void)
{
    static const char *const labels[] = {"Schritt zurück", "Video nicht verfügbar", "ÄÖÜßäöü"};
    const lv_font_t *fonts[] = {F(14), F(16), F(18), F(20), F(24), F(32), F(48)};
    lv_font_glyph_dsc_t glyph;
    if (lv_font_get_glyph_dsc(&lv_font_montserrat_18, &glyph, 0xfc, 0) || F(18) != fonts[2] ||
        F(18)->line_height != lv_font_montserrat_18.line_height)
        return false;
    for (size_t f = 0; f < sizeof fonts / sizeof *fonts; f++)
        for (size_t i = 0; i < sizeof labels / sizeof *labels; i++)
            for (const unsigned char *c = (const unsigned char *)labels[i]; *c; c++) {
                uint32_t letter = *c;
                if (letter >= 0xc0 && (c[1] & 0xc0) == 0x80)
                    letter = (letter & 0x1f) << 6 | (*++c & 0x3f);
                if (!lv_font_get_glyph_dsc(fonts[f], &glyph, letter, 0) ||
                    (!glyph.box_w && letter != ' '))
                    return false;
            }
    return umlaut_size_test(fonts, sizeof fonts / sizeof *fonts);
}

/* A German climate tile says where it heats or cools to; Home Assistant
 * sends the status with its umlaut. */
static bool climate_subtitle_test(void)
{
    struct tile t = {.domain = "climate", .value = "21.5 / 22", .unit = "°C"};
    char s[128];
    bool saved = german, ok = true;
    german = true;
    for (int i = 0; i < 2; i++) {
        snprintf(t.status, sizeof t.status, "%s", i ? "Kühlt" : "Heizt");
        subtitle(&t, s, sizeof s);
        ok = ok && strstr(s, " auf 22") != NULL;
    }
    german = saved;
    return ok;
}

static bool light_and_dial_test(void)
{
    struct tile dial = {.low = 16, .high = 26, .step = 0.5, .target = 20, .pos = 400};
    if (temperature_at(&dial, 573) != 21.5 || temperature_at(&dial, 401) != 20)
        return false;
    dial.step = 0.25;
    if (temperature_at(&dial, 573) != 21.75) return false;
    char label[32];
    format_temperature(label, sizeof label, temperature_at(&dial, 573));
    if (!EQ(label, "21.75°")) return false;
    if (wheel_point(0, 0).saturation || wheel_point(0, -RADIUS).hue != 270 ||
        wheel_point(2 * RADIUS, 0).saturation != 100) return false;
    /* Redraws of the open color detail reuse the wheel. Another view frees it. */
    const void *pixels = NULL;
    detail = 9;
    for (int i = 0; i < 3; i++) {
        lv_obj_t *parent = block(lv_screen_active(), 0, 0, 487, 424, BASE, 0);
        if (!color_picker(parent) || !wheel_image.data ||
            (pixels && wheel_image.data != pixels)) return false;
        pixels = wheel_image.data;
        lv_obj_delete(parent);
        release_wheel();
        if (wheel_image.data != pixels) return false;
    }
    detail = -1;
    release_wheel();
    return !wheel_image.data;
}

/* Exercise live scaling and the actual LVGL draw path without a decoder. */
static bool camera_buffer_test(unsigned char *screen)
{
    if (video_frame_bytes(1024, 576) != 2359296 || video_frame_bytes(0, 576) ||
        video_frame_bytes(1024, -1) || video_frame_bytes(1025, 576) ||
        video_frame_bytes(1024, 577) || video_frame_bytes(INT32_MAX, INT32_MAX))
        return false;
    video.width = 16;
    video.height = 16;
    video.ratio = 17778;
    video.frame = calloc(16 * 16, 4);
    if (!video.frame)
        return false;
    struct picture *p = &pictures[0];
    p->widget = lv_image_create(lv_screen_active());
    lv_obj_set_pos(p->widget, 0, 0);
    const unsigned char *previous = NULL;
    bool ok = true;
    for (int pass = 0; pass < 2; pass++) {
        for (int i = 0; i < 256; i++) {
            video.frame[4 * i] = i;
            video.frame[4 * i + 1] = 123;
            video.frame[4 * i + 2] = 78 + pass;
        }
        present_video();
        if (!p->image.data || p->image.data_size != 1024 * 563 * 3 ||
            (pass && p->image.data != previous)) {
            ok = false;
            break;
        }
        previous = p->image.data;
        lv_refr_now(NULL);
        for (int y = 0; y < 563; y += 17)
            for (int x = 0; x < 1024; x += 13) {
                unsigned char *pixel = screen + 4 * (y * 1024 + x);
                if (pixel[0] != (y * 16 / 563) * 16 + x / 64 || pixel[1] != 123 ||
                    pixel[2] != 78 + pass)
                    ok = false;
            }
    }
    free(video.frame);
    memset(&video, 0, sizeof video);
    camera_reset();

    int pair[2];
    if (socketpair(AF_UNIX, SOCK_STREAM, 0, pair))
        return false;
    video.fd = pair[0];
    video.capacity = 256 * 1024;
    video.queue = malloc(video.capacity);
    if (video.queue) {
        video.queue[0] = 42;
        video.queued = 1;
        ok = flush_video_queue() && ok;
        unsigned char byte;
        ok = ok && !video.queue && !video.capacity && !video.queued &&
             recv(pair[1], &byte, 1, MSG_DONTWAIT) == 1 && byte == 42;
    } else
        ok = false;
    close(pair[1]);
    const unsigned char sample = 42;
    const char *reason = send_video(&sample, 1);
    ok = ok && reason && EQ(reason, "write");
    video.queued = 2 * 1024 * 1024;
    reason = send_video(&sample, 1);
    ok = ok && reason && EQ(reason, "queue");
    close(pair[0]);
    free(video.queue);
    free(video.frame);
    memset(&video, 0, sizeof video);
    return ok;
}

#define ENERGY_DAY "\t3200\t810\t700\t500\t750\t3060""\t100" "\t100" "\t100" "\t100" "\t100" "\t100" "\t100" "\t100" "\t100" "\t100" "\t100" "\t100" "\t100" "\t100" "\t100" "\t100" "\t100" "\t100" "\t100" "\t100" "\t100" "\t100" "\t100" "\t100"
static bool feed(const char *text)
{
    char s[640];
    snprintf(s, sizeof s, "%s", text);
    return line(s);
}

/* What one event on a widget writes to HA. */
static bool said(lv_obj_t *obj, lv_event_code_t code, const char *expected)
{
    int pipes[2], saved = dup(1);
    if (!obj || saved < 0 || pipe(pipes)) return false;
    fflush(stdout);
    dup2(pipes[1], 1);
    lv_obj_send_event(obj, code, NULL);
    fflush(stdout);
    dup2(saved, 1);
    close(saved);
    close(pipes[1]);
    char text[32] = {0};
    ssize_t n = read(pipes[0], text, sizeof text - 1);
    close(pipes[0]);
    return n >= 0 && EQ(text, expected);
}
static bool light_drag_test(void)
{
    lv_obj_t *box = block(lv_screen_active(), 0, 0, 440, 240, BASE, 0);
    page = detail = 0;
    waiting = false;
    tiles[0] = (struct tile){.domain="light", .pos=500};
    readouts[0] = text(box, 0, 0, 300, "", WHITE, F(16));
    lv_obj_t *bar = track_bar(box, 12, 72, 400, 500, BLUE);
    bind_drag(bar, 0);
    lv_slider_set_value(bar, 630, LV_ANIM_OFF);
    bool ok = said(bar, LV_EVENT_VALUE_CHANGED, "0 set 630\n");
    lv_slider_set_value(bar, 810, LV_ANIM_OFF);
    ok = ok && said(bar, LV_EVENT_VALUE_CHANGED, "");
    lv_tick_inc(110);
    ok = ok && said(bar, LV_EVENT_VALUE_CHANGED, "0 set 810\n");
    lv_slider_set_value(bar, 500, LV_ANIM_OFF);
    ok = ok && said(bar, LV_EVENT_RELEASED, "0 set 500\n");
    secondary_value = readouts[0];
    shown[0] = (struct control){.key="1234567890", .high=6000, .low=2000, .pos=500};
    bar = track_bar(box, 12, 142, 400, 500, BLUE);
    lv_obj_add_event_cb(bar, send_control, LV_EVENT_VALUE_CHANGED, NULL);
    lv_obj_add_event_cb(bar, send_control, LV_EVENT_RELEASED, NULL);
    lv_slider_set_value(bar, 800, LV_ANIM_OFF);
    ok = ok && said(bar, LV_EVENT_VALUE_CHANGED, "0 ?1234567890 800\n") &&
         said(bar, LV_EVENT_RELEASED, "");
    lv_obj_delete(box);
    secondary_value = readouts[0] = NULL;
    tiles[0] = (struct tile){0};
    shown[0] = (struct control){0};
    page = detail = -1;
    return ok;
}

static lv_obj_t *label_named(lv_obj_t *root, const char *name)
{
    if (lv_obj_check_type(root, &lv_label_class) && EQ(lv_label_get_text(root), name))
        return root;
    for (uint32_t j = 0; j < lv_obj_get_child_count(root); j++) {
        lv_obj_t *found = label_named(lv_obj_get_child(root, j), name);
        if (found) return found;
    }
    return NULL;
}

/* Every open sensor is reachable in one scrolling list. */
static bool sensor_list_test(void)
{
    lv_obj_t *screen = lv_obj_create(NULL), *previous = lv_screen_active();
    lv_screen_load(screen);
    struct access_view saved = security;
    security = (struct access_view){.token="-", .type="Alarmo", .notice="-", .count=9};
    for (int j = 0; j < security.count; j++)
        snprintf(security.sensors[j], sizeof security.sensors[j], "Window %d", j);
    tiles[0] = (struct tile){.domain="alarm_control_panel", .name="Alarm"};
    render_access(&tiles[0]);
    lv_obj_update_layout(screen);
    lv_obj_t *last = label_named(screen, "Window 8");
    lv_obj_t *list = last ? lv_obj_get_parent(last) : NULL;
    bool ok = last && !label_named(screen, "More sensors") && list &&
              lv_obj_get_scroll_bottom(list) > 0;
    security = saved;
    tiles[0] = (struct tile){0};
    lv_screen_load(previous);
    lv_obj_delete(screen);
    return ok;
}

static lv_obj_t *child_at(lv_obj_t *root, int x, int y)
{
    lv_obj_update_layout(root);
    for (uint32_t k = 0; k < lv_obj_get_child_count(root); k++) {
        lv_obj_t *child = lv_obj_get_child(root, k);
        if (lv_obj_get_x(child) == x && lv_obj_get_y(child) == y) return child;
    }
    return NULL;
}
static lv_obj_t *volume_bar(lv_obj_t *root)
{
    lv_obj_t *box = child_at(root, 540, 72);
    return box && lv_obj_get_child_count(box) == 2 ? lv_obj_get_child(box, 1) : NULL;
}

/* The speaker button appears with the camera's sound. It opens the volume
 * slider, brings muted sound back and mutes while the slider is open. The
 * slider reports where it is dragged and where it is let go. */
static bool camera_sound_test(bool clip)
{
    page = clip ? VISITOR_PAGE : CAMERA_PAGE;
    const int i = first_slot(page);
    strcpy(tiles[i].domain, clip ? "visit" : "camera");
    if (clip) strcpy(tiles[i].extra, "clip");
    strcpy(tiles[i].name, "Camera");
    strcpy(tiles[i].value, "idle");
    detail = i;
    waiting = false;
    char on[24], off[24], other[24], asked[24];
    snprintf(on, sizeof on, "SOUND %d 1 40", i);
    snprintf(off, sizeof off, "SOUND %d 0 70", i);
    snprintf(other, sizeof other, "SOUND %d 1 40", i + 1);
    bool ok = !feed("SOUND") && !feed("SOUND 999 1 40") && !feed("SOUND 1 2 40") &&
              !feed("SOUND 1 1") && !feed("SOUND 1 1 101") && !feed("SOUND 1 1 -1") &&
              !feed("SOUND 1 1 40 1") && feed(other) && !sound_state;
    lv_obj_t *root = lv_screen_active();
    if (clip) {
        ok = ok && feed(on) && !sound_state;
        playing_visit = true;
    }
    ok = ok && feed(on) && sound_state == 2 && sound_level == 40 && rebuild;
    render();
    if (clip) ok = ok && child_at(root, 630, 11);
    /* Show the slider with the first sound, then reopen it by tapping. */
    ok = ok && volume_bar(root) && volume_open;
    volume_touched = lv_tick_get() - 4000;
    volume_tick();
    render();
    ok = ok && !volume_bar(root) && said(child_at(root, 552, 16), LV_EVENT_CLICKED, "") &&
         volume_open && rebuild;
    render();
    lv_obj_t *bar = volume_bar(root);
    ok = ok && bar && lv_slider_get_value(bar) == 40;
    if (!ok) return false;
    /* Dragging reports each new level, letting go the one to keep. */
    lv_slider_set_value(bar, 70, LV_ANIM_OFF);
    snprintf(asked, sizeof asked, "S %d 70 0\n", i);
    ok = said(bar, LV_EVENT_VALUE_CHANGED, asked) && said(bar, LV_EVENT_VALUE_CHANGED, "");
    snprintf(asked, sizeof asked, "S %d 70 1\n", i);
    ok = ok && said(bar, LV_EVENT_RELEASED, asked) && sound_state == 2 && sound_level == 70;
    /* Let go where it already stands, nothing is asked. */
    ok = ok && said(bar, LV_EVENT_RELEASED, "");
    /* Let go at the bottom, the sound is muted and the level stays. */
    lv_slider_set_value(bar, 0, LV_ANIM_OFF);
    snprintf(asked, sizeof asked, "S %d 0 1\n", i);
    ok = ok && said(bar, LV_EVENT_RELEASED, asked) && sound_state == 1 && sound_level == 70;
    /* Muted: the slider rests at the bottom and one tap asks for the sound. */
    ok = ok && feed(off) && sound_state == 1;
    render();
    bar = volume_bar(root);
    snprintf(asked, sizeof asked, "S %d 1\n", i);
    ok = ok && bar && lv_slider_get_value(bar) == 0 &&
         said(child_at(root, 552, 16), LV_EVENT_CLICKED, asked) && sound_state == 1;
    /* Playing with the slider open: a tap mutes. */
    snprintf(on, sizeof on, "SOUND %d 1 70", i);
    ok = ok && feed(on) && sound_state == 2;
    render();
    snprintf(asked, sizeof asked, "S %d 0\n", i);
    ok = ok && said(child_at(root, 552, 16), LV_EVENT_CLICKED, asked) && sound_state == 2;
    /* Left alone, the slider closes. */
    volume_tick();
    ok = ok && volume_open;
    volume_touched = lv_tick_get() - 4000;
    volume_tick();
    ok = ok && !volume_open;
    render();
    ok = ok && !volume_bar(root) && child_at(root, 552, 16);
    volume_open = true;
    camera_reset();
    ok = ok && !sound_state && !volume_open;
    rebuild = true;
    render();
    ok = ok && !child_at(root, 552, 16);
    playing_visit = false;
    detail = page = -1;
    tiles[i] = (struct tile){0};
    return ok;
}

/* The microphone button appears only when HA offers it. A tap asks HA,
 * and the button and its notice change only with HA's answer. */
static bool camera_talk_test(void)
{
    const int i = first_slot(CAMERA_PAGE);
    strcpy(tiles[i].domain, "camera");
    strcpy(tiles[i].name, "Camera");
    strcpy(tiles[i].value, "idle");
    page = CAMERA_PAGE;
    detail = i;
    waiting = false;
    char offered[24], open[24], none[24], other[24], asked[24];
    snprintf(offered, sizeof offered, "TALK %d 1", i);
    snprintf(open, sizeof open, "TALK %d 2", i);
    snprintf(none, sizeof none, "TALK %d 0", i);
    snprintf(other, sizeof other, "TALK %d 2", i + 1);
    lv_obj_t *root = lv_screen_active();
    rebuild = true;
    render();
    bool ok = !feed("TALK") && !feed("TALK 999 1") && !feed("TALK 1 3") && !feed("TALK 1") &&
              !feed("TALK 1 -1") && !feed("TALK 1 1 1") && !feed("TALK x 1") &&
              feed(other) && !talk_state && !child_at(root, 610, 16);
    ok = ok && feed(offered) && talk_state == 1 && rebuild;
    render();
    snprintf(asked, sizeof asked, "T %d 1\n", i);
    ok = ok && !child_at(root, 668, 16) &&
         said(child_at(root, 610, 16), LV_EVENT_CLICKED, asked) && talk_state == 1;
    ok = ok && feed(open) && talk_state == 2 && rebuild;
    render();
    snprintf(asked, sizeof asked, "T %d 0\n", i);
    ok = ok && child_at(root, 668, 16) &&
         said(child_at(root, 610, 16), LV_EVENT_CLICKED, asked) && talk_state == 2;
    /* While another request is on its way nothing is asked. */
    waiting = true;
    ok = ok && said(child_at(root, 610, 16), LV_EVENT_CLICKED, "");
    waiting = false;
    ok = ok && feed(none) && !talk_state;
    render();
    ok = ok && !child_at(root, 610, 16) && !child_at(root, 668, 16);
    ok = ok && feed(open) && talk_state == 2;
    camera_reset();
    ok = ok && !talk_state;
    rebuild = true;
    render();
    ok = ok && !child_at(root, 610, 16);
    detail = page = -1;
    tiles[i] = (struct tile){0};
    return ok;
}

/* The assistant's button asks HA; its surface follows only HA's lines. */
static bool assist_test(void)
{
    const int i = first_slot(CAMERA_PAGE);
    bool was = ready;
    lv_obj_t *root = lv_screen_active(), *top = lv_layer_top();
    char wide[80] = "SAID 1 ";
    memset(wide + 7, 'a', 65);
    ready = waiting = false;
    page = 0;
    detail = -1;
    rebuild = true;
    render();
    bool ok = !feed("ASSIST 1 0") && !feed("SAID 0 words") && !child_at(root, 476, 12);
    ready = true;
    ok = ok && feed("ASSIST ON") && dirty && rebuild && assist.enabled;
    ok = ok && !feed("ASSIST ON") && !feed("ASSIST") && !feed("ASSIST 5 0") && !feed("ASSIST 1") &&
         !feed("ASSIST 1 101") && !feed("ASSIST 1 -1") && !feed("ASSIST 2 1") && !feed("ASSIST 0 1") &&
         !feed("ASSIST 4 0") && !feed("ASSIST 4 7") && !feed("ASSIST 1 1 1") && !feed("ASSIST x 1") &&
         !feed("SAID 2 words") && !feed("SAID 0") && !feed("SAID 0 ") && !feed(wide);
    rebuild = true;
    render();
    ok = ok && said(child_at(root, 476, 12), LV_EVENT_CLICKED, "H 1\n") && !assist.state;
    /* Words that arrive without a run are dropped. */
    ok = ok && feed("SAID 0 words") && !*assist.text[0] && !assist.changed;
    ok = ok && feed("ASSIST 1 40") && assist.state == ASSIST_LISTENING && assist.changed;
    assist_tick();
    lv_obj_t *box = assist.box;
    ok = ok && box && lv_obj_get_parent(box) == top && assist.marks[4] &&
         said(box, LV_EVENT_CLICKED, "H 0\n");
    /* The level moves the bars; nothing is drawn anew. */
    lv_obj_update_layout(top);
    int low = lv_obj_get_height(assist.marks[2]);
    ok = ok && feed("ASSIST 1 100") && !assist.changed && assist.box == box;
    lv_obj_update_layout(top);
    ok = ok && lv_obj_get_height(assist.marks[2]) > low;
    waiting = true;
    ok = ok && said(box, LV_EVENT_CLICKED, "");
    waiting = false;
    wide[71] = 0;
    ok = ok && feed("ASSIST 2 0") && feed("SAID 0 words") && feed(wide) && assist.changed &&
         EQ(assist.text[0], "words") && strlen(assist.text[1]) == 64;
    assist_tick();
    ok = ok && assist.box && assist.timer && assist.marks[2] && !assist.marks[3];
    /* A notice goes below the surface and returns to its place after it. */
    ok = ok && feed(">Notice");
    notice_tick();
    lv_obj_update_layout(top);
    ok = ok && notice_banner && lv_obj_get_y(notice_banner) == 76;
    ok = ok && feed("ASSIST 3 0");
    assist_tick();
    ok = ok && assist.box && !assist.timer && !assist.marks[0];
    /* The next turn starts without the words of the last. */
    ok = ok && feed("ASSIST 1 0") && !*assist.text[0] && !*assist.text[1];
    ok = ok && feed("ASSIST 4 6") && feed("ASSIST 4 2") && assist.state == ASSIST_ERROR;
    assist_tick();
    ok = ok && said(assist.box, LV_EVENT_CLICKED, "H 0\n");
    ok = ok && feed("ASSIST 3 0") && feed("SAID 1 words") && feed("ASSIST 0 0") && !*assist.text[1];
    assist_tick();
    lv_obj_update_layout(top);
    ok = ok && !assist.box && lv_obj_get_y(notice_banner) == 8;
    ok = ok && feed(">");
    notice_tick();
    ok = ok && !notice_banner;
    /* A camera's own view has no button. */
    strcpy(tiles[i].domain, "camera");
    strcpy(tiles[i].name, "Camera");
    strcpy(tiles[i].value, "idle");
    page = CAMERA_PAGE;
    detail = i;
    rebuild = true;
    render();
    lv_obj_t *hit = child_at(root, 476, 12);
    ok = ok && (!hit || said(hit, LV_EVENT_CLICKED, ""));
    camera_reset();
    detail = page = -1;
    tiles[i] = (struct tile){0};
    memset(&assist, 0, sizeof assist);
    ready = was;
    return ok;
}

static bool tile_line(int i, const char *domain, const char *value)
{
    char s[640];
    snprintf(s, sizeof s, "%d\t%s\t1\tTile %d\t%s\tbulb\tOn\t-\t-1\t0\t0\ton\t-\t-\t86dbfa", i,
             domain, i, value);
    return line(s) && feed(".");
}

static const char *last_text(lv_obj_t *parent)
{
    return lv_label_get_text(lv_obj_get_child(parent, -1));
}

/* Freed objects may come back at the same address. A mark tells a kept
 * object from a new one. */
static void mark(lv_obj_t **objects, int n)
{
    for (int i = 0; i < n; i++)
        if (objects[i])
            lv_obj_set_user_data(objects[i], objects);
}

static bool kept(lv_obj_t *o, lv_obj_t **objects)
{
    return o && lv_obj_get_user_data(o) == objects;
}

/* Updates replace only what changed: cards, the header and the power meters. */
static lv_indev_data_t touch_sample;
static void read_touch(lv_indev_t *input, lv_indev_data_t *data)
{
    (void)input;
    *data = touch_sample;
}

static void touch_point(lv_indev_t *input, int x, int y, bool down)
{
    touch_sample.point = (lv_point_t){x, y};
    touch_sample.state = down ? LV_INDEV_STATE_PRESSED : LV_INDEV_STATE_RELEASED;
    lv_indev_read(input);
    lv_obj_update_layout(lv_screen_active());
}

/* What one stroke on the screen writes to HA. */
static bool stroke_says(int x, int y, int to_x, const char *expected)
{
    int pipes[2], saved = dup(1);
    if (saved < 0 || pipe(pipes)) return false;
    lv_indev_t *input = lv_indev_create();
    lv_indev_set_type(input, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(input, read_touch);
    fflush(stdout);
    dup2(pipes[1], 1);
    touch_point(input, x, y, true);
    for (int step = 1; step <= 8; step++) {
        lv_tick_inc(20);
        touch_point(input, x + (to_x - x) * step / 8, y, true);
    }
    touch_point(input, to_x, y, false);
    /* A detail view turns once its slide has finished. */
    lv_tick_inc(450);
    lv_anim_refr_now();
    fflush(stdout);
    dup2(saved, 1);
    detail_stop();
    close(saved);
    close(pipes[1]);
    lv_indev_delete(input);
    char text[64] = {0};
    ssize_t n = read(pipes[0], text, sizeof text - 1);
    close(pipes[0]);
    if (!EQ(text, expected)) fprintf(stderr, "stroke said '%s'\n", text);
    return n >= 0 && EQ(text, expected);
}

/* A swipe that starts on a period or page button still changes the view. */
static bool agenda_swipe_test(void)
{
    lv_obj_t *screen = lv_obj_create(NULL), *previous = lv_screen_active();
    lv_screen_load(screen);
    int saved_page = page, saved_detail = detail;
    page = 0;
    detail = 0;
    waiting = false;
    tiles[0] = (struct tile){.domain="weather", .name="Weather"};
    forecast_mask = 7;
    forecast_period = 2;
    agenda_pages = 2;
    agenda_page = 0;
    agenda_view(&tiles[0]);
    lv_obj_update_layout(screen);
    /* Start on the selected Hourly button, then on the next-page arrow. */
    bool ok = stroke_says(784, 115, 464, "F 0 4\n") &&
              stroke_says(530, 115, 210, "P 0 1\n");
    forecast_mask = forecast_period = agenda_pages = 0;
    tiles[0] = (struct tile){0};
    page = saved_page;
    detail = saved_detail;
    lv_screen_load(previous);
    lv_obj_delete(screen);
    return ok;
}

/* A zoom button scales the current pixels about the map centre; the
 * control strip stays outside the preview. */
static bool map_zoom_test(unsigned char *screen)
{
    map_drag.start=(lv_point_t){150,200};
    map_drag.scale=128;
    map_drag.steps=-1;
    lv_obj_t *parent=block(lv_screen_active(),18,78,988,424,BASE,0);
    struct picture pic={.widget=lv_image_create(parent)};
    pic.image=(lv_image_dsc_t){.header={.magic=LV_IMAGE_HEADER_MAGIC,
        .cf=LV_COLOR_FORMAT_RGB888,.w=988,.h=424,.stride=988*3},
        .data=calloc(988*424,3),.data_size=988*424*3};
    if (!pic.image.data) return false;
    unsigned char *rgb=(unsigned char *)pic.image.data;
    for (int y=0;y<424;y++)
        for (int x=0;x<988;x++) rgb[(y*988+x)*3]=(x<920 && y<383) ? 177 : 58;
    map_preview(&pic,30,-15,false);
    lv_obj_update_layout(parent);
    bool ok=lv_image_get_scale(map_view.image)==128 && lv_obj_get_x(map_view.image)==30 &&
        lv_obj_get_y(map_view.image)==-15 && map_view.crop.data==pic.image.data;
    lv_refr_now(NULL);
    ok=ok && screen[(210*1024+250)*4]==177 && screen[(210*1024+800)*4]!=177;
    map_drag.scale=398;
    map_drag.steps=1;
    map_preview(&pic,10,20,true);
    map_transform(map_view.image,256);
    lv_refr_now(NULL);
    ok=ok && lv_image_get_scale(map_view.image)==512 && screen[(210*1024+800)*4]==177;
    map_clear();
    ok=ok && !map_view.clip;
    map_preview(&pic,0,0,false);
    lv_obj_delete(parent);
    free((void *)pic.image.data);
    map_drag.steps=0;
    return ok && !map_view.clip;
}

/* One move in flight: a frame with the same serial only adds tiles, a new
 * serial accepts the move and keeps the rest of the finger's motion. */
static bool map_pan_test(void)
{
    int saved=page, serial=board_serial;
    page=7;
    lv_obj_t *parent=block(lv_screen_active(),18,78,988,424,BASE,0);
    struct picture *p=&pictures[0];
    p->widget=lv_image_create(parent);
    map_frame(7,calloc(988*424,3));
    map_drag.steps=0;
    map_drag.scale=256;
    map_drag.carry_x=map_drag.carry_y=0;
    map_pan.held=true;
    map_preview(p,-180,0,false);
    map_send_pan(-120,0);
    map_frame(7,calloc(988*424,3));
    bool ok=map_view.dx==-180 && map_pan.serial==7;
    map_frame(8,calloc(988*424,3));
    ok=ok && map_view.dx==-60 && map_drag.carry_x==120 && !map_pan.serial;
    map_send_pan(-60,0);
    map_pan.held=false;
    map_preview(p,20,0,true);
    map_frame(9,calloc(988*424,3));
    ok=ok && map_pan.serial==9 && map_pan.x==80 && map_view.dx==80;
    map_frame(10,calloc(988*424,3));
    ok=ok && !map_view.clip && !map_pan.serial;
    camera_reset();
    lv_obj_delete(parent);
    page=saved;
    board_serial=serial;
    return ok;
}

static bool tab_scroll_test(void)
{
    int saved = tab_count, original_page = page;
    int original_tabs[PAGE_COUNT];
    memcpy(original_tabs, tabs, sizeof tabs);
    while (tab_count < PAGE_COUNT) {
        tabs[tab_count] = tab_count;
        tab_count++;
    }
    /* The strokes start on the first bank, wherever the active tab is. */
    bar_page = page;
    bar_moved = true;
    rebuild = dirty = true;
    refresh_view();
    lv_indev_t *input = lv_indev_create();
    lv_indev_set_type(input, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(input, read_touch);
    lv_obj_update_layout(lv_screen_active());
    bool ok = true;
    /* Identical distance, different release velocities. Then reverse,
     * hold before release, drag across multiple columns and hit both ends. */
    const int gestures[][4] = {
        {-120, 40, 0, 1}, {-120, 10, 0, 3}, {120, 10, 0, 1},
        {-120, 5, 150, 2}, {-400, 40, 0, 5}, {-400, 5, 0, 9},
        {400, 5, 0, 0}, {-45, 40, 0, 0}, {-46, 40, 0, 1},
    };
    for (unsigned i=0; i<sizeof gestures/sizeof *gestures; i++) {
        const int *g=gestures[i];
        touch_point(input, 470, 555, true);
        for (int step=1;step<=16;step++) {
            lv_tick_inc(g[1]);
            touch_point(input,470+g[0]*step/16,555,true);
        }
        lv_tick_inc(g[2]);
        touch_point(input,470+g[0],555,false);
        for (int frame=0;frame<60;frame++) {
            lv_tick_inc(16);
            lv_anim_refr_now();
            lv_obj_update_layout(lv_screen_active());
        }
        if (waiting || page!=original_page || first_tab!=g[3] ||
            lv_obj_get_x(strip)!=-g[3]*TAB_PITCH) {
            fprintf(stderr,"tab stroke %u: tab=%d x=%d expected=%d\n",
                    i,first_tab,lv_obj_get_x(strip),g[3]);
            ok=false;
        }
    }
    /* A short flick with a single motion sample and a delayed release. */
    touch_point(input,670,558,true);
    lv_tick_inc(45);
    touch_point(input,590,555,true);
    lv_tick_inc(26);
    touch_point(input,590,555,false);
    lv_tick_inc(950);
    lv_anim_refr_now();
    lv_obj_update_layout(lv_screen_active());
    ok = ok && first_tab == 5 && lv_obj_get_x(strip) == -5*TAB_PITCH;
    touch_point(input,670,558,true);
    lv_tick_inc(60);
    touch_point(input,490,558,true);
    touch_point(input,490,558,false);
    lv_tick_inc(96);
    lv_anim_refr_now();
    lv_obj_update_layout(lv_screen_active());
    int moving = first_tab;
    touch_point(input,450,552,true);
    touch_point(input,450,552,false);
    lv_tick_inc(950);
    lv_anim_refr_now();
    ok = ok && first_tab < moving && !waiting && page == original_page;
    for (int index = 0; index < tab_count; index++) {
        show_tab(index);
        ok = ok && first_tab == LV_MAX(0, index - TAB_COLUMNS + 1);
    }
    show_tab(0);
    ok = ok && first_tab == 0;
    lv_indev_delete(input);
    memcpy(tabs, original_tabs, sizeof tabs);
    tab_count = saved;
    first_tab = 0;
    bar_moved = false;
    rebuild = dirty = true;
    refresh_view();
    return ok;
}

/* The panel opens on its first tab with the bar left at its end (seen on
 * the station with twelve tabs): the bar shows the bank of the active tab.
 * A bank the user scrolls to stays until the page changes. */
static bool tab_bank_test(void)
{
    int saved = tab_count, original_page = page;
    int original_tabs[PAGE_COUNT];
    memcpy(original_tabs, tabs, sizeof tabs);
    tabs[0] = original_page;
    tab_count = 1;
    for (int id = 0; id < PAGE_COUNT; id++)
        if (id != original_page) tabs[tab_count++] = id;
    bar_page = -1;
    bar_moved = false;
    first_tab = tab_count - TAB_COLUMNS;
    rebuild = dirty = true;
    refresh_view();
    lv_obj_update_layout(lv_screen_active());
    bool ok = first_tab == 0 && lv_obj_get_x(strip) == 0 && EQ(lv_label_get_text(position), "1-5");
    first_tab = 2;
    bar_moved = true;
    rebuild = dirty = true;
    refresh_view();
    lv_obj_update_layout(lv_screen_active());
    ok = ok && first_tab == 2 && lv_obj_get_x(strip) == -2 * TAB_PITCH;
    memcpy(tabs, original_tabs, sizeof tabs);
    tab_count = saved;
    first_tab = 0;
    bar_page = -1;
    bar_moved = false;
    rebuild = dirty = true;
    refresh_view();
    return ok;
}

static bool page_swipe_test(void)
{
    lv_indev_t *input = lv_indev_create();
    lv_indev_set_type(input, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(input, read_touch);
    lv_obj_update_layout(lv_screen_active());
    touch_point(input, 450, 38, true);
    touch_point(input, 195, 38, true);
    bool ok = lv_obj_get_x(page_body) == -255 && !waiting && neighbor && lv_obj_get_x(neighbor) == 769;
    touch_point(input, 195, 38, false);
    lv_tick_inc(300);
    lv_anim_refr_now();
    lv_obj_update_layout(lv_screen_active());
    ok = ok && !waiting && !neighbor && lv_obj_get_x(page_body) == 0;
    for (int dir = 1; ok && dir >= -1; dir -= 2) {
        lv_obj_t *old = page_body;
        /* Start on a meter, then return from the middle of a tile. */
        touch_point(input, 450, 240, true);
        touch_point(input, 450 - dir * 256, 240, true);
        ok = !waiting && lv_obj_get_x(old) == -dir * 256 && lv_obj_get_x(header_box) == 0;
        touch_point(input, 450 - dir * 256, 240, false);
        if (!ok || !waiting || page != (dir > 0 ? 0 : POWER_PAGE) || !feed("+")) {
            ok = false;
            break;
        }
        refresh_view();
        lv_tick_inc(60);
        lv_anim_refr_now();
        lv_obj_update_layout(lv_screen_active());
        int x = lv_obj_get_x(page_body);
        ok = outgoing == old && x * dir > 0 && x * dir < WIDTH - 256 &&
             x - lv_obj_get_x(old) == dir * WIDTH;
        lv_tick_inc(300);
        lv_anim_refr_now();
        lv_obj_update_layout(lv_screen_active());
        ok = ok && !outgoing && lv_obj_get_x(page_body) == 0;
    }
    /* Same distance after a long hold, three different release speeds. */
    for (int run = 0; ok && run < 6; run++) {
        int dir = run < 3 ? 1 : -1;
        int steps = run%3 + 1;
        int target = tabs[beside(dir)];
        touch_point(input, 650, 38, true);
        lv_tick_inc(450);
        touch_point(input, 650, 38, true);
        for (int i = 1; i <= 4; i++) {
            lv_tick_inc(steps == 2 ? 20 : 15);
            touch_point(input, 650 - dir*i*75, 38, true);
        }
        lv_tick_inc(steps == 1 ? 130 : 32);
        touch_point(input, 650-dir*300, 38, false);
        ok = waiting && page == target && feed("+");
        refresh_view();
        lv_tick_inc(60);
        lv_anim_refr_now();
        lv_obj_update_layout(lv_screen_active());
        ok = ok && outgoing && brake && lv_obj_get_x(page_body)*dir > 0;
        lv_tick_inc(400);
        lv_anim_refr_now();
        lv_obj_update_layout(lv_screen_active());
        ok = ok && !waiting && !outgoing && page == target;
    }
    lv_indev_delete(input);
    return ok;
}

static void tap_at(lv_indev_t *input, int x, int y, int duration)
{
    touch_sample.point = (lv_point_t){x, y};
    touch_sample.state = LV_INDEV_STATE_PRESSED;
    lv_indev_read(input);
    lv_tick_inc(duration);
    touch_sample.state = LV_INDEV_STATE_RELEASED;
    lv_indev_read(input);
}

static bool fullscreen_test(unsigned char *pixels, bool clip)
{
    page = clip ? VISITOR_PAGE : CAMERA_PAGE;
    int i = first_slot(page);
    detail = video.index = i;
    playing_visit = clip;
    strcpy(tiles[i].domain, clip ? "visit" : "camera");
    strcpy(tiles[i].value, "idle");
    if (clip) strcpy(tiles[i].extra, "clip");
    video.width = clip ? 672 : 800;
    video.height = clip ? 400 : 480;
    video.ratio = 16667;
    size_t bytes = (size_t)video.width * video.height * 4;
    video.frame = malloc(bytes);
    uint32_t *screen = malloc(SCREEN_WIDTH * SCREEN_HEIGHT * 4);
    if (!video.frame || !screen) return false;
    memset(video.frame, 0x65, bytes);
    present_video();
    sound_state = 1;
    render();
    lv_refr_now(NULL);
    lv_obj_t *root = lv_screen_active();
    lv_indev_t *input = lv_indev_create();
    lv_indev_set_type(input, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(input, read_touch);
    bool ok = !child_at(root, clip ? 744 : 950, clip ? 11 : 528);
    tap_at(input, 500, 300, 50);
    ok = ok && video.fullscreen && rebuild;
    render();
    lv_refr_now(NULL);
    for (int frame = 0; frame < 2; frame++) {
        memset(video.frame, 0x65 + frame, bytes);
        present_video();
        lv_refr_now(NULL);
        scale_area((const uint32_t *)pixels, screen, SCREEN_WIDTH, 0, 0, WIDTH - 1, HEIGHT - 1);
        for (int k = 0; k < SCREEN_WIDTH * SCREEN_HEIGHT; k++)
            if (screen[k] != 0xff656565u + frame * 0x10101u) ok = false;
    }
    tap_at(input, 1, 1, 50);
    render();
    ok = ok && !video.fullscreen && detail == i && video.decoded &&
         child_at(root, 552, 16) && child_at(root, 20, 16);
    tap_at(input, 500, 300, 50);
    ok = ok && video.fullscreen;
    if (!clip) {
        talk_state = 2;
        render();
        ok = ok && !video.fullscreen && child_at(root, 610, 16);
        /* The next visible picture is in an unopened second bank. */
        int saved = counts[page];
        struct tile before[4];
        memcpy(before, &tiles[i+1], sizeof before);
        counts[page] = 5;
        tiles[i+1] = tiles[i+4] = tiles[i];
        tiles[i+1].style |= TILE_HIDDEN;
        tiles[i+2] = tiles[i+3] = (struct tile){0};
        strcpy(tiles[i+4].domain, "image");
        render();
        lv_obj_t *title = child_at(root, 78, 16);
        ok = ok && title && EQ(last_text(title), "1 / 2") &&
             picture_target(1) == 100+i+4 && picture_target(-1) == 100+i+4;
        /* A drag shows the next picture's card beside it; letting go early
         * slides back without opening it. */
        lv_obj_update_layout(root);
        detail_drag(SWIPE_CONTENT, -310);
        lv_obj_update_layout(root);
        ok = ok && turn.next && lv_obj_get_x(turn.body) == -310 &&
             lv_obj_get_x(turn.next) == 714 && turn.target == 100+i+4 && detail == i;
        detail_settle(false);
        lv_tick_inc(450);
        lv_anim_refr_now();
        ok = ok && !turn.body && detail == i;
        counts[page] = saved;
        memcpy(&tiles[i+1], before, sizeof before);
    }
    lv_indev_delete(input);
    free(screen);
    camera_reset();
    playing_visit = false;
    detail = page = -1;
    tiles[i] = (struct tile){0};
    return ok && !video.fullscreen;
}

static bool edit_wheel_test(void)
{
    lv_obj_t *years=lv_roller_create(lv_screen_active());
    wheel_numbers(years,9899,101,100,false);
    wheel_numbers(years,9900,101,0,false);
    wheel_numbers(years,1,102,0,false);
    char last[8];
    lv_roller_get_selected_str(years,last,sizeof last);
    bool valid=lv_roller_get_option_count(years)==101 && EQ(last,"9999");
    lv_obj_delete(years);
    if (!valid) return false;
    struct editor_spec spec={.kind="event_range",.initial="2028-01-31 23:15"};
    detail=0;
    begin_edit("1234567890","Event",&spec);
    lv_obj_t *root=lv_screen_active();
    edit_view(root);
    lv_obj_update_layout(root);
    lv_indev_t *input=lv_indev_create();
    lv_indev_set_type(input,LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(input,read_touch);
    char value[256];
    bool ok=entry_value(value,sizeof value) && EQ(value,"2028-01-31 23:15 00:15");
    /* Select the next month, then the next year. */
    tap_at(input,300,345,50);
    lv_tick_inc(300);
    lv_anim_refr_now();
    ok=ok && edit_date[1]==2 && edit_date[2]==29;
    tap_at(input,489,345,50);
    lv_tick_inc(300);
    lv_anim_refr_now();
    ok=ok && edit_date[0]==2029 && edit_date[2]==28;
    for (int i=0;i<2;i++) {
        int x=i?711:115, y=i?186:292;
        touch_point(input,x,y,true);
        for (int j=1;j<=6;j++) {
            lv_tick_inc(22);
            touch_point(input,x,y-j*13,true);
        }
        touch_point(input,x,y-78,false);
        lv_tick_inc(300);
        lv_anim_refr_now();
    }
    ok=ok && edit_date[2]!=28 && edit_clock[0]!=23;
    if (!ok) fprintf(stderr,"wheel selection: %d-%d-%d %d:%d\n",
                     edit_date[0],edit_date[1],edit_date[2],edit_clock[0],edit_clock[1]);
    tap_at(input,92,530,50);
    lv_obj_clean(root);
    spec=(struct editor_spec){.kind="duration",.initial="3661"};
    begin_edit("1234567890","Timer",&spec);
    edit_view(root);
    lv_obj_update_layout(root);
    ok=ok && entry_value(value,sizeof value) && EQ(value,"3661");
    tap_at(input,277,345,50);
    ok=ok && entry_value(value,sizeof value) && EQ(value,"7261");
    tap_at(input,92,530,50);
    lv_obj_clean(root);
    spec=(struct editor_spec){.kind="number",.initial="2",.low=-5,.high=5,.step=0.25};
    begin_edit("1234567890","Number",&spec);
    edit_view(root);
    lv_obj_update_layout(root);
    ok=ok && EQ(edit_value,"2");
    tap_at(input,940,108,50);
    tap_at(input,85,200,50);
    ok=ok && entry_value(value,sizeof value) && EQ(value,"1");
    strcpy(edit_value,"1,35");
    ok=ok && !entry_value(value,sizeof value);
    strcpy(edit_value,"-2,25");
    ok=ok && entry_value(value,sizeof value) && EQ(value,"-2.25");
    tap_at(input,92,530,50);
    lv_obj_clean(root);
    lv_indev_delete(input);
    detail=-1;
    return ok && !*edit_key;
}

static bool rapid_target_test(lv_indev_t *input)
{
    int pipes[2];
    if (pipe(pipes)) return false;
    fflush(stdout);
    int saved = dup(1);
    if (saved < 0 || dup2(pipes[1], 1) < 0) {
        close(pipes[0]);
        close(pipes[1]);
        if (saved >= 0) close(saved);
        return false;
    }
    close(pipes[1]);
    /* A delayed body action followed immediately by a distinct icon action. */
    tiles[0].style = 0x1000 | (1 << 4) | (1 << 22) | (1 << 25);
    tap_at(input, 180, 258, 40);
    tap_at(input, 59, 258, 40);
    fflush(stdout);
    dup2(saved, 1);
    close(saved);
    char text[64] = {0};
    ssize_t n = read(pipes[0], text, sizeof text - 1);
    close(pipes[0]);
    return n > 0 && EQ(text, "0 gesture0\n0 gesture3\n") && !tap.timer && !waiting;
}

static bool tile_gesture_test(void)
{
    struct tile reading = {.domain="sensor", .raw="20.5", .value="20,5 °C"};
    sample(0, &reading);
    if (history[0].count != 1 || history[0].data[0] != 20.5) return false;
    history[0].count = 0;
    /* Body tap disabled, hold and double tap open details, icon tap opens details. */
    page = 0;
    detail = -1;
    dirty = rebuild = true;
    tiles[0].style = 0x1000 | 3 | (1 << 2) | (1 << 4) | (1 << 6);
    refresh_view();
    lv_obj_update_layout(lv_screen_active());
    lv_indev_t *input = lv_indev_create();
    lv_indev_set_type(input, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(input, read_touch);
    touch_point(input, 180, 258, true);
    touch_point(input, 390, 258, true);
    bool ok = lv_obj_get_x(page_body) == 210;
    touch_point(input, 390, 258, false);
    lv_tick_inc(300);
    lv_anim_refr_now();
    lv_obj_update_layout(lv_screen_active());
    ok = ok && !tap.timer && !waiting && lv_obj_get_x(page_body) == 0;
    touch_point(input, 420, 558, true);
    touch_point(input, 90, 558, true);
    touch_point(input, 90, 558, false);
    ok = ok && !waiting && lv_obj_get_x(page_body) == 0;
    tap_at(input, 180, 258, 50);
    ok = ok && tap.timer && !waiting;
    changed[0] = dirty = true;
    refresh_view();
    ok = ok && tap.timer;
    tap_at(input, 180, 258, 50);
    ok = ok && !tap.timer && waiting && detail == 0;
    detail = -1;
    waiting = false;
    tap_at(input, 180, 258, 520);
    ok = ok && waiting && detail == 0;
    detail = -1;
    waiting = false;
    tap_at(input, 59, 258, 40);
    ok = ok && waiting && detail == 0;
    detail = -1;
    waiting = false;
    tap_at(input, 180, 258, 50);
    ok = ok && tap.timer;
    rebuild = dirty = true;
    refresh_view();
    ok = ok && !tap.timer && !waiting;
    lv_obj_update_layout(lv_screen_active());
    ok = ok && rapid_target_test(input);
    tiles[0].style = 0x1000 | 1 | (2 << 4);
    tap_at(input, 180, 258, 50);
    changed[0] = dirty = true;
    refresh_view();
    lv_tick_inc(300);
    lv_timer_handler();
    ok = ok && !tap.timer && waiting && detail == 0;
    detail = -1;
    waiting = false;
    rebuild = dirty = true;
    refresh_view();
    lv_indev_delete(input);
    return ok && !tap.timer && !waiting;
}

/* A press that began before a full page state arrived does nothing on release. */
static bool stale_press_test(void)
{
    unsigned saved = tiles[0].style, incoming = pending[0].style;
    page = 0;
    detail = -1;
    waiting = false;
    tiles[0].style = pending[0].style = 0x1000 | 3 | (1 << 2) | (1 << 4) | (1 << 6);
    rebuild = dirty = true;
    refresh_view();
    lv_obj_update_layout(lv_screen_active());
    lv_indev_t *input = lv_indev_create();
    lv_indev_set_type(input, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(input, read_touch);
    /* The icon opens details on release; the old cards stay while pressed. */
    touch_point(input, 59, 258, true);
    bool ok = feed("+") && !waiting;
    lv_tick_inc(40);
    touch_point(input, 59, 258, false);
    ok = ok && !waiting && detail == -1;
    rebuild = dirty = true;
    refresh_view();
    lv_obj_update_layout(lv_screen_active());
    tap_at(input, 59, 258, 40);
    ok = ok && waiting && detail == 0;
    detail = -1;
    waiting = false;
    tiles[0].style = saved;
    pending[0].style = incoming;
    rebuild = dirty = true;
    refresh_view();
    lv_indev_delete(input);
    return ok;
}

static bool choice_test(void)
{
    char rows[]="PB0123456789Auto\tS1123456789Heat\tB2123456789Cool\tB3123456789Fan\t~c00020000 -1\tPB4123456789High";
    char wrong[]="P+", empty[]="P";
    struct feature_row invalid={0};
    struct tile tile={0};
    return parse_features(&tile,rows) && tile.features[0].dropdown &&
           tile.features[0].inline_count==4 && tile.features[0].inline_selected[1] &&
           EQ(tile.features[0].inline_labels[3],"Fan") && tile.features[1].dropdown &&
           EQ(tile.features[1].inline_keys[0],"4123456789") &&
           !inline_parse(&invalid,wrong) && !inline_parse(&invalid,empty);
}

static bool gauge_test(void)
{
    char needle[]="N250:0#00ff00:600#000000:850#ff0000", fill[]="A750#112233";
    char *bad[]={"N0:4","N1001","N0:3#gggggg","A0#111111:","N1:5#ffffff:1#000000"};
    for (size_t j=0;j<sizeof bad/sizeof *bad;j++) {
        char buf[64];
        strcpy(buf,bad[j]);
        struct feature_row rejected={0};
        if (inline_parse(&rejected,buf)) return false;
    }
    struct feature_row dial={0},solid={0};
    if (!inline_parse(&dial,needle) || dial.inline_count!=-4 || dial.inline_pos!=250 ||
        dial.band_count!=3 || dial.colors[2]!=0xff0000 || dial.starts[1]!=600 ||
        !inline_parse(&solid,fill) || solid.inline_count!=-3 || solid.colors[0]!=0x112233) return false;
    char bars[] = "G515#000000\t~c00020000 -1\tG1000#f0ab34";
    char invalid[] = "G600#f0g010", slider[] = "R100#ffaacc", plain[] = "G0";
    struct tile tile = {0};
    struct feature_row row = {0};
    return parse_features(&tile, bars) && tile.features[0].inline_pos == 515 &&
           tile.features[0].gauge_rgb == 1 && tile.features[1].gauge_rgb == 0xf0ab35 &&
           tile.features[1].inline_pos == 1000 && !inline_parse(&row,invalid) &&
           !inline_parse(&row,slider) && inline_parse(&row,plain) && !row.gauge_rgb;
}

static bool compact_switch_test(void)
{
    struct tile saved = tiles[0];
    lv_indev_t *input = lv_indev_create();
    lv_indev_set_type(input, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(input, read_touch);
    bool ok = true;
    for (int first = 2; first <= 3; first++) {
        tiles[0] = (struct tile){
            .domain="light", .name="Reading light", .value="50%", .mask=1, .pos=500,
            .style=first<<17, .features={{0}, {.style=(5-first)<<17}}
        };
        for (int row = 0; row < 2; row++) {
            lv_obj_delete(cards[0]);
            cards[0] = card(18,78,238,95,0);
            styled_tile(cards[0],0,238,95);
            lv_obj_update_layout(lv_screen_active());
            ok = ok && lv_obj_get_width(readouts[0]) >= 150;
            tap_at(input,216,148,40);
            ok = ok && alternate[0] == !row && !waiting;
        }
    }
    lv_indev_delete(input);
    tiles[0] = saved;
    return ok;
}

static bool visit_layout_test(void)
{
    page = VISITOR_PAGE;
    char label[48];
    visit_range_label(label, sizeof label, 0, 9);
    if (!EQ(label, "1 - 4 / 9")) return false;
    visit_range_label(label, sizeof label, 2, 9);
    if (!EQ(label, "3 - 6 / 9")) return false;
    visit_range_label(label, sizeof label, 4, 9);
    if (!EQ(label, "5 - 8 / 9")) return false;
    visit_range_label(label, sizeof label, 6, 9);
    if (!EQ(label, "7 - 9 / 9")) return false;
    visit_range_label(label, sizeof label, 996, 1000);
    if (!EQ(label, "997 - 1000 / 1000")) return false;
    visit_total = 40;
    offset = 2;
    counts[page] = 4;
    int first = first_slot(page);
    for (int i = 0; i < 8; i++) {
        strcpy(tiles[first+i].domain, "visit");
        snprintf(tiles[first+i].value,49,"%d",offset+visit_relative(i));
    }
    rebuild = true;
    render();
    lv_obj_update_layout(lv_screen_active());
    bool ok = true;
    const int rows[] = {1,1,2,2,0,0,3,3};
    for (int i = 0; i < 8; i++)
        ok = ok && cards[first+i] && lv_obj_get_y(cards[first+i]) == 2 + rows[i]*visit_pitch;
    /* With all eight slots filled, each visible visit is drawn once. */
    counts[page] = 8;
    rebuild = true;
    render();
    ok = ok && visit_strip && lv_obj_get_child_count(visit_strip) == 8;
    counts[page] = 4;
    rebuild = true;
    render();
    lv_obj_update_layout(lv_screen_active());
    struct stroke drag = {0};
    track_stroke(&drag, 420);
    lv_tick_inc(50);
    track_stroke(&drag, 250);
    lv_tick_inc(20);
    ok = ok && momentum(&drag, -220, 200) > 2000;
    ok = ok && momentum(&drag, -150, 270) == 0;
    track_stroke(&drag, 200);
    lv_tick_inc(90);
    ok = ok && momentum(&drag, -220, 200) == 0;
    lv_indev_t *input = lv_indev_create();
    lv_indev_set_type(input, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(input, read_touch);
    for (int j=0;j<8;j++) show_picture(first+j,16,9,calloc(16*9,3));
    const void *retained = pictures[(first+2)%16].image.data;
    lv_obj_t *strip_before = visit_strip;
    lv_obj_t *header_before = header_box;
    for (int run=0;run<4;run++) {
        int dir = run%2 ? -1 : 1;
        int start = dir>0 ? 420 : 124;
        int previous = visit_y;
        touch_point(input,200,start,true);
        for (int step=1;step<=5;step++) {
            lv_tick_inc(14);
            touch_point(input,200,start-dir*step*34,true);
        }
        touch_point(input,200,start-dir*170,false);
        int requested=0, replies=0;
        for (int frame=0;frame<65;frame++) {
            lv_tick_inc(16);
            lv_anim_refr_now();
            lv_obj_update_layout(lv_screen_active());
            int moved = dir*(visit_y-previous);
            if (moved<0 || (!moved && frame<14) || waiting) { fprintf(stderr,"movement %d %d %d\n",run,frame,moved); ok=false; }
            previous = visit_y;
            visit_fetch();
            if (visit_request>=0 && ++requested >= (run<2 ? 3 : 10)) {
                requested=0;
                replies++;
                for (int j=0;j<8;j++) {
                    pending[first+j]=(struct tile){.domain="visit"};
                    snprintf(pending[first+j].value,49,"%d",visit_request+visit_relative(j));
                }
                if (!feed("VISIT_ROW") || !feed("+")) return false;
                refresh_view();
                lv_refr_now(lv_display_get_default());
                if (!run && replies==1 && (!retained || pictures[first%16].image.data!=retained))
                    return false;
                if (visit_strip!=strip_before || header_box!=header_before) return false;
            }
        }
        if (visit_y!=offset/2*visit_pitch || replies<2 || (dir>0 ? offset<10 : offset!=2)) {
            fprintf(stderr,"visitor stroke %d offset=%d y=%d replies=%d\n",run,offset,visit_y,replies);
            ok=false;
        }
    }
    touch_point(input,200,400,true);
    lv_tick_inc(55);
    touch_point(input,200,220,true);
    touch_point(input,200,220,false);
    lv_tick_inc(60);
    lv_anim_refr_now();
    int stop = visit_y;
    touch_point(input,200,220,true);
    lv_tick_inc(320);
    lv_anim_refr_now();
    ok = ok && stop == visit_y && !waiting;
    touch_point(input,200,220,false);
    ok = ok && !waiting;
    lv_indev_delete(input);
    stop_visits();
    for (int i=0;i<8;i++) pending[first+i]=tiles[first+i]=(struct tile){0};
    slide_rate(LV_DEF_REFR_PERIOD);
    camera_reset();
    counts[page] = offset = visit_total = 0;
    ready = false;
    page = -1;
    return ok;
}

/* Below the header, a swipe on a page with more cards turns its cards. */
static bool bank_swipe_test(void)
{
    if (waiting) return false;
    page = 0;
    detail = -1;
    navigate_to(1);
    if (!feed("+") || page != 1 || offset || capacity(1) != 8 || count(1) <= 8) return false;
    refresh_view();
    lv_obj_update_layout(lv_screen_active());
    lv_indev_t *input = lv_indev_create();
    lv_indev_set_type(input, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(input, read_touch);
    touch_point(input, 700, 300, true);
    touch_point(input, 500, 300, true);
    /* The drag previews the next bank without touching the shown cards. */
    int first = first_slot(1);
    lv_obj_t *shown_card = cards[first];
    bool preview = neighbor && neighbor_bank == 8 && lv_obj_get_x(page_body) == -200;
    peek_tiles[8] = (struct tile){.domain = "light", .name = "Next light"};
    preview = preview && feed("SHOW 1 8") && has_label(neighbor, "Next light") &&
              cards[first] == shown_card && !feed("SHOW 1 x");
    touch_point(input, 400, 300, false);
    bool ok = preview && waiting && page == 1 && offset == 8 && feed("+");
    refresh_view();
    /* The next bank slides in before the second swipe. */
    lv_tick_inc(450);
    lv_anim_refr_now();
    lv_obj_update_layout(lv_screen_active());
    touch_point(input, 300, 300, true);
    touch_point(input, 500, 300, true);
    touch_point(input, 600, 300, false);
    ok = ok && waiting && page == 1 && offset == 0 && feed("+");
    lv_indev_delete(input);
    lv_tick_inc(400);
    lv_anim_refr_now();
    refresh_view();
    return ok;
}

static lv_obj_t *find_dial(lv_obj_t *parent)
{
    for (uint32_t k = 0; k < lv_obj_get_event_count(parent); k++) {
        lv_event_cb_t cb = lv_event_dsc_get_cb(lv_obj_get_event_dsc(parent, k));
        if (cb == tile_dial || cb == preview_dial) return parent;
    }
    for (uint32_t i = 0; i < lv_obj_get_child_count(parent); i++) {
        lv_obj_t *found = find_dial(lv_obj_get_child(parent, i));
        if (found) return found;
    }
    return NULL;
}

/* A gauge in the swipe preview shows the next bank's value, not that of
 * the slot's tile on the page that is shown. */
static bool preview_dial_test(void)
{
    if (waiting) return false;
    page = 0;
    detail = -1;
    navigate_to(1);
    if (!feed("+") || page != 1 || offset || capacity(1) != 8 || count(1) <= 8) return false;
    refresh_view();
    lv_obj_update_layout(lv_screen_active());
    int slot = first_slot(1) + 8;
    struct tile shown = tiles[slot];
    /* The shown page's tile in that slot: a full gauge. */
    tiles[slot] = (struct tile){.domain = "sensor", .name = "Shown", .color = 0xff0000, .style = 16 << 17,
                                .features = {{.style = 16 << 17, .inline_count = -3, .inline_pos = 1000}}};
    lv_indev_t *input = lv_indev_create();
    lv_indev_set_type(input, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(input, read_touch);
    touch_point(input, 700, 300, true);
    touch_point(input, 500, 300, true);
    /* The preview's tile in the same slot: an empty gauge. */
    peek_tiles[8] = (struct tile){.domain = "sensor", .name = "Next", .color = 0xff0000, .style = 16 << 17,
                                  .features = {{.style = 16 << 17, .inline_count = -3, .inline_pos = 0}}};
    bool ok = neighbor && neighbor_bank == 8 && feed("SHOW 1 8");
    lv_obj_t *dial = ok ? find_dial(neighbor) : NULL;
    ok = ok && dial;
    if (ok) {
        int x = lv_obj_get_x(neighbor);
        lv_obj_set_x(neighbor, 0);
        lv_obj_set_hidden(page_body, true);
        lv_obj_update_layout(lv_screen_active());
        lv_refr_now(NULL);
        lv_area_t box;
        lv_obj_get_coords(dial, &box);
        int radius = LV_MIN(lv_area_get_height(&box) - 5, lv_area_get_width(&box) / 2 - 2);
        int width = LV_CLAMP(6, radius / 6, 15);
        const uint8_t *px = lv_display_get_buf_active(NULL)->data +
            ((box.y2 - 3 - radius + width / 2) * WIDTH + (box.x1 + box.x2) / 2) * 4;
        /* The track only, no red fill. */
        ok = px[2] < 0x80 && px[1] > 0x30;
        lv_obj_set_x(neighbor, x);
        lv_obj_set_hidden(page_body, false);
    }
    touch_point(input, 700, 300, false);
    lv_indev_delete(input);
    lv_tick_inc(450);
    lv_anim_refr_now();
    tiles[slot] = shown;
    memset(peek_tiles, 0, sizeof peek_tiles);
    if (waiting) ok = feed("+") && ok;
    refresh_view();
    return ok;
}

static bool back_path_test(void)
{
    if (waiting || !tab_count) return false;
    char jump[32];
    page = 0;
    detail = -1;
    snprintf(jump,sizeof jump,"JUMP 0 %d",tabs[0]);
    if (feed("JUMP 0") || !feed("JUMP 1 0") || waiting ||
        !feed(jump) || !waiting || page!=tabs[0] || !feed("+")) return false;
    page = 0;
    detail = -1;
    navigate_to(1);
    if (!feed("+")) return false;
    navigate_to(3);
    if (!feed("+")) return false;
    navigate_to(POWER_PAGE);
    if (!feed("+")) return false;
    navigate_to(3);
    if (!feed("+")) return false;
    navigate_to(1);
    if (!feed("+")) return false;
    navigate_to(-7);
    if (!feed("+") || page != 1 || offset != 8) return false;
    navigate_to(100 + first_slot(1) + 15);
    if (!feed("+")) return false;
    detail_actions = true;
    navigate_to(-3);
    if (!feed("+") || detail != HEADER_SLOT) return false;
    back_clicked(NULL);
    if (!feed("+") || detail != first_slot(1) + 15 || !detail_actions) return false;
    back_clicked(NULL);
    if (waiting || detail_actions || detail != first_slot(1) + 15) return false;
    back_clicked(NULL);
    if (!feed("+") || page != 1 || detail != -1 || offset != 8) return false;
    choice = 1;
    strcpy(code, "1234");
    back_clicked(NULL);
    if (*code || choice != -1 || result || waiting) return false;
    back_clicked(NULL);
    return result == -1 && !waiting;
}

/* A swipe preview of the climate page shows its first rooms, whichever
 * room was selected there before. */
static bool climate_preview_test(void)
{
    int saved_room = room, saved_count = counts[3];
    counts[3] = 8;
    memset(peek_tiles, 0, sizeof peek_tiles);
    /* HA sends the first five rooms for a preview. */
    for (int i = 0; i < 5; i++) {
        peek_tiles[i] = (struct tile){.domain = "climate", .icon = "thermostat", .pos = -1};
        snprintf(peek_tiles[i].name, sizeof peek_tiles[i].name, "Room %d", i);
    }
    room = CLIMATE_BASE + 6;
    neighbor_page = 3;
    neighbor = block(lv_screen_active(), 0, 0, PAGE_WIDTH, 516, BASE, 0);
    draw_neighbor();
    bool ok = has_label(neighbor, "Room 0") && has_label(neighbor, "Room 4") &&
              room == CLIMATE_BASE + 6;
    clear_neighbor();
    memset(peek_tiles, 0, sizeof peek_tiles);
    room = saved_room;
    counts[3] = saved_count;
    return ok;
}

static bool tile_content_test(void)
{
    char temperatures[] = "3 deg C / 5 / -1 deg C";
    degrees(temperatures);
    if (!EQ(temperatures,"3 °C / 5 / -1 °C")) return false;
    struct tile saved = tiles[0];
    lv_obj_t *readout = readouts[0];
    bool ok = true;
    for (int mask=0; mask<7; mask++) {
        tiles[0]=(struct tile){.domain="sensor",.name="Room",.value="12",.icon="temp",
            .hide_name=mask&1,.hide_icon=mask&2,
            .style=TILE_VERTICAL | (mask&4 ? TILE_HIDE_STATE : 0)};
        lv_obj_t *o=card(18,78,238,200,BLUE);
        render_tile(o,0,238,200,true,true);
        lv_obj_update_layout(o);
        int labels = mask&2 ? 0 : 1;
        lv_obj_t *name=lv_obj_get_child(o,labels);
        ok = ok && lv_obj_get_child_count(o)==(unsigned)(labels+2) &&
            lv_obj_is_hidden(name)==!!(mask&1) &&
            lv_obj_is_hidden(readouts[0])==!!(mask&4);
        if (mask==5) {
            lv_obj_t *icon=lv_obj_get_child(o,0);
            ok = ok && lv_obj_get_x(icon)==94 && lv_obj_get_y(icon)==75;
        }
        lv_obj_delete(o);
    }
    tiles[0]=saved;
    readouts[0]=readout;
    return ok;
}

static bool packed_grid_test(void)
{
    int saved_page=page;
    page=CUSTOM_FIRST;
    int first=first_slot(page);
    grid_cols[page]=grid_rows[page]=2;
    for (int j=0;j<4;j++) {
        int i=first+j;
        tiles[i]=(struct tile){.domain="sensor",.name="Room",.value="12",.style=j?0:1<<28};
        cards[i]=card(18+500*(j%2),78+219*(j/2),488,205,BLUE);
        styled_tile(cards[i],i,488,205);
    }
    pack_columns(4);
    lv_obj_update_layout(lv_screen_active());
    bool ok=lv_obj_get_y(cards[first+2])==78+84+14 && lv_obj_get_y(cards[first+3])==78+205+14;
    for (int j=0;j<4;j++) {
        lv_obj_delete(cards[first+j]);
        cards[first+j]=readouts[first+j]=NULL;
        tiles[first+j]=(struct tile){0};
    }
    grid_cols[page]=grid_rows[page]=0;
    page=saved_page;
    return ok;
}

/* The tab bar follows the pages whose condition holds. */
static bool tabs_test(void)
{
    int saved[PAGE_COUNT], count=tab_count;
    memcpy(saved,tabs,sizeof saved);
    bool ok=feed("TABS 03") && tab_count==2 && tabs[0]==0 && tabs[1]==3;
    ok=ok && !feed("TABS 2") && !feed("TABS 00") && !feed("TABS ") && tab_count==2;
    ok=ok && feed("TABS 013C") && tab_count==count && !memcmp(tabs,saved,count*sizeof *tabs);
    return ok;
}

/* A custom page whose condition no longer holds leaves the tab bar; the
 * panel, still on it, goes to the first tab. */
static bool hidden_page_test(void)
{
    int saved[PAGE_COUNT], count = tab_count, original_page = page, room_count = counts[CUSTOM_FIRST];
    memcpy(saved, tabs, sizeof saved);
    counts[CUSTOM_FIRST] = 1;
    bool ok = !waiting && ready && feed("TABS 7013C") && tab_count == count + 1;
    page = CUSTOM_FIRST;
    detail = -1;
    ok = ok && feed("TABS 013C") && tab_count == count;
    refresh_view();
    ok = ok && page == tabs[0] && detail < 0;
    if (waiting) ok = feed("+") && ok;
    counts[CUSTOM_FIRST] = room_count;
    memcpy(tabs, saved, sizeof saved);
    tab_count = count;
    if (page != original_page) {
        navigate_to(original_page);
        ok = feed("+") && ok;
    }
    refresh_view();
    return ok;
}

/* A turn is a slide of a whole detail, board or meter panel: it needs a
 * quarter of the panel's width, not just a page swipe's 70 pixels. */
static bool turn_threshold_test(void)
{
    if (turn.body) return false;
    lv_obj_t *body = block(lv_screen_active(), 18, 78, 988, 424, BASE, 0);
    bool ok = true;
    for (int distance = 200; distance <= 260; distance += 60) {
        turn.body = body;
        turn.next = block(lv_screen_active(), 1006, 78, 988, 424, BASE, 0);
        turn.width = 988;
        turn.direction = 1;
        turn.distance = -distance;
        turn.kind = SWIPE_CONTROL;
        turn.target = -1;
        detail_settle(true);
        ok = ok && turn.commit == (distance >= 988 / 4);
        detail_stop();
    }
    lv_obj_delete(body);
    return ok && !turn.body;
}

/* A board page turned by a swipe waits for Home Assistant's next board;
 * when it comes, the slide ends and the new board is shown in place. */
static bool board_turn_test(void)
{
    if (turn.body || dirty) return false;
    lv_obj_t *body = block(lv_screen_active(), 18, 78, 988, 424, BASE, 0);
    int serial = board_serial;
    turn.body = body;
    turn.origin = 18;
    turn.width = 988;
    turn.kind = SWIPE_LIST;
    turn.target = board_serial;
    turn.timeout = lv_timer_create(turn_timeout, 1800, NULL);
    lv_obj_set_x(body, -970);
    refresh_view();
    bool ok = turn.body == body;
    board_serial = serial + 1;
    refresh_view();
    lv_obj_update_layout(lv_screen_active());
    ok = ok && !turn.body && lv_obj_get_x(body) == 18;
    detail_stop();
    board_serial = serial;
    lv_obj_delete(body);
    return ok;
}

static bool design_test(void)
{
    if (!feed("DESIGN ON") || !feed("DESIGN 3 97 1 2\tCards\t") ||
        !feed("DESIGN 6\tFirst\t\t\t0") ||
        !feed("DESIGN SIDE 1 0 86dbfa bulb 0\tSecond\tLight") ||
        feed("DESIGN SIDE 1 8 86dbfa bulb 0\tInvalid\t") ||
        !feed("DESIGN SHOW")) return false;
    refresh_view();
    lv_obj_update_layout(lv_layer_top());
    lv_indev_t *input=lv_indev_create();
    lv_indev_set_type(input,LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(input,read_touch);
    touch_point(input,405,132,true);
    touch_point(input,200,132,true);
    lv_obj_update_layout(lv_layer_top());
    bool moving=design.adjacent && has_label(design.adjacent,"Second") &&
        lv_obj_get_x(design.sheet)==-205 && lv_obj_get_x(design.adjacent)==819;
    touch_point(input,200,132,false);
    lv_tick_inc(450);
    lv_anim_refr_now();
    lv_obj_update_layout(lv_layer_top());
    lv_indev_delete(input);
    if (!moving || design.pending || design.adjacent || lv_obj_get_x(design.sheet) ||
        !feed("DESIGN END")) return false;
    if (feed("DESIGN SHOW") || !feed("DESIGN ON") ||
        !feed("DESIGN 1 195 1 1\tDashboard\t") ||
        !feed("DESIGN 6\tHall\tLight\t\t0") || feed("DESIGN SHOW") ||
        !feed("DESIGN 7\tRoom\t\t48616c6c\t1") ||
        !feed("DESIGN SHOW")) return false;
    refresh_view();
    if (!design.layer || !design.rows[1].keyboard || !EQ(design.rows[1].seed,"Hall")) return false;
    lv_obj_send_event(lv_obj_get_child(design.layer,-1),LV_EVENT_CLICKED,NULL);
    refresh_view();
    if (design.keyboard!=7 || !EQ(edit_value,"Hall")) return false;
    design_text(NULL);
    edit_key[0]=0;
    if (!feed("DESIGN 2 67 1 1\tPreview\t") ||
        !feed("DESIGN 6\tLight\tOn\t\t0") ||
        !feed("DESIGN GRID 4 4") || feed("DESIGN GRID 5 0") ||
        !feed("DESIGN ICON 0 0088ff bulb") || !feed("DESIGN SHOW")) return false;
    refresh_view();
    return design.cols==4 && design.rows[0].color==0x0088ff &&
           feed("DESIGN END") && !design.layer;
}

static bool reconnect_test(void)
{
    int pair[2], saved = dup(0);
    if (saved < 0 || socketpair(AF_UNIX, SOCK_STREAM, 0, pair)) return false;
    if (dup2(pair[0], 0) < 0 || fcntl(0, F_SETFL, O_NONBLOCK)) return false;
    close(pair[0]);
    assist.enabled = true;
    if (!feed("ASSIST 2 0")) return false;
    assist_tick();
    if (!assist.timer || !assist.box) return false;
    strcpy(edit_key, "design");
    sound_state = talk_state = used = 1;
    payload.data = malloc(4);
    payload.size = 4;
    payload.received = 1;
    live_disconnect();
    if (live_loaded() || !live_step() || !offline_layer || !lv_obj_is_clickable(offline_layer) ||
        payload.data || used || sound_state || talk_state || assist.timer || assist.enabled ||
        *edit_key || design.enabled || tab_count) return false;
    live_reconnect();
    const char layout[] = "!E00000003000000:7:0060\n~7\tstar\tclock\nBOARD 7\n.\n";
    if (write(pair[1], layout, sizeof layout - 1) != sizeof layout - 1 ||
        !live_step() || !offline_layer || live_loaded()) return false;
    if (write(pair[1], "+\n", 2) != 2 || !live_step() || offline_layer ||
        !live_loaded() || page != 7 || tab_count != 1) return false;
    if (write(pair[1], "STOP\n", 5) != 5) return false;
    close(pair[1]);
    if (live_step() || result != -1) return false;
    live_disconnect();
    lv_obj_t *back = lv_obj_get_child(lv_obj_get_child(offline_layer, 0), 0);
    lv_obj_send_event(back, LV_EVENT_CLICKED, NULL);
    bool ok = !live_step() && result == -1;
    dup2(saved, 0);
    close(saved);
    return ok;
}

/* A reconnect in the other language names the tabs in that language. */
static bool language_test(void)
{
    reset_layout();
    bool ok = feed("!D10000000000000:0:0060") && EQ(pages[0], "Favoriten") &&
              EQ(pages[1], "Licht") && EQ(pages[6], "Kameras");
    reset_layout();
    ok = ok && feed("!E10000000000000:0:0060") && !german && EQ(pages[0], "Favorites") &&
         EQ(pages[1], "Lighting") && EQ(pages[6], "Cameras") && EQ(nav[1], "Lights");
    reset_layout();
    return ok;
}

static bool live_update_test(void)
{
    bool ok = feed("!E2G020000000010:013C:0060");
    ok = ok && feed("GRID 1 4 2");
    for (int i = 0; ok && i < 2; i++)
        ok = tile_line(i, "switch", "On") && tile_line(CLIMATE_BASE + i, "climate", "20 deg C");
    for (int i = 16; ok && i < 32; i++)
        ok = tile_line(i, "light", "On");
    ok = ok && tile_line(POWER_BASE, "sensor", "-") && feed("@\t12:00\tsun\t21 deg C") &&
         feed("$100\t-50\t0\t250" ENERGY_DAY) && feed("+");
    if (!ok)
        return false;
    refresh_view();
    mark(cards, COUNT);
    ok = feed("@\t12:01\tsun\t21 deg C") && feed(".") && !dirty && header_changed;
    refresh_view();
    ok = ok && kept(cards[0], cards) && kept(cards[1], cards) &&
         EQ(last_text(header_box), "12:01");
    ok = ok && tile_line(1, "switch", "Off") && dirty;
    refresh_view();
    ok = ok && kept(cards[0], cards) && !kept(cards[1], cards);

    page = 1;
    rebuild = dirty = true;
    refresh_view();
    mark(cards, COUNT);
    ok = ok && cards[23] && !cards[24] && tile_line(17, "light", "Off") &&
         tile_line(24, "light", "Off");
    refresh_view();
    ok = ok && kept(cards[16], cards) && !kept(cards[17], cards) && kept(cards[18], cards) &&
         !cards[24] && !changed[24];

    page = 3;
    rebuild = dirty = true;
    refresh_view();
    mark(cards, COUNT);
    ok = ok && cards[CLIMATE_BASE] && cards[CLIMATE_BASE + 1] && tile_line(CLIMATE_BASE + 1, "climate", "21 deg C");
    refresh_view();
    ok = ok && kept(cards[CLIMATE_BASE], cards) && !kept(cards[CLIMATE_BASE + 1], cards) &&
         tile_line(CLIMATE_BASE, "climate", "22 deg C");
    refresh_view();
    ok = ok && !kept(cards[CLIMATE_BASE], cards);

    page = POWER_PAGE;
    rebuild = dirty = true;
    refresh_view();
    lv_obj_t *meters[] = {power_box, power_values[0], power_values[1], power_values[3]};
    mark(meters, 4);
    ok = ok && power_box && feed("$1200\t-40\t0\t260" ENERGY_DAY) && !dirty;
    refresh_view();
    ok = ok && kept(power_box, meters) && kept(power_values[0], meters) &&
         kept(power_values[1], meters) && EQ(lv_label_get_text(power_values[0]), "1.20 kW") &&
         EQ(lv_label_get_text(power_values[3]), "260 W");
    /* Import instead of export changes the flow arrow: the meters are drawn again. */
    ok = ok && feed("$1200\t40\t0\t260" ENERGY_DAY);
    refresh_view();
    ok = ok && kept(power_box, meters) && !kept(power_values[1], meters) &&
         EQ(lv_label_get_text(power_values[1]), "40 W");
    /* All four readings are new objects; the old ones are gone. */
    meters[1] = power_values[0];
    meters[2] = power_values[1];
    meters[3] = power_values[3];
    mark(meters, 4);
    ok = ok && feed("@\t12:02\tsun\t21 deg C") && feed(".");
    refresh_view();
    ok = ok && kept(power_values[1], meters) && EQ(last_text(header_box), "12:02");
    ok = ok && feed("$empty");
    refresh_view();
    ok = ok && energy_empty && power_box && !feed("$0\t1");
    ok = ok && feed("$0\t1\t2\t3" ENERGY_DAY);
    refresh_view();
    ok = ok && !energy_empty && EQ(lv_label_get_text(power_values[3]), "3 W");
    ok = ok && !feed("$V1\t3") && !feed("$P0\t288\t1") && !feed("$F1\t-\t0\t-1\t10\tRoom");
    ok = ok && feed("$V15\t1") && feed("$C");
    refresh_view();
    ok = ok && !profile_loaded && energy_mode == 1;
    ok = ok && feed("$V15\t2") && feed("$F0\t-\t42\t1\t42\tRoom");
    refresh_view();
    ok = ok && flow_count == 1 && flow_rows[0].watts == 42;
    /* Charging and export point back to their box, imports into Home. */
    {
        int tx, ty;
        ok = ok && flow_tip(2, -50, &tx, &ty) == -1 && tx == 165 && ty == 88 + 2 * 102;
        ok = ok && flow_tip(0, 300, &tx, &ty) == 1 && tx == 375 && ty == 158;
        ok = ok && flow_tip(1, 0, &tx, &ty) == 0;
    }
    ok = ok && feed("$V15\t3") && feed("$B-1100\t50\t35\t-\t4200");
    refresh_view();
    ok = ok && gauges_loaded && gauges[0] == -1100 && gauges[3] == INT32_MIN;
    ok = ok && feed("$V15\t0");
    refresh_view();
    ok = ok && tab_scroll_test() && tab_bank_test() && page_swipe_test() && tile_gesture_test() && choice_test() && gauge_test() && stale_press_test() && compact_switch_test() && bank_swipe_test() && preview_dial_test() && back_path_test() && climate_preview_test() && climate_subtitle_test() && late_map_test() && tile_content_test() && packed_grid_test() && tabs_test() && hidden_page_test() && turn_threshold_test() && board_turn_test() && design_test();
    ok = ok && reconnect_test();
    alarm(0);
    return ok;
}

/* Decode one still from stdin as the live window would and print it. */
static int still_test(const char *width, const char *height)
{
    int w = atoi(width), h = atoi(height);
    size_t capacity = 2097152;
    payload.data = malloc(capacity);
    if (!payload.data || w <= 0 || h <= 0 || w > 1024 || h > 576)
        return 2;
    payload.size = fread(payload.data, 1, capacity, stdin);
    unsigned char *pixels = decode_still(w, h);
    free(payload.data);
    if (!pixels)
        return 1;
    printf("P6\n%d %d\n255\n", w, h);
    for (int i = 0; i < w * h * 3; i += 3) {
        putchar(pixels[i + 2]);
        putchar(pixels[i + 1]);
        putchar(pixels[i]);
    }
    free(pixels);
    return fflush(stdout) != 0;
}

static void flush(lv_display_t *d, const lv_area_t *area, uint8_t *pixels)
{
    (void)area;
    (void)pixels;
    lv_display_flush_ready(d);
}

static bool scaled;

/* A partial update must give the same screen as scaling the whole frame. */
static bool scale_test(void)
{
    static uint32_t source[WIDTH * HEIGHT], partial[SCREEN_WIDTH * SCREEN_HEIGHT],
        whole[SCREEN_WIDTH * SCREEN_HEIGHT];
    uint32_t seed = 1;
    for (int i = 0; i < WIDTH * HEIGHT; i++)
        source[i] = (seed = seed * 1103515245 + 12345) >> 8;
    scale_area(source, partial, SCREEN_WIDTH, 0, 0, WIDTH - 1, HEIGHT - 1);
    static const int areas[][4] = {{0, 0, 0, 0}, {1023, 599, 1023, 599}, {100, 37, 101, 38},
                                   {511, 0, 640, 599}, {0, 300, 1023, 300}, {7, 5, 9, 5}};
    for (size_t k = 0; k < sizeof areas / sizeof *areas; k++) {
        const int *a = areas[k];
        for (int y = a[1]; y <= a[3]; y++)
            for (int x = a[0]; x <= a[2]; x++)
                source[y * WIDTH + x] ^= 0x00a5c3e1;
        scale_area(source, partial, SCREEN_WIDTH, a[0], a[1], a[2], a[3]);
    }
    scale_area(source, whole, SCREEN_WIDTH, 0, 0, WIDTH - 1, HEIGHT - 1);
    if (memcmp(partial, whole, sizeof whole))
        return false;
    /* A flat area stays flat: the filter weights sum to one. */
    for (int i = 0; i < WIDTH * HEIGHT; i++)
        source[i] = 0x336699;
    scale_area(source, whole, SCREEN_WIDTH, 0, 0, WIDTH - 1, HEIGHT - 1);
    for (int i = 0; i < SCREEN_WIDTH * SCREEN_HEIGHT; i++)
        if (whole[i] != 0xff336699)
            return false;
    return true;
}


/* The picture as the station's 800 x 480 screen shows it. */
static void write_scaled(const uint8_t *pixels)
{
    static uint32_t screen[SCREEN_WIDTH * SCREEN_HEIGHT];
    scale_area((const uint32_t *)pixels, screen, SCREEN_WIDTH, 0, 0, WIDTH - 1, HEIGHT - 1);
    printf("P6\n%d %d\n255\n", SCREEN_WIDTH, SCREEN_HEIGHT);
    for (int i = 0; i < SCREEN_WIDTH * SCREEN_HEIGHT; i++) {
        putchar(screen[i] >> 16 & 255);
        putchar(screen[i] >> 8 & 255);
        putchar(screen[i] & 255);
    }
}

static void write_image(const uint8_t *pixels)
{
    printf("P6\n%d %d\n255\n", WIDTH, HEIGHT);
    for (int i = 0; i < WIDTH * HEIGHT * 4; i += 4) {
        putchar(pixels[i + 2]);
        putchar(pixels[i + 1]);
        putchar(pixels[i]);
    }
}

/* One overview from the normal initialization and state stream. */
static int preview(lv_display_t *display, const uint8_t *pixels, bool expanded, bool editing)
{
    char row[sizeof buffer];
    while (fgets(row,sizeof row,stdin)) {
        char *end = strchr(row,'\n');
        if (!end) return 22;
        *end = 0;
        bool done = EQ(row,"+");
        /* Preview only: open another page, as a tap on its tab would. */
        if (!strncmp(row, "SHOW ", 5)) {
            int j = 0;
            while (j < tab_count && tabs[j] != atoi(row + 5)) j++;
            if (j == tab_count) return 34;
            show_tab(j);
            page = tabs[j];
            continue;
        }
        if (expanded && !strncmp(row,"MAP ",4) && page>=0) detail=first_slot(page);
        if (!line(row)) return 23;
        if (done) {
            if (expanded || editing) detail = first_slot(page);
            if (editing) {
                int i=0;
                while (i<control_count && controls[i].label[0]!='=') i++;
                if (i==control_count) return 32;
                begin_edit(controls[i].key,controls[i].label+1,&controls[i].spec);
                if (!*edit_key) return 33;
            }
            refresh_view();
            lv_refr_now(display);
            if (board >= 0) {
                if (!fgets(row, sizeof row, stdin) || !strchr(row, '\n')) return 29;
                *strchr(row, '\n') = 0;
                if (!line(row) || payload.codec != 'B' || !payload.size ||
                    fread(payload.data, 1, payload.size, stdin) != payload.size) return 30;
                camera_packet();
                free(payload.data);
                payload.data = NULL;
                payload.size = 0;
                if (!pictures[first_slot(page) % 16].image.data) return 31;
                lv_refr_now(display);
            }
            if (scaled) write_scaled(pixels);
            else write_image(pixels);
            return fflush(stdout) != 0;
        }
    }
    return 26;
}

static bool choose_first(lv_indev_t *input, lv_obj_t *card)
{
    for (uint32_t j=0;j<lv_obj_get_child_count(card);j++) {
        lv_obj_t *picker=lv_obj_get_child(card,j);
        if (!lv_obj_check_type(picker,&lv_dropdown_class) || !lv_dropdown_is_open(picker)) continue;
        lv_obj_t *list=lv_dropdown_get_list(picker);
        lv_obj_update_layout(list);
        lv_area_t box;
        lv_obj_get_coords(list,&box);
        tap_at(input,(box.x1+box.x2)/2,box.y1+17,40);
        return !lv_dropdown_is_open(picker);
    }
    return false;
}

/* Exercise the same parser and both layouts as the live session, offline. */
static int check_tiles(lv_display_t *display, bool touch, bool feature)
{
    char row[sizeof buffer];
    unsigned views = 0;
    if (!feed("!E10000000000000:0:0060")) return 21;
    while (fgets(row, sizeof row, stdin)) {
        char *end = strchr(row, '\n');
        if (!end) return 22;
        *end = 0;
        bool complete = EQ(row, "+");
        if (!line(row)) return 23;
        if (!complete) continue;
        detail = -1;
        refresh_view();
        lv_refr_now(display);
        if (!cards[0] || lv_obj_get_width(cards[0]) <= 0) return 24;
        if (feature) {
            lv_area_t box;
            lv_obj_get_coords(cards[0], &box);
            int kind = tile_feature(&tiles[0]);
            int x = (box.x1 + box.x2) / 2;
            if (kind == 2 || kind == 9) x = box.x2 - 43;
            if (kind == 16 && tiles[0].features[0].inline_count > 0) x = box.x1+20+(lv_area_get_width(&box)-40)/(2*tiles[0].features[0].inline_count);
            if (kind == 3 || kind == 13 || (kind==16 && tiles[0].features[0].inline_count<0)) x = box.x1 + lv_area_get_width(&box) / 4;
            lv_indev_t *input = lv_indev_create();
            lv_indev_set_type(input, LV_INDEV_TYPE_POINTER);
            lv_indev_set_read_cb(input, read_touch);
            waiting = false;
            if (tiles[0].features[1].style) {
                tap_at(input,x,box.y2-81,40);
                if (tiles[0].features[0].dropdown && !choose_first(input,cards[0])) return 27;
                tap_at(input,x,box.y2-28,40);
                if (tiles[0].features[1].dropdown && !choose_first(input,cards[0])) return 28;
                for (int n=0;n<2;n++) {
                    lv_obj_delete(cards[0]);
                    cards[0]=card(18,78,238,95,0);
                    styled_tile(cards[0],0,238,95);
                    lv_refr_now(display);
                    tap_at(input,n?104:216,148,40);
                    if (!alternate[0]) return 25;
                    if (n && tiles[0].features[1].dropdown && !choose_first(input,cards[0])) return 29;
                }
                alternate[0]=false;
            } else tap_at(input, x, box.y2 - 37, 40);
            lv_indev_delete(input);
            waiting = false;
            views++;
            continue;
        }
        if (touch) {
            lv_area_t box;
            lv_obj_get_coords(cards[0], &box);
            lv_indev_t *input = lv_indev_create();
            lv_indev_set_type(input, LV_INDEV_TYPE_POINTER);
            lv_indev_set_read_cb(input, read_touch);
            waiting = false;
            bool vertical = tiles[0].style & TILE_VERTICAL;
            int y = (box.y1 + box.y2) / 2 - (tile_feature(&tiles[0]) ? 30 : 0);
            int icon_x = vertical ? (box.x1 + box.x2) / 2 : box.x1 + 41;
            int icon_y = y - (vertical ? 32 : 0);
            int x = box.x1 + 105;
            /* The fixture selects exactly one gesture for navigation. */
            for (int gesture = 0; gesture < 6; gesture++) {
                if (tile_command(tiles[0].style, gesture) != 1) continue;
                int tx = gesture >= 3 ? icon_x : x;
                int ty = gesture >= 3 ? icon_y : y;
                tap_at(input, tx, ty, gesture % 3 == 1 ? 520 : 40);
                if (gesture % 3 == 2) {
                    if (waiting || !tap.timer) return 28;
                    tap_at(input, tx, ty, 40);
                }
                break;
            }
            lv_indev_delete(input);
            if (!waiting || detail != 0) return 27;
            waiting = false;
        } else detail = 0;
        dirty = rebuild = true;
        refresh_view();
        lv_refr_now(display);
        if (!lv_obj_get_child_count(lv_screen_active())) return 25;
        camera_reset();
        views++;
    }
    printf("%u\n", views);
    return ferror(stdin) || !views ? 26 : 0;
}

/* Replay input against the real widgets and return their wire commands. */
static int design_input(lv_display_t *display)
{
    char row[sizeof buffer];
    lv_indev_t *input = lv_indev_create();
    lv_indev_set_type(input, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(input, read_touch);
    while (fgets(row, sizeof row, stdin)) {
        char *end = strchr(row, '\n');
        if (!end) return 22;
        *end = 0;
        int x, y, dx, dy;
        if (EQ(row,"RENDER")) { refresh_view(); lv_refr_now(display); continue; }
        if (EQ(row,"SETTLE")) {
            for (int j=0;j<90;j++) { lv_tick_inc(16); lv_anim_refr_now(); }
            lv_refr_now(display);
            continue;
        }
        if (EQ(row,"SCROLL")) {
            if (!browser.view) return 24;
            printf("Y %d\n",lv_obj_get_scroll_y(browser.view));
            fflush(stdout);
            continue;
        }
        if (sscanf(row, "TOUCH %d %d %d %d", &x, &y, &dx, &dy) == 4) {
            refresh_view();
            lv_refr_now(display);
            touch_point(input, x, y, true);
            lv_tick_inc(40);
            if (dx != x || dy != y) touch_point(input, dx, dy, true);
            touch_point(input, dx, dy, false);
            refresh_view();
            lv_refr_now(display);
        } else if (!line(row)) return 23;
    }
    lv_indev_delete(input);
    alarm(0);
    return result > 0 ? result : 0;
}

static int headless(const char *arg, bool scale)
{
    lv_display_t *d = lv_display_create(WIDTH, HEIGHT);
    uint8_t *pixels = malloc(WIDTH * HEIGHT * 4);
    if (!pixels)
        return 1;
    lv_display_set_buffers(d, pixels, NULL, WIDTH * HEIGHT * 4, LV_DISPLAY_RENDER_MODE_FULL);
    lv_display_set_flush_cb(d, flush);
    scaled = scale;
    int rc = 0;
    if (!strcmp(arg, "--test")) {
        int flags = fcntl(0, F_GETFL);
        if (!live_start(true) || strcmp(decoder->h264, "imxvpudec_h264") ||
            !strstr(decoder->plugins, "/libgstimx2d.so,") ||
            strcmp(decoder->jpeg_input, "jpegparse") ||
            !strstr(decoder->plugins, "/libgstjpegformat.so") ||
            !live_start(false) || strcmp(decoder->h264, "imxvpudec") ||
            strcmp(decoder->jpeg_input, "image/jpeg") || strstr(decoder->plugins, "/libgstjpegformat.so") ||
            !strstr(decoder->plugins, "/libgstimxipu.so,"))
            return 1;
        fcntl(0, F_SETFL, flags);
    }
    if (!strcmp(arg, "--preview") || !strcmp(arg, "--detail") || !strcmp(arg,"--entry"))
        rc = preview(d, pixels, !strcmp(arg, "--detail"), !strcmp(arg,"--entry"));
    else if (!strcmp(arg, "--check-tiles") || !strcmp(arg, "--check-taps"))
        rc = check_tiles(d, !strcmp(arg, "--check-taps"), false);
    else if (!strcmp(arg, "--design-input"))
        rc = design_input(d);
    else if (!strcmp(arg, "--check-feature"))
        rc = check_tiles(d, false, true);
    else if (!strcmp(arg, "--test"))
        rc = idle_test() && theme_test() && scale_test() && video_rect_test() && umlaut_test() && light_and_dial_test() && light_drag_test() && sensor_list_test() && agenda_swipe_test() &&
             camera_buffer_test(pixels) && map_zoom_test(pixels) && map_pan_test() &&
             camera_sound_test(false) &&
             camera_sound_test(true) && camera_talk_test() && assist_test() && fullscreen_test(pixels, false) &&
             fullscreen_test(pixels, true) && edit_wheel_test() && visit_layout_test() && language_test() && live_update_test() ? panel_test()
                                                                                       : 20;
    else {
        panel_show(arg[0] - '0');
        lv_refr_now(d);
        if (scaled) write_scaled(pixels);
        else write_image(pixels);
        rc = fflush(stdout) != 0;
    }
    lv_display_delete(d);
    free(pixels);
    return rc;
}

int main(int argc, char **argv)
{
    lv_init();
    if (argc == 4 && !strcmp(argv[1], "--still"))
        return still_test(argv[2], argv[3]);
    if (argc == 2 && (!strcmp(argv[1], "--design-input") || !strcmp(argv[1], "--entry") || !strcmp(argv[1], "--detail") || !strcmp(argv[1], "--preview") || !strcmp(argv[1], "--check-feature") || !strcmp(argv[1], "--check-taps") || !strcmp(argv[1], "--check-tiles") || !strcmp(argv[1], "--test") ||
                      (strlen(argv[1]) == 1 && argv[1][0] >= '0' && argv[1][0] <= '2')))
        return headless(argv[1], false);
    /* A demo page or a preview stream at the station's screen size. */
    if (argc == 3 && !strcmp(argv[1], "--scaled") &&
        (!strcmp(argv[2], "--preview") || (strlen(argv[2]) == 1 && argv[2][0] >= '0' && argv[2][0] <= '2')))
        return headless(argv[2], true);
    return 2;
}
