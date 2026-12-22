/* Local edit state is independent of translated captions and incoming refreshes. */

struct editor_spec {
    char kind[20], unit[17], initial[193];
    double low, high, step;
};
static struct editor_spec editor;
static char edit_key[11], edit_label[49], edit_value[193];
static int edit_layer, edit_cursor, edit_stage, edit_date[3], edit_clock[5];
static lv_obj_t *edit_readout, *edit_hint, *edit_ok;
static bool edit_event, edit_date_mode, edit_time_mode, edit_range, edit_duration, edit_numeric;
static int edit_limit;

static bool entry_hex(const char *src, char *out, size_t size)
{
    size_t n=strlen(src);
    if (n%2 || n/2>=size || strspn(src,"0123456789abcdef")!=n) return false;
    for (size_t i=0;i<n;i+=2) {
        char pair[]={src[i],src[i+1],0};
        unsigned byte=strtol(pair,NULL,16);
        if (byte<32 || byte==127) return false;
        *out++=(char)byte;
    }
    *out=0;
    return true;
}

static bool parse_entry(char *s, struct editor_spec *spec)
{
    char *kind=strsep(&s,"|");
    if (!*kind || strlen(kind)>=sizeof spec->kind) return false;
    strcpy(spec->kind,kind);
    double *values[]={&spec->low,&spec->high,&spec->step};
    for (int i=0;i<3;i++) {
        if (!s) return false;
        char *field=strsep(&s,"|"), *end;
        *values[i]=strtod(field,&end);
        if (field==end || *end || !isfinite(*values[i])) return false;
    }
    if (!s) return false;
    char *unit=strsep(&s,"|");
    return s && entry_hex(unit,spec->unit,sizeof spec->unit) &&
           entry_hex(s,spec->initial,sizeof spec->initial);
}

static int month_days(int year, int month)
{
    static const int days[]={31,28,31,30,31,30,31,31,30,31,30,31};
    return days[month-1]+(month==2 && !(year%4) && (year%100 || !(year%400)));
}

static void begin_edit(const char *key, const char *label, const struct editor_spec *spec)
{
    editor=*spec;
    const char *kind=editor.kind;
    edit_event=!strncmp(kind,"event_",6);
    if (edit_event) kind+=6;
    edit_range=EQ(kind,"range");
    edit_date_mode=edit_event || EQ(kind,"date") || EQ(kind,"datetime");
    edit_time_mode=edit_range || EQ(kind,"time") || EQ(kind,"datetime");
    edit_duration=EQ(kind,"duration");
    edit_numeric=EQ(kind,"integer") || EQ(kind,"number") || EQ(kind,"delta") || EQ(kind,"siren");
    edit_stage=edit_layer=0;
    edit_limit=edit_event ? (edit_range ? 73 : edit_time_mode ? 79 : 85) : 96;
    if (EQ(kind,"text")) edit_limit=LV_CLAMP(0,editor.high,96);
    memset(edit_clock,0,sizeof edit_clock);
    if (edit_duration) {
        int seconds=LV_CLAMP(1,atoi(editor.initial),86400);
        edit_clock[0]=seconds/3600;
        edit_clock[1]=seconds/60%60;
        edit_clock[2]=seconds%60;
    } else if (edit_date_mode || edit_time_mode) {
        if (sscanf(editor.initial,"%4d-%2d-%2d %2d:%2d",edit_date,edit_date+1,edit_date+2,edit_clock,edit_clock+1)!=5 ||
            edit_date[0]<1 || edit_date[0]>9999 || edit_date[1]<1 || edit_date[1]>12 ||
            edit_date[2]<1 || edit_date[2]>month_days(edit_date[0],edit_date[1]) ||
            edit_clock[0]<0 || edit_clock[0]>23 || edit_clock[1]<0 || edit_clock[1]>59) return;
        edit_clock[2]=(edit_clock[0]+1)%24;
        edit_clock[3]=edit_clock[1];
    }
    strcpy(edit_value,edit_date_mode || edit_time_mode || edit_duration ? "" : editor.initial);
    edit_cursor=LV_TEXTAREA_CURSOR_LAST;
    strcpy(edit_key,key);
    strcpy(edit_label,label);
    dirty=true;
}

static bool calendar_stage(void) { return !edit_stage && (edit_date_mode || edit_time_mode || edit_duration); }

static bool entry_value(char *out, size_t size)
{
    int *t=edit_clock;
    if (edit_duration) {
        int seconds=t[0]*3600+t[1]*60+t[2];
        snprintf(out,size,"%d",seconds);
        return seconds>0 && seconds<=86400;
    }
    if (edit_date_mode || edit_time_mode) {
        int n=0;
        if (edit_date_mode) n=snprintf(out,size,"%04d-%02d-%02d",edit_date[0],edit_date[1],edit_date[2]);
        if (edit_time_mode) n+=snprintf(out+n,size-n,"%s%02d:%02d",n?" ":"",t[0],t[1]);
        if (edit_range) {
            if (t[0]==t[2] && t[1]==t[3]) return false;
            n+=snprintf(out+n,size-n," %02d:%02d",t[2],t[3]);
        }
        if (edit_event && edit_stage) {
            if (!edit_value[strspn(edit_value," ")]) return false;
            snprintf(out+n,size-n," %s",edit_value);
        }
        return !edit_event || edit_date[0]<9999;
    }
    snprintf(out,size,"%s",edit_value);
    if (EQ(editor.kind,"siren")) {
        int duration, volume;
        char extra;
        return sscanf(out,"%4d %3d%c",&duration,&volume,&extra)==2 &&
               strchr(out,' ') && duration>=1 && duration<=3600 && volume>=1 && volume<=100;
    }
    if (edit_numeric) {
        char *end, *p=out+(*out=='-');
        if (EQ(editor.kind,"number")) {
            char *comma=strchr(p,',');
            if (comma) *comma='.';
        }
        if (*p<'0' || *p>'9') return false;
        p+=strspn(p,"0123456789");
        if (*p=='.' && EQ(editor.kind,"number") && p[1]) p+=1+strspn(p+1,"0123456789");
        if (*p) return false;
        double v=strtod(out,&end);
        if (*end || !isfinite(v) || v<editor.low || v>editor.high || (EQ(editor.kind,"delta") && !v)) return false;
        double ticks=editor.step>0 ? (v-editor.low)/editor.step : 0;
        return fabs(ticks-round(ticks))<=1e-6;
    }
    int length=0;
    for (const unsigned char *p=(unsigned char *)out; *p; p++) length+=(*p & 192)!=128;
    return length>=editor.low && length<=edit_limit && (!editor.low || out[strspn(out," ")]);
}

static void entry_status(void)
{
    char value[256]={0}, hint[150];
    bool ok=entry_value(value,sizeof value);
    if (calendar_stage()) {
        int *t=edit_clock;
        if (!ok) snprintf(hint,sizeof hint,"%s",TR("Invalid time","Zeit korrigieren"));
        else if (edit_duration) snprintf(hint,sizeof hint,"%02d:%02d:%02d",t[0],t[1],t[2]);
        else if (edit_date_mode) {
            int n=snprintf(hint,sizeof hint,"%02d.%02d.%04d",edit_date[2],edit_date[1],edit_date[0]);
            if (!german) n=snprintf(hint,sizeof hint,"%.10s",value);
            if (edit_time_mode) n+=snprintf(hint+n,sizeof hint-n,"   %02d:%02d",t[0],t[1]);
            if (edit_range) snprintf(hint+n,sizeof hint-n," - %02d:%02d%s",t[2],t[3],
                t[2]*60+t[3]<t[0]*60+t[1] ? " (+1)" : "");
        } else snprintf(hint,sizeof hint,"%.5s",value);
    }
    else if (EQ(editor.kind,"siren")) snprintf(hint,sizeof hint,"%s",TR("Seconds 1-3600  +  volume 1-100%","Sekunden 1-3600  +  Lautstärke 1-100%"));
    else if (edit_numeric) snprintf(hint,sizeof hint,"%g ... %g %s    %s %g",editor.low,editor.high,editor.unit,TR("Step","Schritt"),editor.step);
    else {
        int n=0;
        for (const unsigned char *p=(unsigned char *)edit_value; *p; p++) n+=(*p & 192)!=128;
        snprintf(hint,sizeof hint,"%d / %d",n,edit_limit);
    }
    lv_label_set_text(edit_hint,hint);
    lv_obj_set_style_text_color(edit_hint,lv_color_hex(ok?BLUE:PEACH),0);
    lv_obj_set_style_bg_color(edit_ok,lv_color_hex(ok?BLUE:MUTED),0);
    lv_obj_set_clickable(edit_ok,ok);
}

static void edit_press(lv_event_t *e)
{
    int key=arg(e);
    if (key==-1 || key==-2) {
        if (key==-2) {
            char value[256]={0};
            if (!entry_value(value,sizeof value)) return;
            if (edit_event && !edit_stage) { edit_stage=1; dirty=true; return; }
            if (EQ(edit_key,"design")) design_text(value);
            else if (printf("%d =%s %s\n",detail,edit_key,value)<0 || fflush(stdout)) finish(8);
        }
        if (key==-1 && EQ(edit_key,"design")) design_text(NULL);
        edit_key[0]=0;
        memset(edit_value,0,sizeof edit_value);
        memset(&editor,0,sizeof editor);
        dirty=true;
        return;
    }
    if (key==-3 || key==-5 || key==-6) {
        if (EQ(edit_key,"design")) design_text_layer();
        edit_cursor=lv_textarea_get_cursor_pos(edit_readout);
        if (key==-6) edit_stage=0;
        else edit_layer=edit_layer==(key==-3?1:2) ? 0 : key==-3?1:2;
        dirty=true;
        return;
    }
    if (key==-4) lv_textarea_delete_char(edit_readout);
    else if (key==-7) lv_textarea_set_text(edit_readout,"");
    else {
        char value[3]={(char)key,0,0};
        if (key>=128) { value[0]=(char)195; value[1]=(char)(key-64); }
        lv_textarea_add_text(edit_readout,value);
    }
}

static lv_obj_t *edit_button(lv_obj_t *root,int x,int y,int w,const char *label,int key)
{
    lv_obj_t *b=block(root,x,y,w,65,key==-2?BLUE:0x303b4b,16);
    center(b,0,19,w,label,key==-2?BASE:WHITE,F(24));
    click(b,edit_press,key);
    if (key==-4) lv_obj_add_event_cb(b,edit_press,LV_EVENT_LONG_PRESSED_REPEAT,(void *)(intptr_t)key);
    return b;
}

#include "entry_date.h"

static void edit_changed(lv_event_t *e)
{
    lv_obj_t *area=lv_event_get_target_obj(e);
    snprintf(edit_value,sizeof edit_value,"%s",lv_textarea_get_text(area));
    edit_cursor=lv_textarea_get_cursor_pos(area);
    if (EQ(edit_key,"design")) design_find();
    entry_status();
}

static void entry_keys(lv_obj_t *root)
{
    lv_obj_t *a=edit_readout=lv_textarea_create(root);
    lv_obj_set_style_text_font(a,F(24),0);
    lv_obj_set_style_text_color(a,lv_color_hex(WHITE),0);
    lv_obj_set_style_bg_color(a,lv_color_hex(BASE),0);
    lv_obj_set_style_bg_opa(a,255,0);
    lv_obj_set_style_radius(a,15,0);
    lv_obj_set_style_border_width(a,2,LV_PART_CURSOR);
    lv_obj_set_style_border_side(a,LV_BORDER_SIDE_LEFT,LV_PART_CURSOR);
    lv_obj_set_style_border_color(a,lv_color_hex(BLUE),LV_PART_CURSOR);
    lv_obj_set_style_pad_all(a,18,0);
    lv_textarea_set_one_line(a,true);
    lv_obj_set_pos(a,30,78);
    lv_obj_set_size(a,844,70);
    lv_textarea_set_max_length(a,edit_limit);
    lv_textarea_set_text(a,edit_value);
    lv_textarea_set_cursor_click_pos(a,true);
    lv_textarea_set_cursor_pos(a,edit_cursor);
    lv_obj_add_event_cb(a,edit_changed,LV_EVENT_VALUE_CHANGED,NULL);
    edit_button(root,888,80,106,LV_SYMBOL_TRASH,-7);
    if (edit_numeric) {
        for (int i=0;i<10;i++) {
            char s[]={(char)('0'+(i+1)%10),0};
            edit_button(root,30+(i%3)*207,168+(i/3)*79,195,s,*s);
        }
        if (editor.low<0) edit_button(root,237,405,195,"-",'-');
        if (EQ(editor.kind,"number")) edit_button(root,444,405,195,TR(".",","),german?',':'.');
        if (EQ(editor.kind,"siren")) edit_button(root,237,405,402,TR("Space","Leerzeichen"),' ');
        edit_button(root,668,168,325,LV_SYMBOL_BACKSPACE,-4);
        return;
    }
    const char *keys[][4]={
        {"1234567890-","qwertyuiop@","asdfghjkl:'","zxcvbnm.,_?"},
        {"1234567890+","QWERTYUIOP@","ASDFGHJKL:;","ZXCVBNM.,_!"},
        {"!@#$%^&*()=","[]{}<>/\\|~+","'\":;?,._-` ","1234567890 "},
        {"1234567890ß","qwertzuiopü","asdfghjklöä","yxcvbnm.,_?"},
        {"1234567890!","QWERTZUIOPÜ","ASDFGHJKLÖÄ","YXCVBNM.,_:"}
    };
    for (int r=0;r<4;r++) {
        const unsigned char *p=(const unsigned char *)keys[edit_layer+(german && edit_layer!=2?3:0)][r];
        for (int j=0;*p;j++) {
            int key=*p++;
            if (key==195) key=(*p++)+64;
            char s[3]={(char)key,0,0};
            if (key>=128) { s[0]=(char)195; s[1]=(char)(key-64); }
            if (key!=' ') edit_button(root,30+j*88,168+r*79,82,s,key);
        }
    }
    edit_button(root,217,499,100,edit_layer==1?"abc":"ABC",-3);
    edit_button(root,326,499,96,edit_layer==2?"abc":"#+=",-5);
    edit_button(root,431,499,edit_event?141:220,TR("Space","Leer"),' ');
    if (edit_event) edit_button(root,580,499,71,LV_SYMBOL_LEFT,-6);
    edit_button(root,662,499,114,LV_SYMBOL_BACKSPACE,-4);
}

static void edit_view(lv_obj_t *root)
{
    heading(root,30,24,455,edit_event && edit_stage ? TR("Event title","Titel") : EQ(edit_key,"design") ? edit_label : tiles[detail].name,F(24));
    edit_hint=center(root,486,28,508,"",BLUE,F(18));
    edit_button(root,30,499,175,TR("Cancel","Abbrechen"),-1);
    edit_ok=edit_button(root,789,499,205,edit_event && !edit_stage ? TR("Next","Weiter") : TR("Confirm","OK"),-2);
    if (calendar_stage()) time_grid(root); else entry_keys(root);
    if (edit_numeric) center(root,660,277,338,edit_label,MUTED,F(20));
    entry_status();
}
