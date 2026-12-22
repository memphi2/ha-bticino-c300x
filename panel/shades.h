/* A cover moves down from the top. HA reports the free opening below it. */
struct blind {
    lv_obj_t *slats, *handle;
    int start_y, start_pos, pos, height;
};
static struct blind blinds[4];

static void blind_position(int i, int percent)
{
    struct blind *b = &blinds[i % 4];
    int edge = (b->height - 24) * (100 - percent) / 100;
    lv_obj_set_height(b->slats, edge + 12);
    lv_obj_set_y(b->handle, edge);
    char value[12];
    snprintf(value, sizeof value, "%d%%", percent);
    lv_label_set_text(readouts[i], value);
    b->pos = percent;
}

static void blind_drag(lv_event_t *e)
{
    int i = arg(e);
    struct blind *b = &blinds[i % 4];
    if (waiting || !lv_indev_active() || tiles[i].pos < 0) return;
    lv_point_t pt;
    lv_indev_get_point(lv_indev_active(), &pt);
    lv_event_code_t event = lv_event_get_code(e);
    if (event == LV_EVENT_PRESSED) {
        b->start_y = pt.y;
        b->start_pos = b->pos;
        return;
    }
    int dy = pt.y - b->start_y;
    int target = b->start_pos - (int)lround(dy * 100.0 / (b->height - 24));
    if (abs(dy) < 5) {
        target = b->start_pos;
        if (event == LV_EVENT_RELEASED) {
            lv_area_t box;
            lv_obj_get_coords(lv_event_get_target_obj(e), &box);
            int y = pt.y - box.y1 - 12;
            if (abs(y - (100 - target) * (b->height - 24) / 100) > 14)
                target = 100 - (int)lround(y * 100.0 / (b->height - 24));
        }
    }
    target = LV_CLAMP(0, target, 100);
    if (target != b->pos) blind_position(i, target);
    if (event == LV_EVENT_RELEASED) {
        int actual = (tiles[i].pos + 5) / 10;
        if (target != actual && (printf("%d set %d\n", i, target * 10) < 0 || fflush(stdout)))
            finish(8);
        blind_position(i, actual);
    }
}

static void blind_view(lv_obj_t *o, int i, int width, bool expanded)
{
    struct tile *t = &tiles[i];
    int color = accent(t), h = expanded ? 354 : 161, w = expanded ? 165 : 116;
    int x = width - w - (expanded ? 37 : 22);
    int left = x - 20;
    heading(o, 79, 29, left - 83, t->name, expanded ? F(24) : F(20));
    readouts[i] = text(o, 25, expanded ? 112 : 83, left - 30, t->status, WHITE,
                       expanded ? F(48) : F(24));
    if (expanded) {
        text(o, 26, 186, left - 30, t->status, color, F(20));
        if (!EQ(t->extra, "-")) text(o, 26, 220, left - 30, t->extra, MUTED, F(18));
    }
    int size = expanded ? 64 : 48, pitch = size + 22;
    const char *glyph[] = {LV_SYMBOL_UP, LV_SYMBOL_STOP, LV_SYMBOL_DOWN};
    for (int k = 0; k < 3; k++)
        key(o, 26 + k * pitch, expanded ? 313 : 134, size, glyph[k], i, 3 + k);

    struct blind *b = &blinds[i % 4];
    b->height = h;
    lv_obj_t *rail = block(o, x, expanded ? 34 : 21, w, h, 0x121e2c, 23);
    lv_obj_set_style_clip_corner(rail, true, 0);
    b->slats = block(rail, 0, 0, w, h, color, 0);
    for (int y = 13; y < h; y += expanded ? 18 : 13)
        lv_obj_set_style_bg_opa(block(b->slats, 0, y, w, 2, BASE, 0), 50, 0);
    b->handle = block(rail, 0, 0, w, 24, color, 12);
    block(b->handle, (w - 48) / 2, 10, 48, 4, BASE, 2);
    blind_position(i, (t->pos + 5) / 10);
    lv_obj_set_clickable(rail, true);
    lv_obj_set_press_lock(rail, true);
    lv_obj_add_event_cb(rail, blind_drag, LV_EVENT_PRESSED, (void *)(intptr_t)i);
    lv_obj_add_event_cb(rail, blind_drag, LV_EVENT_PRESSING, (void *)(intptr_t)i);
    lv_obj_add_event_cb(rail, blind_drag, LV_EVENT_RELEASED, (void *)(intptr_t)i);
}
