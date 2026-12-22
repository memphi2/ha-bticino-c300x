/* Expanded card controls. The label is presentation only, never a service argument. */
struct control {
    char key[11], label[49];
    struct editor_spec spec;
    int color, pos, low, high, actual;
    bool selected;
};
static struct control incoming[8], controls[8], shown[8];
static int next_count = -1, next_page, next_pages;
static lv_obj_t *secondary_value;
static bool digits(const char *s, int max);

static bool hex_code(const char *s, size_t n)
{
    return strlen(s) == n && strspn(s, "0123456789abcdef") == n;
}

static bool control_line(char *s)
{
    if (!*s) {
        next_wheel = (struct light_color){0};
        next_track = (struct playback){0};
        next_count = next_page = 0;
        next_pages = 1;
        return true;
    }
    if (next_count < 0 || next_count >= 8)
        return false;
    if (*s == '^') {
        char *page = strsep(&s, " ") + 1;
        if (next_count || next_pages != 1 || !s || !digits(page, 6) || !digits(s, 6))
            return false;
        next_page = atoi(page);
        next_pages = atoi(s);
        return next_pages > 1 && next_page < next_pages;
    }
    if (*s == '@') return next_count == 0 && !next_wheel.enabled && wheel_line(s + 1);
    if (*s == '~') return next_count == 0 && !next_track.duration && playback_line(s + 1);
    char *f[8];
    for (int j = 0; j < 8; j++) {
        f[j] = strsep(&s, "\t");
        if (!f[j] || !*f[j])
            return false;
    }
    struct editor_spec spec={0};
    if (f[1][0]=='=') {
        if (!s || !parse_entry(s,&spec)) return false;
    } else if (s) return false;
    if ((!EQ(f[0], "-") && !hex_code(f[0], 10)) || strlen(f[1]) > 48 || (!EQ(f[2], "0") && !EQ(f[2], "1")) ||
        (!EQ(f[3], "-") && !hex_code(f[3], 6)) || (!EQ(f[4], "-1") && !digits(f[4], 4)) ||
        !digits(f[5], 5) || !digits(f[6], 5) || (!EQ(f[7], "-1") && !digits(f[7], 5)))
        return false;
    struct control *c = &incoming[next_count++];
    c->spec=spec;
    strcpy(c->key, f[0]);
    strcpy(c->label, f[1]);
    c->selected = EQ(f[2], "1");
    c->color = EQ(f[3], "-") ? -1 : (int)strtol(f[3], NULL, 16);
    c->pos = atoi(f[4]);
    c->low = atoi(f[5]);
    c->high = atoi(f[6]);
    c->actual = atoi(f[7]);
    return c->pos <= 1000 &&
           (!c->high ? !c->low && c->pos == -1 : next_count == 1 && c->low < c->high);
}

static void request_control_page(int target)
{
    if (target >= 0 && target < control_pages && !waiting && detail >= 0 &&
        (printf("L %d %d\n", detail, target) < 0 || fflush(stdout)))
        finish(8);
}

static void turn_page(lv_event_t *e)
{
    request_control_page(arg(e));
}

static void swipe_controls(int dir)
{
    request_control_page(controls_page + dir);
}

static void display_value(const struct control *c, int pos)
{
    char s[32] = "--";
    if (pos >= 0)
        snprintf(s, sizeof s, "%d%s",
                 pos == c->pos ? c->actual : c->low + ((c->high - c->low) * pos + 500) / 1000,
                 c->high > 100 ? " K" : "%");
    lv_label_set_text(secondary_value, s);
}
static void send_control(lv_event_t *e)
{
    if (waiting || detail < 0)
        return;
    const struct control *c = &shown[arg(e)];
    if (c->label[0]=='=') {
        begin_edit(c->key,c->label+1,&c->spec);
        return;
    }
    int rc;
    if (c->high) {
        int pos = lv_slider_get_value(lv_event_get_target_obj(e));
        display_value(c, pos);
        if (EQ(tiles[detail].domain, "light") ? !light_update(e, pos, c->pos) :
            (lv_event_get_code(e) != LV_EVENT_RELEASED || pos == c->pos))
            return;
        rc = printf("%d ?%s %d\n", detail, c->key, pos);
    } else
        rc = printf("%d ?%s\n", detail, c->key);
    if (rc < 0 || fflush(stdout))
        finish(8);
}

static void render_controls(const struct tile *t)
{
    int color = accent(t);
    lv_obj_t *o = card(519, 78, 487, 424, color);
    const char *title = EQ(t->domain, "plant")          ? TR("Readings", "Messwerte")
                        : EQ(t->domain, "calendar")       ? TR("Add event", "Neuer Termin")
                        : EQ(t->domain, "todo")          ? TR("Tasks", "Aufgaben")
                        : EQ(t->domain, "light")          ? TR("Light settings", "Licht")
                        : EQ(t->domain, "cover")        ? TR("Slats", "Lamellen")
                        : EQ(t->domain, "water_heater") ? TR("Hot water", "Warmwasser")
                        : EQ(t->domain, "climate")      ? TR("Room settings", "Raumklima")
                        : EQ(t->domain, "fan")          ? TR("Fan settings", "Ventilator")
                        : EQ(t->domain, "media_player") ? TR("Playback", "Wiedergabe")
                                                        : TR("Controls", "Bedienung");
    heading(o, 24, 24, 260, title, F(24));
    /* A slider occupies both columns. Keep press targets stable until redraw. */
    int extra = controls[0].high ? 1 : 0;
    int pages = control_pages;
    if (pages > 1) {
        detail_surface(o);
        bind_swipe(o, SWIPE_CONTROL);
        char s[32];
        snprintf(s, sizeof s, "%d / %d", controls_page + 1, pages);
        center(o, 336, 27, 73, s, WHITE, F(18));
        for (int k = 0; k < 2; k++) {
            int next = controls_page + (k ? 1 : -1);
            if (next < 0 || next >= pages)
                continue;
            lv_obj_t *b = block(o, 284 + k * 126, 13, 52, 52, 0x354052, 18);
            center(b, 0, 14, 52, k ? LV_SYMBOL_RIGHT : LV_SYMBOL_LEFT, WHITE, F(20));
            click(b, turn_page, next);
        }
    }
    for (int slot = 0; slot < 8; slot++) {
        int idx = slot;
        if (idx > 0)
            idx -= extra;
        if (idx >= control_count)
            break;
        struct control *c = &shown[slot];
        *c = controls[idx];
        if (c->high) {
            text(o, 26, 79, 300, c->label, WHITE, F(18));
            secondary_value = text(o, 326, 79, 134, "", color, F(18));
            lv_obj_set_style_text_align(secondary_value, LV_TEXT_ALIGN_RIGHT, 0);
            display_value(c, c->pos);
            lv_obj_t *bar = track_bar(o, 33, 119, 419, c->pos < 0 ? 0 : c->pos, color);
            lv_obj_add_event_cb(bar, send_control, LV_EVENT_VALUE_CHANGED, NULL);
            lv_obj_add_event_cb(bar, send_control, LV_EVENT_RELEASED, NULL);
            slot++;
            continue;
        }
        lv_obj_t *b = block(o, 20 + 229 * (slot % 2), 78 + 83 * (slot / 2), 217, 70,
                            c->selected ? color : 0x303b4b, 16);
        if (pages > 1) bind_swipe(b, SWIPE_CONTROL);
        if (!EQ(c->key, "-")) click(b, send_control, slot);
        int ink = c->selected ? selected_ink(color) : WHITE;
        char label[sizeof c->label];
        strcpy(label, c->label);
        char *sep = strstr(label, " / ");
        if (EQ(t->domain, "calendar") && c->label[0] == '=') {
            center(b, 5, 22, 207, idx == 0 ? TR("One hour", "Eine Stunde") :
                    idx == 1 ? TR("All day", "Ganztägig") : TR("Start and end", "Start und Ende"), ink, F(20));
        } else if (c->color >= 0) {
            block(b, 17, 17, 36, 36, c->color, 18);
            text(b, 69, 23, 138, c->label, ink, F(20));
        } else if (sep) {
            *sep = 0;
            text(b, 16, 9, 185, label + (label[0] == '='), c->selected ? ink : MUTED, F(16));
            char *value = sep + 3;
            if (*value >= 'a' && *value <= 'z')
                *value -= 'a' - 'A';
            text(b, 16, 33, 185, value, ink, F(18));
        } else {
            const char *title = c->label + (c->label[0]=='=');
            lv_point_t bounds;
            lv_text_get_size(&bounds, title, F(18), 0, 0, 207, LV_TEXT_FLAG_NONE);
            int height = LV_MIN(bounds.y, 2 * lv_font_get_line_height(F(18)));
            lv_obj_t *caption = center(b, 5, (70 - height) / 2, 207, title, ink, F(18));
            lv_obj_set_height(caption, height + 2);
        }
    }
}
