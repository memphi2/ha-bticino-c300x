static void compact(int i, int extra)
{
    struct tile *t = &tiles[i];
    int c = accent(t);
    int n = page == VISITOR_PAGE && visit_total > 4 ? 4 : count(page), columns = n <= 2 ? n : n <= 4 ? 2 : n <= 6 ? 3 : 4;
    int pitch = 1000 / columns, w = pitch - 12;
    int grow = n <= 2 ? 219 + extra : 0;
    int x = 18 + pitch * ((i % 8) % columns), top_y = 78 + (219 + extra) * ((i % 8) / columns);
    int h = 205 + extra + grow;
    if (capacity(page)) {
        int pos = i - first_slot(page) - offset;
        int cell_w = 1000 / grid_cols[page], cell_h = (438 + 2*extra) / grid_rows[page];
        x = 18 + cell_w * (pos % grid_cols[page]);
        top_y = 78 + cell_h * (pos / grid_cols[page]);
        w = cell_w - 12;
        h = cell_h - 14;
    }
    if ((page == CAMERA_PAGE || page == VISITOR_PAGE) && n == 3) {
        /* One large first camera and two stacked previews. */
        int slot = i % 8;
        x = slot ? 614 : 18;
        top_y = 78 + (slot == 2 ? 219 + extra : 0);
        w = slot ? 392 : 584;
        if (!slot)
            h = 424 + 2 * extra;
    }
    lv_obj_t *o = card(x, top_y, w, h, c);
    cards[i] = o;
    if (page == VISITOR_PAGE && visit_strip) {
        lv_obj_set_parent(o, visit_strip);
        lv_obj_set_y(o, 2 + ((offset+visit_relative(i%8))/2)*visit_pitch);
    }
    pictures[i%16].widget=pictures[i%16].label=NULL;
    if (t->style || (capacity(page) && page != 1 && page != 2 && !PICTURE(t->domain) && !EQ(t->domain,"empty"))) {
        styled_tile(o,i,w,h);
        return;
    }
    if (PICTURE(t->domain) && !unavailable(t)) {
        click(o,navigate,100+i);
        camera_view(o, i, w, h, false);
        return;
    }
    if (EQ(t->domain, "empty") || (capacity(page) && unavailable(t))) {
        center(o, 20, h / 2 - 12, w - 40, t->name, MUTED, F(20));
        return;
    }
    bool active = !unavailable(t) && (EQ(t->raw,"on") || EQ(t->raw,"playing")
        || EQ(t->raw,"open") || EQ(t->raw,"unlocked") || EQ(t->raw,"triggered")
        || EQ(t->raw,"mowing") || EQ(t->raw,"cleaning") || EQ(t->raw,"home") || EQ(t->raw,"active") || !strncmp(t->raw,"armed_",6));
    lv_obj_set_style_bg_grad_dir(o, LV_GRAD_DIR_NONE, 0);
    lv_obj_set_style_bg_color(o, lv_color_mix(lv_color_hex(c), lv_color_hex(BASE),
                              active ? 37 : 9), 0);
    lv_obj_set_style_border_color(o, active ?
        lv_color_mix(lv_color_hex(c), lv_color_hex(BASE), 108) : lv_color_hex(0x374150), 0);
    badge(o, 18, 14 + extra / 4, t);
    lv_point_t bounds;
    lv_text_get_size(&bounds, t->name, F(16), 0, 0, w - 42, LV_TEXT_FLAG_NONE);
    if (bounds.y > lv_font_get_line_height(F(16))) {
        for (int dx = 0; dx <= 1; dx++) {
            lv_obj_t *name = text(o, 20 + dx, 66 + extra / 2, w - 42, t->name, WHITE, F(16));
            lv_obj_set_style_text_line_space(name, 0, 0);
            lv_obj_set_height(name, 2 * lv_font_get_line_height(F(16)));
        }
    } else {
        heading(o, 20, 77 + extra / 2, w - 40, t->name, w > 300 ? F(20) : F(18));
    }
    if (unavailable(t)) {
        text(o, 20, 110 + extra / 2, w - 40, t->status, MUTED, F(18));
        return;
    }
    click(o, navigate, 100 + i);
    if (t->mask & 1)
        toggle(o, w - 72, 23 + extra / 4, i);
    else
        symbol(o, w - 48, 27 + extra / 4, 21, MUTED, "arrow");
    char s[164];
    subtitle(t, s, sizeof s);
    if (EQ(t->domain, "sensor")) {
        text(o, 20, 110 + extra / 2, w - 40, t->value, c,
             fit(t->value, w - 40, grow ? F(48) : F(32)));
        if (hourly(i) || (history[i].count > 1 && !EQ(t->raw, "-"))) {
            struct chart *p = hourly(i);
            if (grow && p) {
                char caption[80];
                snprintf(caption, sizeof caption, "%s   /   %d h   /   %d/%d",
                         p->energy ? TR("Energy change", "Energiebilanz")
                                   : TR("Mean", "Mittelwert"),
                         p->hours, p->valid, p->count);
                text(o, 21, 184 + extra / 2, w - 42, caption, MUTED, F(16));
            }
            trend(o, 20, (grow ? 228 : 154) + extra / 2, w - 42, (grow ? 158 : 33) + extra / 2, i);
        } else if (!EQ(t->extra, "-"))
            text(o, 20, 174 + extra, w - 42, t->extra, MUTED, F(16));
        return;
    }
    int y = 145 + extra + grow;
    bool adjustable = (EQ(t->domain, "light") || EQ(t->domain, "fan")) && t->pos >= 0;
    bool shade = (EQ(t->domain, "valve") || EQ(t->domain, "cover")) && !EQ(t->icon, "garage") && !EQ(t->icon, "door");
    if (shade && t->pos >= 0)
        snprintf(s, sizeof s, "%s  /  %d%%", t->status, (t->pos + 5) / 10);
    readouts[i] = text(o, 20, 108 + extra / 2, w - 40, s, c, fit(s, w - 40, grow ? F(24) : F(18)));
    if (adjustable) {
        slider(o, 26, y + 9, w - 52, i, c);
    } else if (THERMAL(t->domain) && (!EQ(t->current, "-") || (t->mask & 6))) {
        key(o, 20, y, 42, LV_SYMBOL_MINUS, i, 1);
        key(o, w - 62, y, 42, LV_SYMBOL_PLUS, i, 2);
        if (!EQ(t->current, "-")) {
            snprintf(s, sizeof s, "%s°", t->current);
            center(o, 67, y + 7, w - 134, s, WHITE, F(24));
        }
    } else if (EQ(t->domain, "media_player") && (t->mask & 70)) {
        key(o, 25, y, 42, LV_SYMBOL_PREV, i, 1);
        key(o, w / 2 - 21, y, 42, EQ(t->raw, "playing") ? LV_SYMBOL_PAUSE : LV_SYMBOL_PLAY, i, 6);
        key(o, w - 67, y, 42, LV_SYMBOL_NEXT, i, 2);
    } else if (shade && (t->mask & 56)) {
        key(o, 25, y, 42, LV_SYMBOL_UP, i, 3);
        key(o, w / 2 - 21, y, 42, LV_SYMBOL_STOP, i, 4);
        key(o, w - 67, y, 42, LV_SYMBOL_DOWN, i, 5);
    } else if (!EQ(t->extra, "-")) {
        lv_obj_t *info = block(o, 18, y, w - 36, 40, c, 20);
        lv_obj_set_style_bg_opa(info, 18, 0);
        center(info, 6, 10, w - 48, t->extra, WHITE, F(16));
    }
}
