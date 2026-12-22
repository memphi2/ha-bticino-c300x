/* The voice assistant: a button in the title bar and one surface above every
 * page. Home Assistant runs the conversation; the panel asks and shows. */
enum { ASSIST_IDLE, ASSIST_LISTENING, ASSIST_THINKING, ASSIST_SPEAKING, ASSIST_ERROR };
static struct {
    bool enabled, changed;
    int state, value, step;
    /* What the person said, and the answer. */
    char text[2][65];
    lv_obj_t *box, *marks[5];
    lv_timer_t *timer;
} assist;
static lv_obj_t *notice_banner;

static void assist_clicked(lv_event_t *e)
{
    (void)e;
    if (waiting || !assist.enabled) return;
    if (printf("H %d\n", !assist.state) < 0 || fflush(stdout)) finish(8);
}

/* Five bars that follow the microphone's level, one shape after the other. */
static void assist_level(void)
{
    static const uint8_t shape[4][5] = {
        {40, 75, 100, 70, 45}, {60, 100, 65, 90, 40}, {45, 70, 95, 100, 60}, {70, 50, 100, 60, 80}};
    if (!assist.marks[0] || assist.state != ASSIST_LISTENING) return;
    for (int j = 0; j < 5; j++) {
        int h = 6 + assist.value * shape[assist.step % 4][j] * 34 / 10000;
        lv_obj_set_size(assist.marks[j], 6, h);
        lv_obj_set_y(assist.marks[j], 31 - h / 2);
    }
    assist.step++;
}

/* Three dots, one of them lit, while Home Assistant works on the answer. */
static void assist_wait(lv_timer_t *t)
{
    (void)t;
    for (int j = 0; j < 3; j++)
        lv_obj_set_style_bg_color(assist.marks[j], lv_color_hex(j == assist.step % 3 ? BLUE : 0x3d6a80), 0);
    assist.step++;
}

static void assist_tick(void)
{
    if (!assist.changed) return;
    assist.changed = false;
    if (assist.timer) lv_timer_delete(assist.timer);
    if (assist.box) lv_obj_delete(assist.box);
    assist.timer = NULL;
    assist.box = NULL;
    memset(assist.marks, 0, sizeof assist.marks);
    if (notice_banner) lv_obj_set_y(notice_banner, assist.state ? 76 : 8);
    if (!assist.state) return;
    int state = assist.state, color = state == ASSIST_ERROR ? PEACH : BLUE;
    bool open = state == ASSIST_LISTENING;
    assist.box = block(lv_layer_top(), 78, 8, 705, 62, 0x214354, 16);
    lv_obj_set_style_border_width(assist.box, 1, 0);
    lv_obj_set_style_border_color(assist.box, lv_color_hex(color), 0);
    lv_obj_set_clickable(assist.box, true);
    lv_obj_set_style_bg_opa(assist.box, LV_OPA_80, LV_STATE_PRESSED);
    lv_obj_add_event_cb(assist.box, assist_clicked, LV_EVENT_CLICKED, NULL);
    lv_obj_t *disc = block(assist.box, 8, 7, 46, 46, open ? BLUE : 0x16303d, 23);
    symbol(disc, 11, 11, 24, open ? BASE : color,
           open ? "mic" : state == ASSIST_SPEAKING ? "sound" : state == ASSIST_ERROR ? "warning" : "assist");
    const char *label =
        open ? TR("Listening", "Ich höre zu") :
        state == ASSIST_THINKING ? TR("Thinking", "Einen Moment") :
        state == ASSIST_SPEAKING ? TR("Answer", "Antwort") :
        assist.value == 1 ? TR("Not understood", "Nicht verstanden") :
        assist.value == 2 ? TR("Station is busy", "Station ist belegt") :
        assist.value == 4 ? TR("No speech recognition set up", "Keine Spracherkennung eingerichtet") :
        assist.value == 5 ? TR("No speech output set up", "Keine Sprachausgabe eingerichtet") :
        assist.value == 6 ? TR("Assistant not found", "Assistent nicht gefunden") :
        TR("Assistant unavailable", "Assistent nicht verfügbar");
    const char *said = state == ASSIST_SPEAKING ? assist.text[1] : state == ASSIST_THINKING ? assist.text[0] : "";
    if (*said) {
        text(assist.box, 68, 8, 500, label, color, F(14));
        text(assist.box, 68, 28, 512, said, WHITE, F(18));
    } else
        text(assist.box, 68, 19, 500, label, state == ASSIST_ERROR ? PEACH : WHITE, F(18));
    lv_obj_t *stop = block(assist.box, 651, 7, 46, 46, 0x16303d, 23);
    center(stop, 0, 12, 46, LV_SYMBOL_CLOSE, WHITE, F(20));
    assist.step = 0;
    if (open) {
        for (int j = 0; j < 5; j++)
            assist.marks[j] = block(assist.box, 588 + 11 * j, 28, 6, 6, BLUE, 3);
        assist_level();
    } else if (state == ASSIST_THINKING) {
        for (int j = 0; j < 3; j++)
            assist.marks[j] = block(assist.box, 596 + 16 * j, 27, 8, 8, 0x3d6a80, 4);
        assist_wait(NULL);
        assist.timer = lv_timer_create(assist_wait, 350, NULL);
    }
}

/* ON once the satellite is available, then "<state> <value>": the level while
 * listening, the reason of an error, otherwise zero. */
static bool assist_line(char *s)
{
    if (EQ(s, "ON")) {
        if (assist.enabled) return false;
        if (ready) dirty = rebuild = true;
        assist.enabled = true;
        return true;
    }
    char *raw = strsep(&s, " ");
    if (!assist.enabled || !s || !digits(raw, 1) || !digits(s, 3)) return false;
    int state = atoi(raw), value = atoi(s);
    if (state > ASSIST_ERROR || value < 0 || value > 100 ||
        (state == ASSIST_ERROR ? value < 1 || value > 6 : state != ASSIST_LISTENING && value))
        return false;
    /* A run keeps the display awake; the time to return starts when it ends. */
    if (state || assist.state) lv_display_trigger_activity(NULL);
    assist.value = value;
    if (state == assist.state && state == ASSIST_LISTENING) {
        assist_level();
        return true;
    }
    /* Each turn shows its own words. */
    if (!state || state == ASSIST_LISTENING) memset(assist.text, 0, sizeof assist.text);
    assist.changed = assist.changed || state != assist.state || state == ASSIST_ERROR;
    assist.state = state;
    return true;
}

/* "<0|1> <text>": the recognised words, or the answer. */
static bool said_line(char *s)
{
    size_t n = strlen(s);
    if (!assist.enabled || (s[0] != '0' && s[0] != '1') || s[1] != ' ' || n < 3 || n > 66)
        return false;
    if (!assist.state || EQ(assist.text[s[0] - '0'], s + 2)) return true;
    strcpy(assist.text[s[0] - '0'], s + 2);
    assist.changed = true;
    return true;
}
