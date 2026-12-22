/* One detail table, four signed meters and a short, non-interactive notice_banner. */
struct agenda_row {
    char date[49], title[49], value[49], icon[16], rain[6];
    int low, high;
};
#define NO_TEMP 10000

static bool forecast_temp(char *s, int *out)
{
    if (!s) return false;
    if (EQ(s, "-")) {
        *out = NO_TEMP;
        return true;
    }
    if (!digits(s + (*s == '-'), 4)) return false;
    *out = atoi(s);
    return true;
}
static struct agenda_row agenda[5];
static int agenda_page, agenda_pages;
static int entries, forecast_mask, forecast_period;
static char notice[49], power[34][12];
static bool energy_day_changed, energy_empty;
static lv_obj_t *power_box, *power_values[4];
static int power_shape;
static bool power_changed;

static bool banner_changed;
static void notice_tick(void)
{
    static uint32_t shown;
    if (notice_banner && (banner_changed || lv_tick_elaps(shown) >= 12000)) {
        lv_obj_delete(notice_banner);
        notice_banner = NULL;
    }
    if (!banner_changed) return;
    banner_changed = false;
    if (!*notice) return;
    shown = lv_tick_get();
    notice_banner = block(lv_layer_top(), 78, assist.box ? 76 : 8, 705, 62, 0x214354, 16);
    lv_obj_set_style_border_width(notice_banner, 1, 0);
    lv_obj_set_style_border_color(notice_banner, lv_color_hex(BLUE), 0);
    symbol(notice_banner, 18, 15, 30, BLUE, "bell");
    text(notice_banner, 61, 19, 628, notice, WHITE, F(18));
    lv_obj_set_clickable(notice_banner, true);
}

static bool energy_data(char *s);
static bool extras_line(char *s)
{
    char kind = *s++;
    if (kind == '>') {
        if (strlen(s) > 48) return false;
        strcpy(notice, s);
        banner_changed = true;
        return true;
    } else if (kind == '$') {
        if (EQ(s,"empty")) {
            energy_empty=power_changed=true;
            return true;
        }
        if (*s && strchr("VCPBF",*s)) return energy_data(s);
        energy_empty=false;
        for (int j = 0; j < 34; j++) {
            char *n = strsep(&s, "\t");
            if (!n || (!EQ(n, "-") && !digits(n + (*n == '-'), 10))) return false;
            if (j>=4 && !EQ(power[j],n)) energy_day_changed=true;
            strcpy(power[j], n);
        }
        if (s) return false;
        power_changed = true;
        return true;
    } else if (!*s) {
        entries = forecast_mask = forecast_period = 0;
        agenda_page = agenda_pages = 0;
    } else if (*s == '#') {
        int page, pages;
        char extra;
        if (sscanf(s + 1, "%1d/%2d%c", &page, &pages, &extra) != 2 ||
            pages < 2 || pages > 10 || page < 0 || page >= pages) return false;
        agenda_page = page;
        agenda_pages = pages;
    } else if (*s == '@' && strlen(s) == 3) {
        int mask = s[1] - '0', period = s[2] - '0';
        if (mask < 1 || mask > 7 || !(mask & period) ||
            (period != 1 && period != 2 && period != 4)) return false;
        forecast_mask = mask;
        forecast_period = period;
    } else {
        if (entries >= 5) return false;
        struct agenda_row *row = &agenda[entries++];
        *row = (struct agenda_row){.low = NO_TEMP, .high = NO_TEMP};
        char *fields[] = {row->date, row->title, row->value};
        for (int j = 0; j < 3; j++) {
            const char *separator = s ? strchr(s, '\t') : NULL;
            if (j == 1 && forecast_mask && separator && strchr(separator + 1, '\t')) {
                char *icon = strsep(&s, "\t");
                if (!*icon || strlen(icon) >= sizeof row->icon ||
                    !forecast_temp(strsep(&s, "\t"), &row->low) ||
                    !forecast_temp(strsep(&s, "\t"), &row->high)) return false;
                if (row->low != NO_TEMP && row->low > row->high) return false;
                char *rain = strsep(&s, "\t");
                if (!rain || strlen(rain) >= sizeof row->rain) return false;
                strcpy(row->icon, icon);
                strcpy(row->rain, rain);
            }
            char *v = strsep(&s, "\t");
            if (!v || !*v || strlen(v) > 48) return false;
            strcpy(fields[j], v);
            degrees(fields[j]);
        }
        if (s) return false;
    }
    rebuild = dirty = true;
    return true;
}

static void request_forecast(int period)
{
    if (!waiting && period != forecast_period && detail >= 0 &&
        (printf("F %d %d\n", detail, period) < 0 || fflush(stdout)))
        finish(8);
}

static void choose_forecast(lv_event_t *e) { request_forecast(arg(e)); }

static void request_agenda(int target)
{
    if (target >= 0 && target < agenda_pages && !waiting && detail >= 0 &&
        (printf("P %d %d\n", detail, target) < 0 || fflush(stdout)))
        finish(8);
}

static void turn_agenda(lv_event_t *e)
{
    request_agenda(arg(e));
}


static void weather_row(lv_obj_t *o, int y, const struct agenda_row *r, int min, int max)
{
    int tint = EQ(r->icon, "sun") || EQ(r->icon, "partly") ? GOLD :
               EQ(r->icon, "bolt") || EQ(r->icon, "warning") ? PEACH :
               EQ(r->icon, "moon") ? 0xb9aafa : EQ(r->icon, "cloud") ? 0xbfcfdf : BLUE;
    lv_obj_t *line = block(o, 18, y, 950, 60, tint, 16);
    lv_obj_set_style_bg_opa(line, 15, 0);
    center(line, 7, 18, 152, r->date, WHITE, fit(r->date, 150, F(20)));
    symbol(line, 169, 11, 38, tint, r->icon);
    text(line, 222, 18, 216, r->title, tint, fit(r->title, 214, F(20)));
    if (!EQ(r->rain, "-")) {
        symbol(line, 442, 20, 20, BLUE, "drop");
        text(line, 468, 19, 62, r->rain, BLUE, F(18));
    }
    if (r->high == NO_TEMP) return;
    if (r->low != NO_TEMP) {
        char label[24];
        snprintf(label, sizeof label, "%g°", r->low / 10.0);
        center(line, 530, 18, 88, label, BLUE, fit(label, 86, F(20)));
    }
    int low = r->low == NO_TEMP ? r->high : r->low;
    int start = max > min ? (low - min) * 186 / (max - min) : 93;
    int end = max > min ? (r->high - min) * 186 / (max - min) : 93;
    block(line, 624, 26, 198, 8, 0x384555, 4);
    lv_obj_t *bar = block(line, 624 + start, 24, 12 + end - start, 12, start == end ? GOLD : BLUE, 6);
    if (end > start) {
        lv_obj_set_style_bg_grad_dir(bar, LV_GRAD_DIR_HOR, 0);
        lv_obj_set_style_bg_grad_color(bar, lv_color_hex(GOLD), 0);
    }
    center(line, 828, 15, 118, r->value, WHITE, fit(r->value, 116, F(24)));
}

static void agenda_view(struct tile *t)
{
    bool calendar = EQ(t->domain, "calendar");
    int color = accent(t);
    lv_obj_t *o = card(18, 78, 988, 424, color);
    detail_surface(o);
    if (agenda_pages > 1) bind_swipe(o, SWIPE_AGENDA);
    symbol(o, 26, 21, 33, color, t->icon);
    heading(o, 76, 25, agenda_pages ? 282 : 480, t->name, F(24));
    if (agenda_pages) {
        char label[16];
        snprintf(label, sizeof label, "%d / %d", agenda_page + 1, agenda_pages);
        center(o, 424, 26, 78, label, WHITE, F(18));
        for (int dir = -1; dir <= 1; dir += 2) {
            int target = agenda_page + dir;
            if (target < 0 || target >= agenda_pages) continue;
            lv_obj_t *b = block(o, 437 + 70 * dir, 12, 52, 50, 0x303b4b, 16);
            center(b, 0, 14, 52, dir < 0 ? LV_SYMBOL_LEFT : LV_SYMBOL_RIGHT, color, F(20));
            bind_swipe(b, SWIPE_AGENDA);
            click(b, turn_agenda, target);
        }
    }
    if (calendar || !forecast_mask) {
        text(o, 655, 26, 300, calendar ? TR("Next 7 days", "Nächste 7 Tage")
                                        : TR("Forecast", "Vorhersage"), color, F(20));
    } else {
        const char *labels[] = {TR("Daily", "Tage"), TR("Hourly", "Stunden"),
                                TR("Day/night", "Tag/Nacht")};
        int x = 970;
        for (int i = 2; i >= 0; --i) {
            int period = 1 << i;
            if (!(forecast_mask & period)) continue;
            x -= 132;
            bool selected = forecast_period == period;
            lv_obj_t *b = block(o, x, 12, 125, 50, selected ? color : 0x303b4b, 16);
            center(b, 0, 14, 125, labels[i], selected ? 0x101924 : WHITE, F(18));
            if (forecast_mask & (forecast_mask-1)) bind_swipe(b, SWIPE_FORECAST);
            if (!selected) click(b, choose_forecast, period);
        }
    }
    if (!entries)
        center(o, 0, 205, 988, TR("Loading...", "Laden..."), MUTED, F(24));
    int minimum = NO_TEMP, maximum = -NO_TEMP;
    for (int i = 0; i < entries; i++) {
        const struct agenda_row *r = &agenda[i];
        if (r->high == NO_TEMP) continue;
        int low = r->low == NO_TEMP ? r->high : r->low;
        if (low < minimum) minimum = low;
        if (r->high > maximum) maximum = r->high;
    }
    for (int i = 0; i < entries; i++) {
        struct agenda_row *r = &agenda[i];
        int y = 75 + i * 68;
        if (!calendar && *r->icon) {
            weather_row(o, y, r, minimum, maximum);
            continue;
        }
        lv_obj_t *line = block(o, 18, y, 950, 60, color, 15);
        lv_obj_set_style_bg_opa(line, i ? 10 : 24, 0);
        block(line, 12, 12, 4, 36, color, 2);
        if (calendar && strlen(r->date) == 12 && r->date[6] == ' ') {
            char date[7];
            memcpy(date, r->date, 6);
            date[6] = 0;
            center(line, 20, 6, 164, date, MUTED, F(16));
            center(line, 20, 27, 164, r->date + 7, color, F(24));
        } else {
            center(line, 21, 17, 162, r->date, color, F(20));
        }
        if (EQ(r->date, "-")) {
            center(line, 184, 17, 572, r->title, WHITE, F(20));
            continue;
        }
        heading(line, 192, 17, 523, r->title, fit(r->title, 520, F(20)));
        lv_obj_t *tag = block(line, 725, 9, 212, 42, color, 20);
        lv_obj_set_style_bg_opa(tag, 23, 0);
        center(tag, 3, 10, 206, r->value, WHITE, fit(r->value, 205, F(18)));
    }
}

static void power_reading(lv_obj_t *label, const char *s, const lv_font_t *font)
{
    lv_label_set_text(label, s);
    lv_obj_set_style_text_font(label, font, 0);
    lv_obj_set_height(label, lv_font_get_line_height(font) + 2);
}

static bool energy_valid(int index)
{
    return *power[index] && !EQ(power[index], "-");
}

#include "energy.h"

static void energy_today(lv_obj_t *root)
{
    int colors[] = {GOLD,BLUE,BLUE,GREEN,GREEN,0xc5a5ff};
    const char *names[] = {TR("Solar","Solar"),TR("Import","Bezug"),TR("Export","Einspeisung"),
        TR("Discharge","Entladen"),TR("Charge","Laden"),TR("Home","Haus")};
    lv_obj_t *o=block(root,18,239,988,268,0x1c2633,22);
    click(o,energy_press,-5);
    heading(o,22,17,465,TR("Electricity today","Strom heute"),F(24));
    text(o,519,21,443,TR("Home consumption by hour","Hausverbrauch pro Stunde"),MUTED,F(18));
    for (int i=0;i<6;i++) {
        char label[32]="-";
        if (energy_valid(i+4))
            snprintf(label,sizeof label,"%.2f kWh",atof(power[i+4])/1000);
        int x=22+245*(i%2), y=62+73*(i/2);
        block(o,x,y+2,4,50,colors[i],2);
        text(o,x+15,y,216,names[i],MUTED,F(16));
        text(o,x+15,y+22,216,label,colors[i],fit(label,216,F(24)));
    }
    double peak=0;
    bool any=false;
    for (int i=10;i<34;i++) {
        any |= energy_valid(i);
        peak=fmax(peak,atof(power[i]));
    }
    if (!any) {
        center(o,518,129,441,TR("No hourly data","Keine Stundenwerte"),MUTED,F(18));
        return;
    }
    char label[32];
    snprintf(label,sizeof label,"%.2f kWh",peak/1000);
    text(o,519,57,412,label,WHITE,F(18));
    for (int j=0;j<3;j++)
        block(o,520,93+j*70,432,1,0x344351,0);
    for (int j=0;j<24;j++) {
        if (energy_valid(10+j)) {
            int h=peak>0 ? LV_CLAMP(2,(int)round(139*atof(power[10+j])/peak),139) : 2;
            block(o,520+j*18,233-h,14,h,0xc5a5ff,4);
        }
        if (!(j%6)) {
            snprintf(label,sizeof label,"%02d:00",j);
            text(o,520+j*18,242,72,label,MUTED,F(16));
        }
    }
}

static void power_view(void)
{
    const char *icons[]={"sun","grid","battery","house"};
    int colors[]={GOLD,BLUE,GREEN,0xc5a5ff};
    const char *names[]={TR("Solar","Solar"),
        atoi(power[1])<0?TR("Export","Einspeisung"):TR("Grid","Netz"),
        atoi(power[2])<0?TR("Charging","Laden"):TR("Battery","Akku"),
        TR("Home","Haus")};
    int shape=0;
    for (int i=0;i<4;i++) shape=shape*3+(energy_valid(i)?1+(atoi(power[i])<0):0);
    if (energy_empty) shape=-1;
    bool update=energy_mode<=1 && power_box && shape==power_shape && !energy_day_changed;
    if (!update) {
        if (power_box) lv_obj_clean(power_box);
        else {
            power_box=block(page_body?page_body:lv_screen_active(),0,0,1024,600,BASE,0);
            lv_obj_set_style_bg_opa(power_box,LV_OPA_TRANSP,0);
        }
        energy_day_changed=false;
        power_shape=shape;
        if (energy_empty) {
            lv_obj_t *o=block(power_box,92,153,840,272,0x1c2633,24);
            symbol(o,388,34,64,GOLD,"bolt");
            center(o,10,124,820,TR("Set up electricity sources","Stromquellen einrichten"),WHITE,F(24));
            center(o,10,174,820,TR("Home Assistant  /  Settings  /  Dashboards  /  Energy",
                                    "Home Assistant  /  Einstellungen  /  Dashboards  /  Energie"),MUTED,F(20));
        } else {
            energy_tabs(power_box);
            if (energy_mode==1) energy_profile(power_box);
            else if (energy_mode==2) energy_flow(power_box);
            else if (energy_mode==3) energy_balance(power_box);
            else if (hourly_view) energy_today(power_box);
            else distribution(power_box);
        }
    }
    if (energy_empty || energy_mode>=2) return;
    for (int i=0;i<4;i++) {
        char label[32]="-";
        double w=fabs(atof(power[i]));
        if (energy_valid(i)) {
            if (w>=1000) snprintf(label,sizeof label,"%.2f kW",w/1000);
            else snprintf(label,sizeof label,"%.0f W",w);
        }
        if (energy_mode==1) {
            char legend[64];
            snprintf(legend,sizeof legend,"%s  %s",names[i],label);
            if (update) power_reading(power_values[i],legend,fit(legend,228,F(18)));
            else {
                bool hidden=hidden_curves&(1<<i);
                lv_obj_t *button=block(power_box,18+i*250,452,238,55,hidden?0x151b25:0x253448,16);
                power_values[i]=center(button,4,16,230,legend,hidden?MUTED:colors[i],fit(legend,228,F(18)));
                click(button,energy_press,-1-i);
            }
            continue;
        }
        if (update) {
            power_reading(power_values[i],label,fit(label,200,F(32)));
            continue;
        }
        int c=energy_valid(i)?colors[i]:MUTED;
        lv_obj_t *o=block(power_box,18+i*250,139,238,89,0x1c2633,22);
        lv_obj_t *disc=block(o,12,7,34,34,c,21);
        lv_obj_set_style_bg_opa(disc,34,0);
        symbol(disc,5,5,24,c,icons[i]);
        text(o,54,11,174,names[i],c,fit(names[i],159,F(20)));
        power_values[i]=text(o,19,44,200,label,WHITE,fit(label,200,F(32)));
    }
}
