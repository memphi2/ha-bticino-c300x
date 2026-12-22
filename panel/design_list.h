/* A fixed pool follows the viewport. Keep labels around it for momentum
 * scrolling, without creating an LVGL object for every entity in HA. */
#define LIST_BLOCK 16
#define LIST_ROWS 9
#define LIST_PITCH 54
static struct {
    int total, first, requested, serial;
    lv_obj_t *view, *range;
    struct {
        int index;
        char name[49], key[49];
    } cache[3 * LIST_BLOCK];
    struct {
        lv_obj_t *button, *name, *key;
        int index;
    } rows[LIST_ROWS];
} browser;

static void list_refresh(void);

static bool list_start(const char *count)
{
    if (!digits(count, 5)) return false;
    memset(&browser, 0, sizeof browser);
    browser.total = atoi(count);
    browser.serial = design.serial;
    browser.first = browser.requested = -1;
    for (size_t j=0; j<LV_ARRAYLEN(browser.cache); j++) browser.cache[j].index = -1;
    design.list = true;
    return true;
}

static bool list_hit(char *s)
{
    char *serial = strsep(&s, " "), *index = s ? strsep(&s, "\t") : NULL;
    if (!digits(serial,9) || !index || !digits(index,5)) return false;
    if (!design.list || atoi(serial)!=design.serial || browser.serial!=design.serial) return true;
    int i = atoi(index);
    char *name = s ? strsep(&s, "\t") : NULL;
    if (i>=browser.total || !name || !s || strlen(name)>48 || strlen(s)>48) return false;
    size_t k = i % LV_ARRAYLEN(browser.cache);
    strcpy(browser.cache[k].name,name);
    strcpy(browser.cache[k].key,s);
    browser.cache[k].index=i;
    if ((i+1)%LIST_BLOCK==0 || i+1==browser.total) {
        browser.requested=-1;
        if (browser.view) {
            browser.first=-1;
            list_refresh();
        }
    }
    return true;
}

static void list_fetch(int i)
{
    if (design.pending || browser.requested>=0 || i<0 || i>=browser.total ||
        browser.cache[i%LV_ARRAYLEN(browser.cache)].index==i) return;
    browser.requested=i/LIST_BLOCK*LIST_BLOCK;
    if (printf("D %d LIST %d\n",design.serial,browser.requested)<0 || fflush(stdout)) finish(8);
}

static void list_refresh(void)
{
    int first=LV_MAX(0,lv_obj_get_scroll_y(browser.view))/LIST_PITCH;
    if (first==browser.first) return;
    browser.first=first;
    lv_label_set_text_fmt(browser.range,"%d - %d / %d",first+1,LV_MIN(first+7,browser.total),browser.total);
    for (int i=first; i<first+LIST_ROWS; i++) {
        int j=i%LIST_ROWS;
        lv_obj_t *b=browser.rows[j].button;
        if (i>=browser.total) {
            browser.rows[j].index=-1;
            lv_obj_set_hidden(b,true);
            continue;
        }
        size_t k=i%LV_ARRAYLEN(browser.cache);
        bool ready=browser.cache[k].index==i;
        if (!ready) list_fetch(i);
        if (browser.rows[j].index==i && ready) continue;
        browser.rows[j].index=ready?i:-1;
        lv_obj_set_y(b,i*LIST_PITCH);
        lv_obj_set_hidden(b,false);
        lv_label_set_text(browser.rows[j].name,ready?browser.cache[k].name:"...");
        lv_label_set_text(browser.rows[j].key,ready?browser.cache[k].key:"");
    }
    list_fetch(first+13);
    list_fetch(first-5);
}

static void list_scroll(lv_event_t *event)
{
    if (design.list && lv_event_get_current_target(event)==browser.view) list_refresh();
}

/* Keep the press on the viewport even when a row is recycled. */
static void move_list(void *obj, int32_t y)
{
    lv_obj_scroll_to_y(obj,y,LV_ANIM_OFF);
}

static void list_touch(lv_event_t *event)
{
    static struct stroke stroke;
    static lv_point_t start;
    static int origin, limit, selected;
    static bool dragged, interrupted;
    lv_obj_t *view=lv_event_get_current_target_obj(event);
    if (!lv_indev_active()) return;
    lv_point_t pt;
    lv_indev_get_point(lv_indev_active(),&pt);
    lv_event_code_t code=lv_event_get_code(event);
    if (code==LV_EVENT_PRESSED) {
        interrupted=lv_anim_delete(view,move_list);
        dragged=false;
        origin=lv_obj_get_scroll_y(view);
        limit=LV_MAX(0,origin+lv_obj_get_scroll_bottom(view));
        start=pt;
        stroke=(struct stroke){0};
        track_stroke(&stroke,pt.y);
        selected=-1;
        if (view==browser.view && design.list) {
            lv_area_t box;
            lv_obj_get_coords(view,&box);
            int y=pt.y-box.y1+origin, i=y/LIST_PITCH;
            if (pt.x-box.x1<936 && y%LIST_PITCH<50 && browser.rows[i%LIST_ROWS].index==i)
                selected=i;
        }
        return;
    }
    int dy=pt.y-start.y;
    if (abs(dy)>8 || abs(pt.x-start.x)>12) dragged=true;
    if (code==LV_EVENT_PRESSING) {
        track_stroke(&stroke,pt.y);
        if (dragged) {
            slide_rate(16);
            move_list(view,LV_CLAMP(0,origin-dy,limit));
        }
        return;
    }
    if (code==LV_EVENT_RELEASED && dragged) {
        int speed=momentum(&stroke,dy,pt.y);
        int target=coast_target(origin,-dy,speed,1,limit);
        coast(view,move_list,lv_obj_get_scroll_y(view),target,speed);
    } else {
        scroll_end(NULL);
        if (code==LV_EVENT_RELEASED && !interrupted && !dragged && selected>=0 &&
            design.list && view==browser.view && browser.rows[selected%LIST_ROWS].index==selected)
            design_send(7+selected,NULL);
    }
}

static void vertical_list(lv_obj_t *view)
{
    lv_obj_set_clickable(view,true);
    lv_obj_set_press_lock(view,true);
    lv_obj_add_event_cb(view,list_touch,LV_EVENT_PRESSED,NULL);
    lv_obj_add_event_cb(view,list_touch,LV_EVENT_PRESSING,NULL);
    lv_obj_add_event_cb(view,list_touch,LV_EVENT_RELEASED,NULL);
    lv_obj_add_event_cb(view,list_touch,LV_EVENT_PRESS_LOST,NULL);
    lv_obj_set_scrollbar_mode(view,LV_SCROLLBAR_MODE_AUTO);
    lv_obj_set_style_width(view,6,LV_PART_SCROLLBAR);
    lv_obj_set_style_bg_color(view,lv_color_hex(BLUE),LV_PART_SCROLLBAR);
    lv_obj_set_style_bg_opa(view,LV_OPA_70,LV_PART_SCROLLBAR);
    lv_obj_set_style_radius(view,3,LV_PART_SCROLLBAR);
}

static void list_draw(lv_obj_t *root)
{
    if (design.mask & (1<<6)) {
        const struct design_row *r=design.rows;
        lv_obj_t *field=block(root,44,80,936,50,0x214158,12);
        text(field,16,13,390,r->name,WHITE,F(18));
        text(field,414,15,458,r->value,BLUE,F(16));
        center(field,878,13,48,r->search?LV_SYMBOL_KEYBOARD:LV_SYMBOL_CLOSE,BLUE,F(18));
        click(field,design_press,6);
    }
    if (!browser.total) {
        center(root,44,290,936,TR("No matches","Keine Treffer"),MUTED,F(20));
        return;
    }
    browser.range=center(root,716,26,272,"",BLUE,F(18));
    lv_obj_t *view=browser.view=block(root,44,134,952,378,0x0e1219,0);
    vertical_list(view);
    block(view,0,browser.total*LIST_PITCH-1,1,1,0x0e1219,0);
    for (int j=0; j<LIST_ROWS; j++) {
        lv_obj_t *b=browser.rows[j].button=block(view,0,0,936,50,BASE,12);
        browser.rows[j].index=-1;
        browser.rows[j].name=text(b,16,13,390,"",WHITE,F(18));
        browser.rows[j].key=text(b,414,15,458,"",BLUE,F(16));
        center(b,878,13,48,LV_SYMBOL_PLUS,BLUE,F(18));
    }
    browser.first=-1;
    list_refresh();
    lv_obj_add_event_cb(view,list_scroll,LV_EVENT_SCROLL,NULL);
}
