/* Slot addresses stay fixed while the user changes the order of tabs. */
static int page_id(char c)
{
    return c == 'D' ? VISITOR_PAGE : c == 'C' ? POWER_PAGE : c == 'B' ? 11 : c == 'A' ? 10 : c >= '0' && c <= '9' ? c - '0' : -1;
}
static uint32_t idle_ms = 60000;
static bool layout_line(char *s)
{
    if (ready)
        return false;
    if (*s == '~') {
        if (page_id(s[1]) < 7 || s[2] != '\t')
            return false;
        int i = page_id(s[1]);
        s += 3;
        char *icon = strsep(&s, "\t");
        if (!s || !*s || strlen(s) > 22 || !*icon || strlen(icon) >= sizeof symbols[i])
            return false;
        strcpy(pages[i], s);
        strcpy(symbols[i], icon);
        return true;
    }
    if (*++s != 'D' && *s != 'E')
        return false;
    german = *s == 'D';
    strcpy(pages[VISITOR_PAGE], TR("Visitors", "Besucher"));
    strcpy(symbols[VISITOR_PAGE], "person");
    strcpy(pages[POWER_PAGE], TR("Energy", "Energie"));
    strcpy(symbols[POWER_PAGE], "bolt");
    const char *names[] = {"Favoriten", "Licht", "Beschattung", "Klima", "Mehr", "Alarm", "Kameras"};
    for (int j = 0; j <= 6; j++)
        strcpy(pages[j], german ? names[j] : j == 1 ? "Lighting" : nav[j]);
    static const char sizes[] = "0123456789ABCDEFG";
    if (tab_count || strspn(++s, sizes) != PAGE_COUNT || s[PAGE_COUNT] != ':')
        return false;
    int total = 0;
    for (int j = 0; j < PAGE_COUNT; j++) {
        counts[j] = (int)(strchr(sizes,s[j]) - sizes);
        if (counts[j] > 8 && j >= POWER_PAGE) return false;
        total += !!counts[j];
    }
    char *delay = strchr(s + PAGE_COUNT + 1, ':');
    if (!delay || !digits(delay + 1, 4)) return false;
    *delay++ = 0;
    unsigned seconds = atoi(delay);
    if ((seconds && seconds < 15) || seconds > 1800) return false;
    idle_ms = seconds * 1000;
    bool seen[PAGE_COUNT] = {false};
    for (s += PAGE_COUNT + 1; *s; s++) {
        int i = page_id(*s);
        if (i < 0 || i >= PAGE_COUNT || seen[i] || !counts[i])
            return false;
        tabs[tab_count++] = i;
        seen[i] = true;
    }
    if (!total || total != tab_count)
        return false;
    page = tabs[0];
    if (page == ALARM_PAGE) detail = first_slot(page);
    return true;
}
/* Measure only the final stroke. A hold before it should not slow it down,
 * and stopping or reversing before release should cancel momentum. */
struct stroke {
    struct sample_point { int pos; uint32_t tick; } samples[12];
    unsigned next, count;
};

static void track_stroke(struct stroke *stroke, int pos)
{
    uint32_t now = lv_tick_get();
    if (stroke->count && now - stroke->samples[(stroke->next+11)%12].tick < 10) return;
    stroke->samples[stroke->next] = (struct sample_point){pos, now};
    stroke->next = (stroke->next + 1) % 12;
    if (stroke->count < 12) stroke->count++;
}

static int momentum(const struct stroke *stroke, int delta, int pos)
{
    uint32_t now = lv_tick_get();
    uint32_t end = now;
    int rate = 0;
    for (unsigned i = 1; i <= stroke->count; i++) {
        const struct sample_point *s = &stroke->samples[(stroke->next+12-i)%12];
        int distance = pos - s->pos;
        /* Release can arrive a frame after the final movement. */
        if (!rate && abs(distance) <= 3) {
            if (now - s->tick >= 80) return 0;
            end = s->tick;
            continue;
        }
        uint32_t age = end - s->tick;
        if (age > 110 || distance * delta <= 0) break;
        if (age || !rate) rate = LV_MIN(5000, abs(distance)*1000 / (int)LV_MAX(age, 40u));
    }
    return rate;
}

static void slide_rate(uint32_t period);

/* Integrate release speed over a short deceleration, then land on a cell. */
static int coast_target(int start, int delta, int speed, int pitch, int last)
{
    int extra = speed < 170 ? 0 : speed * LV_MIN(360, 130 + speed / 9) / 1000;
    int position = start + delta + (delta < 0 ? -extra : extra);
    int bias = delta < 0 ? pitch/4 : delta > 0 ? 3*pitch/4 : pitch/2;
    return LV_CLAMP(0, (position + bias) / pitch, last);
}

static void scroll_end(lv_anim_t *a)
{
    (void)a;
    slide_rate(LV_DEF_REFR_PERIOD);
}

static void coast(lv_obj_t *obj, lv_anim_exec_xcb_t move, int from, int to, int speed)
{
    int travel = abs(to - from);
    if (!travel) {
        scroll_end(NULL);
        return;
    }
    slide_rate(16);
    lv_anim_t a;
    lv_anim_init(&a);
    lv_anim_set_var(&a, obj);
    lv_anim_set_values(&a, from, to);
    lv_anim_set_exec_cb(&a, move);
    lv_anim_set_duration(&a, LV_CLAMP(120, travel * 2000 / LV_MAX(850,speed), 900));
    lv_anim_set_bezier3_param(&a, 341, 680, 683, 1024);
    lv_anim_set_path_cb(&a, lv_anim_path_custom_bezier3);
    lv_anim_set_deleted_cb(&a, scroll_end);
    lv_anim_start(&a);
}

/* A horizontal swipe changes the available tabs without activating a page. */
enum { TAB_PITCH = 184 };
static lv_obj_t *strip, *arrow, *position;
static void move_tabs(void *obj, int32_t x)
{
    lv_obj_set_x(obj, x);
}
static void tab_label(void)
{
    lv_label_set_text(arrow, first_tab + TAB_COLUMNS == tab_count ? LV_SYMBOL_PREV : LV_SYMBOL_RIGHT);
    lv_label_set_text_fmt(position, "%d-%d", first_tab + 1, first_tab + TAB_COLUMNS);
}
static void glide(lv_anim_t *a, int distance)
{
    lv_anim_set_duration(a, distance ? 180 + LV_MIN(distance, 1024)*185/1024 : 1);
    lv_anim_set_bezier3_param(a, 260, 100, 570, 1024);
    lv_anim_set_path_cb(a, lv_anim_path_custom_bezier3);
}

static void tab_touch(lv_event_t *e)
{
    static lv_point_t start;
    static struct stroke stroke;
    static bool dragged, interrupted;
    static int origin;
    if (waiting || !lv_indev_active()) return;
    lv_point_t pt;
    lv_indev_get_point(lv_indev_active(), &pt);
    int last = tab_count - TAB_COLUMNS;
    if (lv_event_get_code(e) == LV_EVENT_PRESSED) {
        start = pt;
        dragged = false;
        interrupted = lv_anim_delete(strip, move_tabs);
        origin = lv_obj_get_x(strip);
        stroke = (struct stroke){0};
        track_stroke(&stroke, pt.x);
        return;
    }
    int dx = pt.x - start.x, dy = pt.y - start.y;
    if (last > 0 && abs(dx) > 10 && abs(dx) > abs(dy)) dragged = true;
    if (lv_event_get_code(e) == LV_EVENT_PRESSING) {
        track_stroke(&stroke, pt.x);
        if (dragged) {
            slide_rate(16);
            int x = origin + dx;
            int edge = LV_CLAMP(-last*TAB_PITCH, x, 0);
            move_tabs(strip, edge + LV_CLAMP(-36, (x-edge)/5, 36));
        }
        return;
    }
    int target = first_tab, speed = 0;
    if (dragged) {
        speed = momentum(&stroke, dx, pt.x);
        target = coast_target(-origin, -dx, speed, TAB_PITCH, last);
    } else if (interrupted) {
        target = coast_target(-origin, 0, 0, TAB_PITCH, last);
    } else if (abs(dx) < 20 && abs(dy) < 20) {
        if (arg(e) >= 0) {
            navigate_to(arg(e));
            return;
        }
        if (arg(e) == -1) target = first_tab == last ? 0 : first_tab + 1;
    }
    if (last <= 0) return;
    first_tab = target;
    bar_moved = true;
    tab_label();
    coast(strip, move_tabs, lv_obj_get_x(strip), -target*TAB_PITCH, speed);
}
static void tab_hit(lv_obj_t *o, int id)
{
    lv_obj_set_clickable(o, true);
    lv_obj_set_press_lock(o, true);
    lv_obj_add_event_cb(o, tab_touch, LV_EVENT_PRESSED, (void *)(intptr_t)id);
    lv_obj_add_event_cb(o, tab_touch, LV_EVENT_PRESSING, (void *)(intptr_t)id);
    lv_obj_add_event_cb(o, tab_touch, LV_EVENT_RELEASED, (void *)(intptr_t)id);
}
static void navigation_bar(lv_obj_t *root)
{
    if (!tab_count) return;
    if (page != bar_page) {
        bar_page = page;
        bar_moved = false;
    }
    /* A new page, and every view until the user moves the bar, shows the
     * active tab: also when the panel opens. */
    if (!bar_moved)
        for (int j = 0; j < tab_count; j++)
            if (tabs[j] == page) show_tab(j);
    tab_hit(block(root, 0, 516, 1024, 84, palette->bar, 0), -2);
    block(root, 0, 516, 1024, 1, palette->selected, 0);
    int last = tab_count - TAB_COLUMNS;
    int w = last > 0 ? TAB_PITCH : 1000 / tab_count;
    int width = w * LV_MIN(TAB_COLUMNS, tab_count);
    lv_obj_t *viewport = block(root, 12, 517, width, 83, palette->bar, 0);
    strip = block(viewport, -first_tab*w, 0, tab_count*w, 83, palette->bar, 0);
    for (int index = 0; index < tab_count; index++) {
        int j = tabs[index], color = j == page ? BLUE : MUTED;
        lv_obj_t *b = block(strip, index*w + 5, 10, w - 10, 62, j == page ? palette->selected : palette->bar, 18);
        const char *label = !german && j < 5 ? nav[j] : pages[j];
        int left = LV_MAX(10, (w - 44 - (int)strlen(label) * 9) / 2);
        symbol(b, left, 18, 26, color, symbols[j]);
        text(b, left + 35, 21, w - left - 54, label, color, F(16));
        if (j == page)
            block(b, w / 2 - 23, 55, 36, 3, BLUE, 2);
        tab_hit(b, j);
    }
    if (last > 0) {
        lv_obj_t *b = block(root, 942, 527, 63, 62, 0x263344, 18);
        arrow = center(b, 0, 8, 63, "", BLUE, F(18));
        position = center(b, 0, 34, 63, "", WHITE, F(14));
        tab_label();
        tab_hit(b, -1);
    }
}

/* Only the card layer travels. Keep one outgoing tree until the new
 * page settles, without copying pixels or subscribing to hidden tiles. */
enum { PAGE_WIDTH = 1024, PAGE_THRESHOLD = PAGE_WIDTH / 4 };

/* Increase refresh frequency only for the moving page. */
static void slide_rate(uint32_t period)
{
    lv_timer_set_period(lv_anim_get_timer(), period);
    lv_timer_set_period(lv_display_get_refr_timer(lv_display_get_default()), period);
}

static lv_obj_t *outgoing, *neighbor, *visit_strip;
static int neighbor_page = -1, neighbor_gap, neighbor_bank = -1;
static struct tile peek_tiles[16];
static void draw_neighbor(void);

static void clear_neighbor(void)
{
    if (neighbor) lv_obj_delete(neighbor);
    neighbor = NULL;
    neighbor_page = neighbor_bank = -1;
}

static int beside(int direction)
{
    for (int j = 0; j < tab_count; j++)
        if (tabs[j] == page)
            return (j + direction + tab_count) % tab_count;
    return 0;
}

static void reveal(int dx, int bank)
{
    int dir = dx < 0 ? 1 : -1;
    int target = bank>=0?page:tabs[beside(dir)];
    neighbor_gap = dir * PAGE_WIDTH;
    if (neighbor_page != target || neighbor_bank!=bank) {
        clear_neighbor();
        neighbor_page = target;
        neighbor_bank = bank;
        neighbor = block(lv_screen_active(), 0, 0, PAGE_WIDTH, tab_count==1?600:516, BASE, 0);
        lv_obj_move_to_index(neighbor, 0);
        memset(peek_tiles, 0, sizeof peek_tiles);
        draw_neighbor();
        if (printf(bank<0?"Q %d\n":"Q %d %d\n",target,bank)<0 || fflush(stdout)) finish(8);
    }
    lv_obj_set_x(neighbor, dx + neighbor_gap);
}

static int slide_from, slide_gap;
static lv_obj_t *brake;

static void advance_page(int dir, int dx)
{
    int target = beside(dir);
    slide_gap = dir * PAGE_WIDTH;
    slide_from = dx + slide_gap;
    show_tab(target);
    navigate_to(tabs[target]);
}

static void move_page(void *body, int32_t x)
{
    lv_obj_set_x(body, x);
    if (neighbor) lv_obj_set_x(neighbor, x + neighbor_gap);
    if (outgoing) lv_obj_set_x(outgoing, x - slide_gap);
}

static void finish_slide(lv_anim_t *animation)
{
    (void)animation;
    if (brake) lv_obj_delete(brake);
    brake = NULL;
    clear_neighbor();
    slide_rate(LV_DEF_REFR_PERIOD);
    if (outgoing) lv_obj_delete(outgoing);
    outgoing = NULL;
}

static void brake_touch(lv_event_t *event)
{
    (void)event;
    lv_indev_wait_release(lv_indev_active());
}

static void settle_page(int x)
{
    lv_anim_t a;
    lv_anim_init(&a);
    slide_rate(16);
    lv_anim_set_var(&a, page_body);
    lv_anim_set_exec_cb(&a, move_page);
    lv_anim_set_values(&a, x, 0);
    glide(&a, abs(x));
    lv_anim_set_completed_cb(&a, finish_slide);
    lv_anim_start(&a);
}

static void stop_slide(void)
{
    if (!page_body) return;
    lv_anim_delete(page_body, move_page);
    finish_slide(NULL);
    lv_obj_set_x(page_body, 0);
}

static void begin_page(lv_obj_t *root, bool movable)
{
    clear_neighbor();
    visit_strip = NULL;
    if (!slide_from && page_body) stop_slide();
    if (slide_from && movable) {
        outgoing = page_body;
        /* Cover old controls before the incoming page becomes interactive. */
        lv_obj_t *cover = block(outgoing, 0, 76, PAGE_WIDTH, 440, BASE, 0);
        lv_obj_set_style_bg_opa(cover, LV_OPA_TRANSP, 0);
        lv_obj_set_clickable(cover, true);
        for (int i = (int)lv_obj_get_child_count(root) - 1; i >= 0; i--) {
            lv_obj_t *child = lv_obj_get_child(root, i);
            if (child != outgoing) lv_obj_delete(child);
        }
    } else {
        outgoing = NULL;
        lv_obj_clean(root);
    }
    page_body = NULL;
    if (movable) {
        page_body = block(root, 0, 0, PAGE_WIDTH, tab_count == 1 ? 600 : 516, BASE, 0);
        lv_obj_set_style_bg_opa(page_body, LV_OPA_TRANSP, 0);
        if (outgoing) settle_page(slide_from);
    }
    slide_from = 0;
}
