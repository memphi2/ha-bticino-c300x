/* One detail session. Edits stay on the panel until explicit confirmation. */
static const struct {
    const char *verb, *label;
    int flag;
} access_actions[] = {{"home", "Home", 1},      {"away", "Away", 2},
                      {"night", "Night", 4},    {"vacation", "Vacation", 32},
                      {"custom", "Custom", 16}, {"disarm", "Disarm", 0},
                      {"skip", "Arm now", 0},   {"lock", "Lock", 0},
                      {"unlock", "Unlock", 0},  {"open", "Open door", 0}};
#define ACTION_COUNT ((int)(sizeof access_actions / sizeof *access_actions))
struct access_view {
    char token[17], type[8], notice[49], sensors[64][49];
    bool bypassed[64];
    int ready, left, count, pad[ACTION_COUNT], modes[64];
};
static struct access_view security, incoming_access;
static bool access_pending, access_redraw;
static int choice = -1, flags, keyboard;
static char code[33], extra_action[49];
static uint32_t last_edit, countdown_tick;
static int displayed_seconds;
static lv_obj_t *code_display, *counter;
static void reset_access(void)
{
    volatile char *s = code;
    for (size_t j = 0; j < sizeof code; j++)
        s[j] = 0;
    choice = -1;
    flags = keyboard = 0;
    code_display = NULL;
}
static bool access_line(char *s)
{
    if (*s == ':') {
        if (!access_pending || incoming_access.count >= 64 || (s[1] != 'O' && s[1] != 'B'))
            return false;
        char *name = strchr(s + 2, '\t');
        if (!name || !name[1] || strlen(name + 1) > 48)
            return false;
        *name++ = 0;
        if (!digits(s + 2, 2) || atoi(s + 2) > 55)
            return false;
        int n = incoming_access.count++;
        incoming_access.bypassed[n] = s[1] == 'B';
        incoming_access.modes[n] = atoi(s + 2);
        strcpy(incoming_access.sensors[n], name);
        return true;
    }
    access_pending = true;
    memset(&incoming_access, 0, sizeof incoming_access);
    if (EQ(s + 1, "-"))
        return true;
    s++;
    char *f[6];
    for (int j = 0; j < 6; j++) {
        f[j] = strsep(&s, "\t");
        if (!f[j] || !*f[j])
            return false;
    }
    if (s || (!hex_code(f[0], 16) && !EQ(f[0], "-")) || strlen(f[1]) >= 8 || strlen(f[5]) > 48 ||
        (!digits(f[3], 2) && !EQ(f[3], "-1")) || !digits(f[4], 5))
        return false;
    strcpy(incoming_access.token, f[0]);
    strcpy(incoming_access.type, f[1]);
    strcpy(incoming_access.notice, f[5]);
    incoming_access.ready = atoi(f[3]);
    incoming_access.left = atoi(f[4]);
    char *verbs = f[2];
    if (EQ(verbs, "-"))
        return true;
    while (verbs) {
        char *v = strsep(&verbs, ",");
        int n = strlen(v);
        if (n < 2 || v[n - 1] < '0' || v[n - 1] > '2')
            return false;
        int pad = v[n - 1] - '0' + 1;
        v[n - 1] = 0;
        for (int j = 0; j < ACTION_COUNT; j++)
            if (EQ(v, access_actions[j].verb))
                incoming_access.pad[j] = pad;
    }
    return true;
}
static void access_commit(void)
{
    if (!access_pending)
        return;
    access_pending = false;
    if (!EQ(security.token, incoming_access.token))
        reset_access();
    access_redraw = true;
    security = incoming_access;
    countdown_tick = lv_tick_get();
    dirty = true;
}
static void show_code(void)
{
    char mask[33];
    size_t n = strlen(code);
    memset(mask, '*', n);
    mask[n] = 0;
    lv_label_set_text(code_display, n ? mask : TR("Enter code", "Code eingeben"));
}
static void access_tick(void)
{
    if ((choice >= 0 || flags) && lv_tick_elaps(last_edit) > 20000) {
        reset_access();
        dirty = true;
    }
    if (counter) {
        int left = security.left - (int)(lv_tick_elaps(countdown_tick) / 1000);
        if (left < 0)
            left = 0;
        if (left != displayed_seconds) {
            displayed_seconds = left;
            char s[32];
            snprintf(s, sizeof s, "%d:%02d", left / 60, left % 60);
            lv_label_set_text(counter, s);
        }
    }
}
static const char *choice_name(int j)
{
    if (EQ(access_actions[j].verb, "skip") && EQ(tiles[detail].raw, "pending"))
        return TR("Trigger alarm now", "Alarm auslösen");
    static const char *de[] = {"Zuhause", "Abwesend", "Nacht", "Urlaub", "Mit Bypass",
                               "Deaktivieren", "Jetzt aktivieren", "Verriegeln", "Entriegeln", "Tür öffnen"};
    return TR(access_actions[j].label, de[j]);
}
static void access_press(lv_event_t *e)
{
    if (waiting || detail < 0 || access_pending || access_redraw)
        return;
    int k = arg(e);
    last_edit = lv_tick_get();
    if (k == -7) {
        if (page == ALARM_PAGE && choice < 0 && *extra_action && !EQ(extra_action,"-") &&
            (puts("EXTRA") == EOF || fflush(stdout))) finish(8);
        return;
    }
    if (k == -1)
        reset_access();
    else if (k == -3)
        flags ^= 1;
    else if (k == -4)
        flags ^= 2;
    else if (k == -5)
        keyboard = (keyboard + 1) % 3;
    else if (k == -6) {
        if (choice < 0 || EQ(security.token, "-") || (security.pad[choice] > 1 && !*code))
            return;
        if (printf("A %s %s %d %s\n", security.token, access_actions[choice].verb, flags, code) <
                0 ||
            fflush(stdout))
            finish(8);
        reset_access();
        strcpy(security.token, "-");
        strcpy(security.notice, TR("Sending...", "Sende..."));
    } else if (k >= 100) {
        if (choice < 0 || !code_display)
            return;
        size_t n = strlen(code);
        if (k == 100) {
            if (n)
                code[n - 1] = 0;
        } else if (n < 32)
            code[n] = (char)(k - 100);
        show_code();
        return;
    } else if (k >= 0 && k < ACTION_COUNT && security.pad[k] && !EQ(security.token, "-")) {
        if (!access_actions[k].flag)
            flags = 0;
        choice = k;
    }
    dirty = true;
}
static void access_button(lv_obj_t *o, int x, int y, int w, int h, const char *label, int k,
                          int color)
{
    lv_obj_t *b = block(o, x, y, w, h, color ? color : 0x303b4b, 15);
    center(b, 2, (h - 22) / 2, w - 4, label, color ? BASE : WHITE, F(18));
    click(b, access_press, k);
}
static void keypad(lv_obj_t *o, bool letters)
{
    code_display = center(o, 16, 24, 455, "", WHITE, F(18));
    show_code();
    if (!letters) {
        for (int j = 0; j < 12; j++) {
            char s[2] = {'1' + j % 10, 0};
            if (j == 10)
                s[0] = '0';
            if (j != 9)
                access_button(o, 20 + j % 3 * 152, 64 + j / 3 * 70, 141, 60,
                              j == 11 ? LV_SYMBOL_BACKSPACE : s, j == 11 ? 100 : 100 + s[0], 0);
        }
    } else {
        const char *keys[] = {"1234567890qwertyuiopasdfghjklzxcvbnm",
                              "1234567890QWERTYUIOPASDFGHJKLZXCVBNM",
                              "!@#$%^&*()-_=+[]{};:,.<>/?|~`'\"\\ "};
        for (int j = 0; keys[keyboard][j]; j++) {
            char s[2] = {keys[keyboard][j], 0};
            access_button(o, 9 + j % 10 * 47, 65 + j / 10 * 69, 43, 61,
                          s[0] == ' ' ? LV_SYMBOL_MINUS : s, 100 + s[0], 0);
        }
        access_button(o, 338, 272, 66, 61,
                      keyboard == 0   ? "ABC"
                      : keyboard == 1 ? "#+="
                                      : "abc",
                      -5, 0);
        access_button(o, 411, 272, 64, 61, LV_SYMBOL_BACKSPACE, 100, 0);
    }
}
static void render_access(struct tile *t)
{
    access_redraw = false;
    int c = accent(t);
    lv_obj_t *left = card(18, 78, 487, 424, c), *right = card(519, 78, 487, 424, BLUE);
    badge(left, 20, 20, t);
    heading(left, 86, 33, 366, t->name, F(20));
    int status_width = security.left ? 322 : 436;
    text(left, 26, 93, status_width, t->status, c, fit(t->status, status_width, F(32)));
    if (security.left) {
        displayed_seconds = -1;
        counter = center(left, 346, 97, 125, "", GOLD, F(24));
        access_tick();
    }
    const char *msg = EQ(security.notice, "-") ? t->extra : security.notice;
    int visible[64], open = 0;
    int nrows = 0;
    int mode = choice >= 0 ? access_actions[choice].flag : 0;
    for (int j = 0; j < security.count; j++) {
        if (mode && security.modes[j] && !(mode & security.modes[j]))
            continue;
        visible[nrows++] = j;
        if (!security.bypassed[j])
            open++;
    }
    char summary[64];
    if (EQ(security.type, "Alarmo") && EQ(security.notice, "-")) {
        snprintf(summary, sizeof summary, TR("Open sensors: %d", "Offene Sensoren: %d"), open);
        msg = summary;
        if (!security.count)
            msg = t->extra;
    }
    bool extra = page == ALARM_PAGE && choice < 0 && *extra_action && !EQ(extra_action,"-");
    if (extra)
        access_button(left, 23, 140, 441, 49, extra_action, -7, BLUE);
    text(left, 26, extra ? 199 : 149, 435, msg, open || !EQ(security.notice, "-") ? GOLD : MUTED, F(18));
    if (nrows) {
        lv_obj_t *list = block(left, 21, extra ? 225 : 193, 447, extra ? 187 : 219, BASE, 0);
        lv_obj_set_style_bg_opa(list, LV_OPA_TRANSP, 0);
        if (nrows > (extra ? 4 : 5)) vertical_list(list);
        for (int k = 0; k < nrows; k++) {
            const char *row = security.sensors[visible[k]];
            int y = k * 43;
            int tone = security.bypassed[visible[k]] ? MUTED : GOLD;
            lv_obj_t *tag = block(list, 2, y, 122, 33, tone, 12);
            lv_obj_set_style_bg_opa(tag, 30, 0);
            center(tag, 0, 7, 122, tone == GOLD ? TR("Open", "Offen") : TR("Bypassed", "Umgangen"), tone, F(16));
            text(list, 136, y + 6, 300, row, WHITE, F(16));
        }
    }
    if (choice >= 0) {
        bool pad = security.pad[choice] > 1;
        if (pad)
            keypad(right, security.pad[choice] == 3);
        else {
            symbol(right, 204, 62, 80, BLUE, t->icon);
            center(right, 16, 172, 455, choice_name(choice), WHITE, F(24));
            center(right, 15, 222, 457, TR("Confirm this action", "Aktion bestätigen"), MUTED, F(18));
        }
        if (flags)
            text(left, 258, 368, 217,
                 flags == 3   ? TR("Bypass + no delay", "Umgehen + sofort")
                 : flags == 2 ? TR("Bypass sensors", "Sensoren umgehen")
                              : TR("No exit delay", "Sofort aktivieren"),
                 GOLD, F(16));
        access_button(right, 20, 349, 151, 57, TR("Cancel", "Abbrechen"), -1, 0);
        access_button(right, 181, 349, 285, 57, choice_name(choice), -6,
                      EQ(access_actions[choice].verb, "skip") && EQ(t->raw, "pending") ? 0xff727d
                                                                                       : BLUE);
        return;
    }
    heading(right, 22, 22, 422, german && EQ(security.type,"Lock") ? "Schloss" : security.type, F(24));
    int n = 0;
    bool modes = false;
    for (int j = 0; j < ACTION_COUNT; j++) {
        if (!security.pad[j])
            continue;
        int x = 20 + n % 2 * 229, y = 73 + n / 2 * 82;
        int flag = access_actions[j].flag;
        modes |= flag != 0;
        lv_obj_t *b = block(right, x, y, 217, 71, 0x303b4b, 16);
        bool show = flag && security.ready >= 0;
        center(b, 0, show ? 10 : 23, 217, choice_name(j), WHITE, F(18));
        if (show) {
            bool ready = security.ready & flag;
            center(b, 0, 38, 217, ready ? TR("Ready", "Bereit") : TR("Not ready", "Nicht bereit"), ready ? GREEN : GOLD, F(16));
        }
        click(b, access_press, j);
        n++;
    }
    if (!n)
        center(right, 20, 196, 447, TR("Read only", "Nur Anzeige"), MUTED, F(20));
    if (modes && EQ(security.type, "Alarmo")) {
        access_button(right, 20, 343, 217, 60, TR("No exit delay", "Sofort aktivieren"), -3, flags & 1 ? GOLD : 0);
        access_button(right, 249, 343, 217, 60, TR("Bypass open", "Offene umgehen"), -4, flags & 2 ? GOLD : 0);
    }
}
