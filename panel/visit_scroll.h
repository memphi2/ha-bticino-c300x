/* Keep one continuous scroll coordinate independent of the current HA window. */
static int visit_pitch, visit_y, visit_request = -1;
static lv_obj_t *visit_range;
static bool visit_reply;

static void visit_range_label(char *label, size_t size, int first, int total)
{
    snprintf(label, size, "%d - %d / %d", first + 1,
             LV_MIN(first + VISIT_GROUP, total), total);
}

static int visit_relative(int slot)
{
    return slot < 4 ? slot : slot < 6 ? slot-6 : slot-2;
}

static int visit_row(void)
{
    return LV_CLAMP(0, (visit_y + visit_pitch/2)/visit_pitch, last_visit_row());
}

static void move_visits(void *obj, int32_t y)
{
    int previous = visit_row();
    visit_y = y;
    lv_obj_set_y(obj, -y);
    if (visit_range && previous != visit_row()) {
        char label[48];
        visit_range_label(label, sizeof label, 2*visit_row(), visit_total);
        lv_label_set_text(visit_range, label);
    }
}

static void stop_visits(void)
{
    if (visit_strip) lv_anim_delete(visit_strip, move_visits);
    visit_request = -1;
}

static void make_visit_strip(bool single)
{
    visit_pitch = single ? 259 : 219;
    visit_y = offset/2 * visit_pitch;
    lv_obj_t *clip = block(page_body, 0, 76, PAGE_WIDTH, 2*visit_pitch, BASE, 0);
    visit_strip = block(clip, 0, -visit_y, PAGE_WIDTH,
                        (last_visit_row()+2)*visit_pitch, BASE, 0);
}

/* Never wait for a thumbnail in an animation callback. Request at most one
 * window at a time and skip superseded requests when the link falls behind. */
static void visit_fetch(void)
{
    if (!visit_strip || page != VISITOR_PAGE || detail >= 0 || waiting ||
        visit_request >= 0 || visit_row()*2 == offset) return;
    visit_request = 2*visit_row();
    if (printf("W %d\n", visit_request) < 0 || fflush(stdout))
        finish(8);
}

static void drag_visits(int y)
{
    int limit = LV_CLAMP(0, y, last_visit_row()*visit_pitch);
    move_visits(visit_strip, limit + LV_CLAMP(-30, (y-limit)/5, 30));
}

static void settle_visits(int start, int delta, int speed)
{
    speed = LV_MIN(speed, 2200);
    int row = coast_target(start, delta, speed, visit_pitch, last_visit_row());
    coast(visit_strip, move_visits, visit_y, row*visit_pitch, speed);
}
