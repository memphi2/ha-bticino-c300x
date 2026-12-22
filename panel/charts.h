/* Keep missing intervals blank. Each visible slot holds at most one day. */
struct chart {
    int index;
    bool energy;
    char end[6], unit[13];
    double samples[144], low, high, sum;
    int hours, count;
    int valid;
};
static struct chart plots[16];
static bool chart_limit(char *text, double *out)
{
    if (!text || !*text) return false;
    if (EQ(text,"-")) return true;
    char *tail;
    double v = strtod(text,&tail);
    if (*tail || !isfinite(v) || fabs(v)>1e12) return false;
    *out=v;
    return true;
}

static bool chart_line(char *s)
{
    char *slot = strsep(&s, "\t");
    if (!digits(slot, 3) || !s)
        return false;
    int i = atoi(slot);
    if (i >= COUNT)
        return false;
    struct chart *p = &plots[i % 16];
    *p = (struct chart){.index = i};
    dirty = changed[i] = true;
    if (EQ(s, "-"))
        return true;
    char *kind = strsep(&s, "\t"), *end = strsep(&s, "\t"), *unit = strsep(&s, "\t");
    if (!s || (!EQ(kind, "E") && !EQ(kind, "M")) || strlen(end) != 5 || strlen(unit) > 12)
        return false;
    p->energy = EQ(kind, "E");
    strcpy(p->end, end);
    strcpy(p->unit, unit);
    degrees(p->unit);
    char *hours=strsep(&s,"\t"), *count=strsep(&s,"\t");
    if (!hours || !count || !digits(hours,2) || !digits(count,3)) return false;
    p->hours=atoi(hours);
    p->count=atoi(count);
    if (p->hours<1 || p->hours>24 ||
        (p->count!=p->hours && p->count!=p->hours*6)) return false;
    double low=NAN, high=NAN;
    if (!chart_limit(strsep(&s,"\t"),&low) || !chart_limit(strsep(&s,"\t"),&high) ||
        (isfinite(low) && isfinite(high) && low>=high)) return false;
    for (int h = 0; h < p->count; h++) {
        char *value = strsep(&s, ",");
        if (!value || !*value)
            return false;
        if (EQ(value, "-")) {
            p->samples[h] = NAN;
            continue;
        }
        char *tail;
        double v = strtod(value, &tail);
        if (*tail || !isfinite(v) || fabs(v) > 1e18)
            return false;
        p->samples[h] = v;
        p->low = p->valid ? fmin(p->low, v) : v;
        p->high = p->valid ? fmax(p->high, v) : v;
        p->sum += v;
        p->valid++;
    }
    if (s) return false;
    if (p->energy) {
        p->low=fmin(0,p->low);
        p->high=fmax(0,p->high);
    }
    if (isfinite(low)) p->low=low;
    if (isfinite(high)) p->high=high;
    if (p->high<=p->low) {
        if (isfinite(low)) p->high=p->low+1;
        else if (isfinite(high)) p->low=p->high-1;
    }
    return true;
}
static struct chart *hourly(int i)
{
    struct chart *p = &plots[i % 16];
    return p->valid && p->index == i ? p : NULL;
}
static void draw_hours(lv_event_t *e, struct chart *p, int color, int w, int h)
{
    double lo = p->low, hi = p->high;
    double span = hi-lo;
    int zero = span>0 ? 3+(int)((hi-fmin(hi,fmax(lo,0)))/span*(h-6)) : h/2;
    int last_x = 0, last_y = 0;
    for (int j = 0; j < p->count; j++) {
        if (!isfinite(p->samples[j]))
            continue;
        int x = 2 + (2 * j + 1) * w / (2*p->count);
        double value = fmin(hi,fmax(lo,p->samples[j]));
        int y = span>0 ? 3+(int)((hi-value)/span*(h-6)) : h/2;
        if (p->energy) {
            if (!span)
                zero = y = h - 3;
            int width = LV_CLAMP(2,w/p->count-2,14);
            int inset = LV_MIN(abs(zero - y) / 2, width / 2);
            int sign = y > zero ? 1 : -1;
            stroke(e, x, zero + sign * inset, x, y - sign * inset, LV_MAX(2, 2 * inset), color);
        } else {
            if (j && isfinite(p->samples[j - 1]))
                stroke(e, last_x, last_y, x, y, w < 240 ? 2 : 3, color);
            stroke(e, x, y, x + 1, y, w < 240 ? 2 : 5, color);
        }
        last_x = x;
        last_y = y;
    }
}
