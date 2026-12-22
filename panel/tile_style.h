/* Each touch target has three two-bit actions. Higher bits select the layout. */
enum {
    TILE_VERTICAL = 1 << 13, TILE_HIDE_STATE = 1 << 14,
    TILE_INLINE = 1 << 16, TILE_PICTURE = 1 << 21
};

static struct {
    lv_timer_t *timer;
    lv_obj_t *owner;
    int slot, action;
} tap;
static lv_point_t tile_down;
static uint32_t tile_pressed;
static bool tile_moved;

static void tile_do(int i, int command)
{
    if (waiting || detail >= 0 || page != slot_page(i) || unavailable(&tiles[i])) return;
    if (command == 1) navigate_to(100+i);
    else if (command == 2) send_action(i, 0);
    else if (command >= 4 && command < 10) {
        if (printf("%d gesture%d\n", i, command-4)<0 || fflush(stdout)) finish(8);
    }
}

static int tile_command(unsigned style, int gesture)
{
    if (style & (1u << (22+gesture))) return 4+gesture;
    return (style >> (gesture*2)) & 3;
}

static void feature_press(lv_event_t *e)
{
    int row=arg(e)/3, i=row%COUNT;
    if (waiting || detail>=0 || page != slot_page(i) || unavailable(&tiles[i])) return;
    const char *names[] = {"press","step-","step+"};
    if (printf("%d %s%s\n",i,row>=COUNT?"^":"",names[arg(e)%3])<0 || fflush(stdout)) finish(8);
}

static void feature_button(lv_obj_t *o, int x, int y, int w, int code, const char *name)
{
    lv_obj_t *button = block(o,x,y,w,42,0x354352,19);
    center(button,0,10,w,name,WHITE,F(18));
    if (code<0) click(button,navigate,100-code-1);
    else click(button,feature_press,code);
}

static void tile_delay(lv_timer_t *timer)
{
    (void)timer;
    tap.timer = NULL;
    tap.owner = NULL;
    tile_do(tap.slot, tap.action);
}

static void cancel_tap(void)
{
    if (tap.timer) lv_timer_delete(tap.timer);
    tap.timer = NULL;
    tap.owner = NULL;
}

static void tile_touch(lv_event_t *e)
{
    lv_obj_t *owner = lv_event_get_current_target_obj(e);
    lv_event_code_t event = lv_event_get_code(e);
    if (event == LV_EVENT_DELETE) {
        if (owner == tap.owner) cancel_tap();
        return;
    }
    if (!lv_indev_active() || waiting) return;
    lv_point_t pt;
    lv_indev_get_point(lv_indev_active(), &pt);
    if (event == LV_EVENT_PRESSED) {
        tile_down = pt;
        tile_pressed = lv_tick_get();
        tile_moved = false;
        return;
    }
    if (abs(pt.x-tile_down.x)>14 || abs(pt.y-tile_down.y)>14) tile_moved = true;
    if (event != LV_EVENT_CLICKED || tile_moved) return;
    int i = arg(e)/2;
    bool icon = arg(e)%2;
    int gesture = icon ? 3 : 0;
    int single = tile_command(tiles[i].style,gesture);
    int twice = tile_command(tiles[i].style,gesture+2);
    if (twice == 3) twice = 0;
    if (!single) single = icon && (tiles[i].mask & 1) ? 2 : 1;
    bool repeat = tap.owner == owner;
    if (tap.timer) {
        cancel_tap();
        if (!repeat) {
            /* A different target completes the first single tap. */
            tile_do(tap.slot, tap.action);
            if (waiting || detail >= 0) return;
        }
    }
    if (lv_tick_elaps(tile_pressed) >= 500) {
        tile_do(i, tile_command(tiles[i].style,gesture+1));
    } else if (repeat) {
        tile_do(i, twice);
    } else if (twice) {
        tap.owner = owner;
        tap.slot = i;
        tap.action = single;
        tap.timer = lv_timer_create(tile_delay, 275, NULL);
        lv_timer_set_repeat_count(tap.timer, 1);
    } else tile_do(i, single);
}

static void tile_target(lv_obj_t *obj, int id)
{
    bind_page_target(obj);
    lv_obj_set_clickable(obj, true);
    lv_obj_set_press_lock(obj, true);
    lv_obj_set_style_bg_opa(obj, LV_OPA_80, LV_STATE_PRESSED);
    const lv_event_code_t events[] = {LV_EVENT_PRESSED, LV_EVENT_PRESSING, LV_EVENT_CLICKED, LV_EVENT_DELETE};
    for (unsigned j = 0; j < sizeof events / sizeof *events; j++)
        lv_obj_add_event_cb(obj, tile_touch, events[j], (void *)(intptr_t)id);
}

static bool inline_parse(struct feature_row *t, char *row)
{
    if (*row == 'D') {
        if (!row[1] || strlen(row)>25 || strchr(row,'\t')) return false;
        t->inline_count = 1;
        strcpy(t->inline_labels[0],row+1);
        return true;
    }
    if (*row=='N' || *row=='A') {
        bool needle=*row++=='N';
        char *pos=strsep(&row,needle ? ":" : "#");
        if (!digits(pos,4) || atoi(pos)>1000) return false;
        t->inline_pos=atoi(pos);
        t->inline_count=needle ? -4 : -3;
        while (row) {
            char *rgb=strsep(&row,":");
            int j=t->band_count;
            if (j>=INLINE_CHOICES) return false;
            if (needle) {
                char *start=strsep(&rgb,"#");
                if (!rgb || !digits(start,4)) return false;
                int v=atoi(start);
                if (v>1000 || (j && v<t->starts[j-1])) return false;
                t->starts[j]=v;
            } else if (row) return false;
            if (strlen(rgb)!=6 || strspn(rgb,"0123456789abcdef")!=6) return false;
            t->colors[j]=(int)strtoul(rgb,NULL,16);
            t->band_count++;
        }
        return true;
    }
    if (*row == 'R' || *row == 'G') {
        if (*row == 'G') {
            char *rgb = strchr(row, '#');
            if (rgb) {
                *rgb++ = 0;
                if (strlen(rgb) != 6 || strspn(rgb, "0123456789abcdef") != 6) return false;
                t->gauge_rgb = 1 + (int)strtoul(rgb, NULL, 16);
            }
        }
        if (!digits(row+1,4) || atoi(row+1)>1000) return false;
        t->inline_count = *row=='G' ? -2 : -1;
        t->inline_pos = atoi(row+1);
        return true;
    }
    if (*row=='P') { t->dropdown=true; row++; }
    while (row) {
        char *cell = strsep(&row,"\t");
        int j = t->inline_count++;
        if (j>=(t->dropdown ? INLINE_CHOICES : 3)) return false;
        if (t->dropdown && (*cell!='B' && *cell!='S')) return false;
        if (EQ(cell,"+")) return j==2 && !row;
        if (*cell=='W') {
            if (!cell[1] || strlen(cell)>25) return false;
            strcpy(t->inline_labels[j],cell+1);
            continue;
        }
        if (*cell=='C' && (strlen(cell)!=17 || strspn(cell+11,"0123456789abcdef")!=6)) return false;
        if ((*cell!='C' && *cell!='S' && *cell!='B') || strlen(cell)<12 || strlen(cell)>35) return false;
        t->inline_selected[j] = *cell=='S';
        memcpy(t->inline_keys[j],cell+1,10);
        if (strspn(t->inline_keys[j],"0123456789abcdef")!=10) return false;
        if (*cell=='C') {
            t->inline_labels[j][0]=1;
            strcpy(t->inline_labels[j]+1,cell+11);
        } else strcpy(t->inline_labels[j],cell+11);
    }
    return true;
}

static bool parse_features(struct tile *tile, char *row)
{
    char *next = *row=='~' ? row : strstr(row,"\t~");
    if (next) {
        if (next!=row) *next++=0;
        next++;
        char *header=strsep(&next,"\t");
        char *pos=header;
        char *style=strsep(&pos," ");
        if (!pos || strlen(style)!=9 || strspn(style,"0123456789abcdef")!=9 ||
            (!EQ(pos,"-1") && !digits(pos,4)) || atoi(pos)>1000) return false;
        struct feature_row *r=&tile->features[1];
        r->style=strtoul(style+1,NULL,16);
        r->pos=atoi(pos);
        if (!r->style || (r->style>>31) || (next && !inline_parse(r,next))) return false;
    }
    return *row=='~' || inline_parse(&tile->features[0],row);
}

static bool alternate[COUNT];

static void switch_row(lv_event_t *e)
{
    int i=arg(e);
    if (waiting || detail>=0 || page!=slot_page(i)) return;
    alternate[i]=!alternate[i];
    dirty=changed[i]=true;
}

static void inline_action(lv_event_t *e)
{
    int row = arg(e)/3, i = row%COUNT, j = arg(e)%3;
    struct feature_row *t = &tiles[i].features[row/COUNT];
    const char *prefix = row>=COUNT ? "^" : "";
    if (waiting || detail>=0 || page != slot_page(i) || unavailable(&tiles[i])) return;
    if (t->dropdown) {
        j = lv_dropdown_get_selected(lv_event_get_target_obj(e));
        if (j>=0 && j<t->inline_count &&
            (printf("%d %s!%s\n",i,prefix,t->inline_keys[j])<0 || fflush(stdout))) finish(8);
    } else if (t->inline_count<0 || (t->style & TILE_RANGE)) {
        int value = lv_slider_get_value(lv_event_get_target_obj(e));
        int original = t->style & TILE_RANGE ? t->pos : t->inline_pos;
        if (EQ(tiles[i].domain,"light") ? !light_update(e,value,original) : value==original)
            return;
        if (printf("%d %srange %d\n", i, prefix, value)<0 || fflush(stdout)) finish(8);
    } else if (j<t->inline_count && *t->inline_keys[j]) {
        if (printf("%d %s!%s\n",i,prefix,t->inline_keys[j])<0 || fflush(stdout)) finish(8);
    }
}

static int selected_ink(int color)
{
    return lv_color_brightness(lv_color_hex(color)) < 128 ? WHITE : BASE;
}

/* A swipe preview builds its cards from the next page's rows, which stay
 * in tiles[] only while the cards are made: its dials keep their own copy. */
static bool previewing;
struct dial_copy { struct feature_row row; int color; };

static void dial_drawn(lv_event_t *e, const struct feature_row *r, int color);
static void tile_dial(lv_event_t *e)
{
    int row=arg(e);
    const struct tile *t=&tiles[row%COUNT];
    dial_drawn(e,&t->features[row/COUNT],accent(t));
}
static void preview_dial(lv_event_t *e)
{
    const struct dial_copy *copy=lv_event_get_user_data(e);
    dial_drawn(e,&copy->row,copy->color);
}
static void free_dial(lv_event_t *e)
{
    lv_free(lv_event_get_user_data(e));
}

static void dial_drawn(lv_event_t *e, const struct feature_row *r, int color)
{
    lv_area_t box;
    lv_obj_get_coords(lv_event_get_target_obj(e),&box);
    lv_draw_arc_dsc_t d;
    lv_draw_arc_dsc_init(&d);
    d.center=(lv_point_t){(box.x1+box.x2)/2,box.y2-3};
    d.radius=LV_MIN(lv_area_get_height(&box)-5,lv_area_get_width(&box)/2-2);
    d.width=LV_CLAMP(6,d.radius/6,15);
    d.start_angle=180;
    d.end_angle=360;
    d.color=lv_color_hex(0x394857);
    lv_layer_t *layer=lv_event_get_layer(e);
    lv_draw_arc(layer,&d);
    int angle=180+(r->inline_pos*180+500)/1000;
    if (r->inline_count==-3) {
        d.color=lv_color_hex(r->band_count ? r->colors[0] : color);
        d.end_angle=angle;
        if (angle>180) lv_draw_arc(layer,&d);
        return;
    }
    for (int j=0;j<=r->band_count;j++) {
        d.end_angle=j==r->band_count ? 360 : 180+(r->starts[j]*180+500)/1000;
        d.color=lv_color_hex(color);
        if (d.end_angle>d.start_angle) lv_draw_arc(layer,&d);
        d.start_angle=d.end_angle;
        if (j<r->band_count) color=r->colors[j];
    }
    lv_draw_line_dsc_t line;
    lv_draw_line_dsc_init(&line);
    line.p1.x=d.center.x;
    line.p1.y=d.center.y;
    double radians=angle*3.141592653589793/180;
    line.p2.x=d.center.x+round(d.radius*cos(radians));
    line.p2.y=d.center.y+round(d.radius*sin(radians));
    line.width=5;
    line.color=lv_color_hex(BASE);
    lv_draw_line(layer,&line);
    line.width=3;
    line.color=lv_color_hex(WHITE);
    lv_draw_line(layer,&line);
}

static void inline_controls(lv_obj_t *o, int row, int x, int cy, int width, int color)
{
    int i = row%COUNT;
    struct feature_row *t = &tiles[i].features[row/COUNT];
    int count = t->inline_count;
    if (t->dropdown) {
        char labels[INLINE_CHOICES * 25];
        size_t used=0;
        int selected=-1;
        for (int j=0; j<count; j++) {
            if (j) labels[used++]='\n';
            size_t len=strlen(t->inline_labels[j]);
            memcpy(labels+used,t->inline_labels[j],len);
            used+=len;
            if (t->inline_selected[j]) selected=j;
        }
        labels[used]=0;
        lv_obj_t *picker=lv_dropdown_create(o);
        lv_dropdown_set_options(picker,labels);
        lv_obj_set_size(picker,width,42);
        lv_obj_set_pos(picker,x,cy-21);
        if (selected>=0) lv_dropdown_set_selected(picker,selected);
        else lv_dropdown_set_text(picker,TR("Choose","Auswahl"));
        lv_obj_t *list=lv_dropdown_get_list(picker);
        for (int k=0;k<2;k++) {
            lv_obj_t *part=k ? list : picker;
            lv_obj_set_style_bg_color(part,lv_color_hex(0x354352),0);
            lv_obj_set_style_bg_opa(part,LV_OPA_COVER,0);
            lv_obj_set_style_text_color(part,lv_color_hex(WHITE),0);
            lv_obj_set_style_text_font(part,F(16),0);
            lv_obj_set_style_pad_all(part,10,0);
            lv_obj_set_style_border_width(part,0,0);
        }
        lv_obj_set_style_max_height(list,270,0);
        lv_obj_set_style_text_line_space(list,24,0);
        lv_obj_add_event_cb(picker,inline_action,LV_EVENT_VALUE_CHANGED,(void *)(intptr_t)(row*3));
        return;
    }
    if (count==-3 || count==-4) {
        bool single=!tiles[i].features[1].style;
        int height=single && x==20 ? LV_CLAMP(42,lv_obj_get_style_height(o,0)/2-6,124) : 42;
        lv_obj_t *dial=block(o,x,cy+21-height,width,height,BASE,0);
        lv_obj_set_style_bg_opa(dial,LV_OPA_TRANSP,0);
        struct dial_copy *copy=previewing ? lv_malloc(sizeof *copy) : NULL;
        if (copy) {
            *copy=(struct dial_copy){*t,accent(&tiles[i])};
            lv_obj_add_event_cb(dial,preview_dial,LV_EVENT_DRAW_MAIN,copy);
            lv_obj_add_event_cb(dial,free_dial,LV_EVENT_DELETE,copy);
        } else if (!previewing) lv_obj_add_event_cb(dial,tile_dial,LV_EVENT_DRAW_MAIN,(void *)(intptr_t)row);
        return;
    }
    if (count==-2) {
        if (t->gauge_rgb) color = t->gauge_rgb - 1;
        lv_obj_t *track = block(o,x,cy-7,width,14,0x354352,7);
        if (t->inline_pos) block(track,0,0,LV_MAX(1,width*t->inline_pos/1000),14,color,7);
        return;
    }
    if (count<0) {
        lv_obj_t *bar = track_bar(o,x+7,cy-11,width-14,t->inline_pos,color);
        if (EQ(tiles[i].domain,"light"))
            lv_obj_add_event_cb(bar,inline_action,LV_EVENT_VALUE_CHANGED,(void *)(intptr_t)(row*3));
        lv_obj_add_event_cb(bar,inline_action,LV_EVENT_RELEASED,(void *)(intptr_t)(row*3));
        return;
    }
    int w = (width+4)/count-4;
    for (int j=0; j<count; j++) {
        int left = x+j*(w+4);
        if (!*t->inline_keys[j]) {
            char *title=t->inline_labels[j];
            if (count>1 && *title) {
                char parts[25];
                strcpy(parts,title);
                char *value=strchr(parts,' ');
                lv_obj_t *b=block(o,left,cy-21,w,42,0x354352,12);
                if (value) {
                    *value++=0;
                    degrees(value);
                    center(b,1,2,w-2,parts,MUTED,F(14));
                    center(b,1,20,w-2,value,WHITE,F(16));
                } else center(b,1,11,w-2,title,WHITE,F(16));
                click(b,navigate,100+i);
            } else feature_button(o,left,cy-21,w,-1-i,*title ? title : LV_SYMBOL_RIGHT);
            continue;
        }
        if (t->inline_labels[j][0]==1) {
            lv_obj_t *chip = block(o,left,cy-21,w,42,strtol(t->inline_labels[j]+1,NULL,16),21);
            lv_obj_set_style_border_width(chip,1,0);
            lv_obj_set_style_border_color(chip,lv_color_hex(MUTED),0);
            click(chip,inline_action,row*3+j);
            continue;
        }
        bool active = t->inline_selected[j];
        lv_obj_t *b = block(o,left,cy-21,w,42,active ? color : 0x354352,19);
        const char *label=t->inline_labels[j];
        lv_point_t bounds;
        lv_text_get_size(&bounds,label,F(16),0,0,LV_COORD_MAX,LV_TEXT_FLAG_NONE);
        bool wrap=bounds.x>w-6;
        lv_obj_t *caption=center(b,3,wrap ? 3 : 11,w-6,label,active ? selected_ink(color) : WHITE,
                                 wrap ? F(14) : F(16));
        if (wrap) lv_obj_set_height(caption,36);
        click(b,inline_action,row*3+j);
    }
}

static int row_feature(struct tile *t, int n)
{
    struct feature_row *r=&t->features[n];
    if (n && !r->style) return 0;
    int feature = ((n ? r->style : t->style) >> 17) & 15;
    if (unavailable(t)) return 0;
    if (r->inline_count) return 16;
    if (feature == 1) return 0;
    if (feature>=11) return feature;
    if ((!feature || feature == 3 || feature == 4 || feature == 5 || feature == 7) &&
        t->pos >= 0 && (EQ(t->domain,"light") || EQ(t->domain,"fan") ||
        ((feature == 5 || feature == 7) && (EQ(t->domain,"cover") || EQ(t->domain,"valve"))))) return 3;
    if ((!feature || feature == 2) && (t->mask & 1)) return 2;
    if ((!feature || feature == 6 || feature == 8) && (t->mask & 56)) return 6;
    if ((!feature || feature == 9) && THERMAL(t->domain) && (t->mask & 6)) return 9;
    if ((!feature || feature == 10) && EQ(t->domain,"media_player") && (t->mask & 70)) return 10;
    return 0;
}

static int tile_feature(struct tile *t) { return row_feature(t,0); }

static void draw_feature(lv_obj_t *o,int row,int feature,int x,int cy,int control_w,int c,bool hide)
{
    int i=row%COUNT;
    struct tile *t=&tiles[i];
    struct feature_row *r=&t->features[row/COUNT];
    if (t->features[1].style && (feature==3 || (feature==16 && r->inline_count==-1))) {
        bool compact=control_w<170;
        const char *label=NULL;
        if (EQ(t->domain,"light"))
            label=feature==3 ? (compact?"%":TR("Level","Licht")) : (compact?"K":TR("White","Kelvin"));
        if (EQ(t->domain,"cover"))
            label=feature==3 ? (compact?"%":TR("Height","Stand")) : (compact ? TR("Tilt","Lam.") : TR("Tilt","Winkel"));
        if (label) {
            int pad=compact ? (feature==16 && EQ(t->domain,"cover") ? 42 : 24) : 66;
            text(o,x,cy-10,pad,label,MUTED,F(16));
            x+=pad;
            control_w-=pad;
        }
    }
    if (feature==16) inline_controls(o,row,x,cy,control_w,c);
    if (feature==11) feature_button(o,x,cy-21,control_w,row*3,TR("Press","Drücken"));
    if (feature==12 && (hourly(i) || history[i].count>1))
        trend(o,x,cy-22,control_w,44,i);
    if (feature==13 && (r->style & TILE_RANGE)) {
        lv_obj_t *bar=track_bar(o,x+7,cy-11,control_w-14,r->pos,c);
        lv_obj_add_event_cb(bar,inline_action,LV_EVENT_RELEASED,(void *)(intptr_t)(row*3));
    }
    else if (feature==13) {
        feature_button(o,x,cy-21,42,row*3+1,LV_SYMBOL_MINUS);
        feature_button(o,x+control_w-42,cy-21,42,row*3+2,LV_SYMBOL_PLUS);
    }
    if (feature==14 || feature==15)
        feature_button(o,x,cy-21,control_w,-1-i,feature==14 ? TR("Select","Auswahl") : TR("Alarm modes","Alarmmodi"));
    if (feature == 2) toggle(o,x+control_w-54,cy-14,i);
    if (feature == 3) slider(o,x+7,cy-11,control_w-14,i,c);
    if (feature == 6 || feature == 10) {
        bool media = feature == 10;
        key(o,x,cy-21,42,media?LV_SYMBOL_PREV:LV_SYMBOL_UP,i,media?1:3);
        key(o,x+control_w/2-21,cy-21,42,media?(EQ(t->raw,"playing")?LV_SYMBOL_PAUSE:LV_SYMBOL_PLAY):LV_SYMBOL_STOP,i,media?6:4);
        key(o,x+control_w-42,cy-21,42,media?LV_SYMBOL_NEXT:LV_SYMBOL_DOWN,i,media?2:5);
    }
    if (feature == 9) {
        key(o,x,cy-21,42,LV_SYMBOL_MINUS,i,1);
        key(o,x+control_w-42,cy-21,42,LV_SYMBOL_PLUS,i,2);
        if (!hide && t->pos>=0) {
            char target[48];
            format_temperature(target,sizeof target,t->target);
            center(o,x+44,cy-10,control_w-88,target,WHITE,F(18));
        }
    }
}

static void render_tile(lv_obj_t *o, int i, int w, int h, bool preview, bool fixed)
{
    struct tile *t = &tiles[i];
    if (t->style & TILE_HIDDEN) {
        lv_obj_set_hidden(o, true);
        return;
    }
    if (!preview && ((page == 3 && i != room && count(page)>5) ||
        ((page == 1 || page == 2) && count(page)>4))) bind_swipe(o, SWIPE_LIST);
    if (!preview && !unavailable(t)) tile_target(o, i*2);
    int c = accent(t);
    bool picture = !preview && PICTURE(t->domain) && (t->style & TILE_PICTURE) && !unavailable(t);
    bool vertical = (t->style & TILE_VERTICAL) && h>=150;
    bool hide = t->style & TILE_HIDE_STATE;
    int feature = tile_feature(t);
    unsigned size = (t->style >> 28) & 3;
    if (!fixed && t->columns && t->columns < 12)
        w = LV_MIN(w, LV_MAX(232, 988 * (int)t->columns / 12));
    if (size && !picture) {
        int minimum = vertical ? 150 : 84;
        if (feature && (!(t->style & TILE_INLINE) || w<335)) minimum += 60;
        h = LV_MIN(h, LV_MAX(minimum, size == 1 ? 84 : 156));
    }
    if (preview && feature==12) feature=0;
    int second=row_feature(t,1);
    if (preview && second==12) second=0;
    bool both=feature && second;
    bool stack=both && h>=166;
    bool use_second=second && (!feature || (!stack && alternate[i]));
    if (use_second) feature=second;
    lv_obj_set_size(o,w,h);
    /* Keep a full-width feature row in narrow cells. A short label
     * occupies the top half and the controls keep their touch area. */
    /* Keep the row selector fixed while alternating between a switch
     * and a slider. Both rows need the same space below the title. */
    bool dense = feature && h < 144 && w < 335 && (both || feature != 2);
    if (dense) vertical = false;
    bool side = !stack && !dense && feature && (h<144 || ((t->style & TILE_INLINE) && w>=335));
    int control_w = side ? (both ? LV_CLAMP(198,w/2,212) : feature == 2 ? 68 : LV_MIN(180,w/2)) : w-40;
    int body_w = side ? w-control_w-16 : w;
    int body_h = h - (stack ? 110 : feature && !side ? (dense ? 48 : 60) : 0);
    if (!second && feature==16 && !side && t->features[0].inline_count<=-3)
        body_h=LV_MIN(body_h,h-17-LV_CLAMP(42,h/2-6,124));
    if (body_h < 130 || side) vertical = false;
    int y = body_h/2;
    lv_obj_set_style_bg_grad_dir(o, LV_GRAD_DIR_NONE, 0);
    lv_obj_set_style_bg_color(o, lv_color_hex(palette->name[0] ? palette->bar : 0x1d2025), 0);
    lv_obj_set_style_border_color(o, lv_color_hex(palette->name[0] ? palette->selected : 0x393d43), 0);
    lv_obj_set_style_border_width(o, 1, 0);
    if (picture) camera_view(o,i,w,h,false);
    lv_obj_t *face = o;
    bool only_icon = t->hide_name && hide;
    bool centered = vertical || t->hide_icon;
    if (picture) {
        int bar = t->hide_icon && (hide || t->hide_name) ? 42 : 82;
        if (only_icon && t->hide_icon) bar = 0;
        face = block(o,0,h-bar,w,bar,0x101419,0);
        lv_obj_set_style_bg_opa(face,LV_OPA_90,0);
        y=bar/2;
        vertical=false;
        centered=t->hide_icon;
    }
    bool small = dense || body_w < 190;
    lv_obj_t *icon = NULL;
    if (!t->hide_icon && small) {
        int x = only_icon ? (body_w-38)/2 : 6;
        icon = block(face,x,y-19,38,38,c,19);
        lv_obj_set_style_bg_opa(icon,50,0);
        const char *glyph=t->icon;
        if (EQ(glyph,"window") && EQ(t->raw,"on")) glyph="window_open";
        if (EQ(glyph,"lock") && (EQ(t->raw,"unlocked") || EQ(t->raw,"open"))) glyph="unlocked";
        symbol(icon,7,7,24,c,glyph);
    } else if (!t->hide_icon) {
        int offset = only_icon || !vertical ? 25 : hide || t->hide_name ? 42 : 57;
        icon = badge(face, vertical || only_icon ? (body_w-50)/2 : 16, y-offset,t);
    }
    if (icon && !preview && !unavailable(t)) tile_target(icon,i*2+1);
    int left = centered ? 12 : small ? 50 : 79, width = body_w-left-12;
    int top = vertical && icon ? y+1+(hide || t->hide_name ? 13 : 0)
                              : y-(hide || t->hide_name ? 12 : small ? 20 : 24);
    lv_obj_t *name = text(face,left,top,width,t->name,WHITE,small ? F(16) : fit(t->name,width,F(20)));
    lv_obj_set_height(name,25);
    if (t->hide_name) lv_obj_set_hidden(name, true);
    int value_top = top + (t->hide_name ? 2 : small ? 20 : 26);
    readouts[i] = text(face,left,value_top,width,unavailable(t)?t->status:t->value,
                       t->hide_name ? WHITE : MUTED,F(16));
    lv_obj_set_height(readouts[i],21);
    if (centered) {
        lv_obj_set_style_text_align(name, LV_TEXT_ALIGN_CENTER, 0);
        lv_obj_set_style_text_align(readouts[i], LV_TEXT_ALIGN_CENTER, 0);
    }
    if (hide) lv_obj_set_hidden(readouts[i], true);
    int x = side ? w-control_w-12 : 20;
    int cy = side ? h/2 : dense ? h-25 : h-38;
    if (stack) {
        draw_feature(o,i,feature,20,h-82,w-40,c,hide);
        draw_feature(o,i+COUNT,second,20,h-29,w-40,c,hide);
    } else {
        if (both) {
            lv_obj_t *more=block(o,x+control_w-40,cy-20,40,40,0x354352,20);
            center(more,0,10,40,alternate[i]?LV_SYMBOL_LEFT:LV_SYMBOL_RIGHT,WHITE,F(16));
            click(more,switch_row,i);
            control_w-=48;
        }
        draw_feature(o,i+(use_second?COUNT:0),feature,x,cy,control_w,c,hide);
    }
}

static void styled_tile(lv_obj_t *o, int i, int w, int h)
{
    render_tile(o,i,w,h,false,capacity(page)!=0);
}
