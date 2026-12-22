/* Advance the visible playhead locally between HA state changes. */
struct playback {
    char token[11];
    int position, duration;
    bool running;
    uint32_t started;
};
static struct playback track, next_track, displayed_track;
static lv_obj_t *seek_bar, *elapsed_label;
static int displayed_second;

static bool playback_line(char *s)
{
    char *key = strsep(&s, " ");
    char *position = strsep(&s, " ");
    char *duration = strsep(&s, " ");
    if (!position || !duration || !s || !digits(position, 6) || !digits(duration, 6) ||
        !atoi(duration) || atoi(position) > atoi(duration) ||
        (!EQ(s, "0") && !EQ(s, "1")) || strlen(key) != 10 ||
        strspn(key, "0123456789abcdef") != 10) return false;
    strcpy(next_track.token, key);
    next_track.position = atoi(position);
    next_track.duration = atoi(duration);
    next_track.running = EQ(s, "1");
    next_track.started = lv_tick_get();
    return true;
}

static void time_label(lv_obj_t *label, int seconds)
{
    char s[20];
    if (seconds >= 3600)
        snprintf(s, sizeof s, "%d:%02d:%02d", seconds/3600, seconds/60%60, seconds%60);
    else
        snprintf(s, sizeof s, "%d:%02d", seconds/60, seconds%60);
    lv_label_set_text(label, s);
}

static void playback_tick(void)
{
    if (!seek_bar || waiting) return;
    int second = displayed_track.position;
    if (displayed_track.running)
        second += lv_tick_elaps(displayed_track.started) / 1000;
    second = LV_MIN(second, displayed_track.duration);
    if (second == displayed_second) return;
    displayed_second = second;
    time_label(elapsed_label, second);
    lv_slider_set_value(seek_bar, second * 1000 / displayed_track.duration, LV_ANIM_OFF);
}

static void seek(lv_event_t *e)
{
    if (waiting || detail < 0 || !seek_bar) return;
    int pos = lv_slider_get_value(seek_bar);
    time_label(elapsed_label, (pos * displayed_track.duration + 500) / 1000);
    if (lv_event_get_code(e) != LV_EVENT_RELEASED) return;
    if (printf("%d ~%s %d\n", detail, displayed_track.token, pos) < 0 || fflush(stdout))
        finish(8);
    displayed_second = -1;
}

static void playback_view(lv_obj_t *o, int i, int width, int color)
{
    displayed_track = track;
    displayed_second = -1;
    elapsed_label = text(o, 29, 202, 128, "", MUTED, F(16));
    lv_obj_t *end = text(o, width - 157, 202, 128, "", MUTED, F(16));
    lv_obj_set_style_text_align(end, LV_TEXT_ALIGN_RIGHT, 0);
    time_label(end, track.duration);
    seek_bar = track_bar(o, 32, 242, width - 64, 0, color);
    playback_tick();
    lv_obj_add_event_cb(seek_bar, seek, LV_EVENT_VALUE_CHANGED, NULL);
    lv_obj_add_event_cb(seek_bar, seek, LV_EVENT_RELEASED, NULL);
    key(o, width / 2 - 144, 306, 56, LV_SYMBOL_PREV, i, 1);
    key(o, width / 2 + 88, 306, 56, LV_SYMBOL_NEXT, i, 2);
}
