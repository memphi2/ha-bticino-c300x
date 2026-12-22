/* Each column owns its selection. Only a shorter month changes the day. */
enum { DAY_COLUMN=5, MONTH_COLUMN, YEAR_COLUMN };
static lv_obj_t *day_wheel;
static int year_base;

static void wheel_numbers(lv_obj_t *wheel,int start,int count,int selected,bool cycle)
{
    enum { MAX_OPTIONS=101 };
    char values[MAX_OPTIONS*5]; /* Four digits and a separator or terminator. */
    if (count<1 || count>MAX_OPTIONS || start<0 || start>10000-count)
        return;
    size_t used=0;
    for (int i=0;i<count;i++) {
        size_t remaining=sizeof values-used;
        int n=snprintf(values+used,remaining,"%02d%s",start+i,i+1==count?"":"\n");
        if (n<0 || (size_t)n>=remaining)
            return;
        used+=(size_t)n;
    }
    lv_roller_set_options(wheel,values,cycle?LV_ROLLER_MODE_INFINITE:LV_ROLLER_MODE_NORMAL);
    lv_roller_set_selected(wheel,selected,LV_ANIM_OFF);
}

static void wheel_change(lv_event_t *e)
{
    lv_obj_t *wheel=lv_event_get_target_obj(e);
    int index=arg(e), value=lv_roller_get_selected(wheel);
    if (index<DAY_COLUMN) edit_clock[index]=value;
    else if (index==DAY_COLUMN) edit_date[2]=value+1;
    else {
        if (index==YEAR_COLUMN) {
            edit_date[0]=year_base+value;
            if (value<10 || value>90) {
                int next=LV_CLAMP(1,edit_date[0]-50,9899);
                if (next!=year_base) {
                    year_base=next;
                    wheel_numbers(wheel,year_base,101,edit_date[0]-year_base,false);
                }
            }
        } else edit_date[1]=value+1;
        int days=month_days(edit_date[0],edit_date[1]);
        if (days!=(int)lv_roller_get_option_count(day_wheel)) {
            edit_date[2]=LV_MIN(edit_date[2],days);
            wheel_numbers(day_wheel,1,days,edit_date[2]-1,true);
        }
    }
    entry_status();
}

static void entry_wheel(lv_obj_t *root,int x,int y,int width,int index,int count)
{
    lv_obj_t *wheel=lv_roller_create(root);
    lv_obj_set_style_text_font(wheel,F(32),0);
    lv_obj_set_style_text_line_space(wheel,15,0);
    lv_obj_set_style_text_align(wheel,LV_TEXT_ALIGN_CENTER,0);
    lv_obj_set_style_anim_duration(wheel,175,0);
    lv_obj_set_style_text_color(wheel,lv_color_hex(MUTED),0);
    lv_obj_set_style_bg_color(wheel,lv_color_hex(BASE),0);
    lv_obj_set_style_bg_opa(wheel,255,0);
    lv_obj_set_style_radius(wheel,18,0);
    lv_obj_set_style_text_color(wheel,lv_color_hex(BASE),LV_PART_SELECTED);
    lv_obj_set_style_bg_color(wheel,lv_color_hex(BLUE),LV_PART_SELECTED);
    lv_obj_set_style_bg_opa(wheel,255,LV_PART_SELECTED);
    if (index==MONTH_COLUMN) {
        lv_roller_set_options(wheel,TR("Jan\nFeb\nMar\nApr\nMay\nJun\nJul\nAug\nSep\nOct\nNov\nDec",
            "Jan\nFeb\nMrz\nApr\nMai\nJun\nJul\nAug\nSep\nOkt\nNov\nDez"),LV_ROLLER_MODE_INFINITE);
        lv_roller_set_selected(wheel,edit_date[1]-1,LV_ANIM_OFF);
    } else if (index==YEAR_COLUMN) {
        year_base=LV_CLAMP(1,edit_date[0]-50,9899);
        wheel_numbers(wheel,year_base,101,edit_date[0]-year_base,false);
    } else if (index==DAY_COLUMN) {
        day_wheel=wheel;
        wheel_numbers(wheel,1,count,edit_date[2]-1,true);
    } else wheel_numbers(wheel,0,count,edit_clock[index],!edit_duration);
    lv_roller_set_visible_row_count(wheel,edit_range && index<DAY_COLUMN?3:5);
    lv_obj_set_width(wheel,width);
    lv_obj_set_pos(wheel,x,y);
    lv_obj_add_event_cb(wheel,wheel_change,LV_EVENT_VALUE_CHANGED,(void *)(intptr_t)index);
}

static void time_grid(lv_obj_t *root)
{
    if (edit_duration || edit_date_mode) {
        const char *labels[]={TR("Hours","Stunden"),TR("Minutes","Minuten"),TR("Seconds","Sekunden"),
                              TR("Day","Tag"),TR("Month","Monat"),TR("Year","Jahr")};
        int w=edit_time_mode?172:210;
        for (int i=0;i<3;i++) {
            int x=(edit_time_mode?30:181)+i*(w+16);
            center(root,x,120,w,labels[i+(edit_duration?0:3)],MUTED,F(20));
            entry_wheel(root,x,165,w,edit_duration?i:DAY_COLUMN+i,
                        edit_duration?(i?60:25):month_days(edit_date[0],edit_date[1]));
        }
    }
    if (edit_time_mode) {
        int x=edit_date_mode?627:295, w=edit_date_mode?162:196;
        for (int r=0;r<(edit_range?2:1);r++) {
            int y=edit_range?107+r*205:165;
            center(root,x,y-37,2*w+38,edit_range?(r?TR("End","Ende"):"Start"):TR("Time","Uhrzeit"),MUTED,F(20));
            entry_wheel(root,x,y,w,r*2,24);
            center(root,x+w,y+(edit_range?50:103),38,":",WHITE,F(32));
            entry_wheel(root,x+w+38,y,w,r*2+1,60);
        }
    }
}
