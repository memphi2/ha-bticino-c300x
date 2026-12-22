/* A tentative gesture must never begin a stream or issue a control. */
static struct {
    lv_obj_t *body, *next;
    int origin, width, distance, direction, target;
    enum swipe_kind kind;
    bool commit;
    lv_timer_t *timeout;
} turn;

static int turn_target(enum swipe_kind kind,int dir)
{
    switch (kind) {
    case SWIPE_CONTROL:
        return controls_page+dir>=0 && controls_page+dir<control_pages ? controls_page+dir : -1;
    case SWIPE_AGENDA:
        return agenda_page+dir>=0 && agenda_page+dir<agenda_pages ? agenda_page+dir : -1;
    case SWIPE_ENERGY:
        for (int i=energy_mode+dir;i>=0 && i<4;i+=dir)
            if (energy_mask&(1<<i)) return i;
        break;
    case SWIPE_FORECAST:
        for (int i=forecast_period;i>=1 && i<=4;) {
            i=dir>0?i*2:i/2;
            if (forecast_mask&i) return i;
        }
        break;
    case SWIPE_LIST: return board_pages?board_serial:-1;
    case SWIPE_CONTENT: return picture_target(dir);
    }
    return -1;
}

static void turn_move(void *body,int32_t dx)
{
    lv_obj_set_x(body,turn.origin+dx);
    if (turn.next) lv_obj_set_x(turn.next,turn.origin+dx+turn.direction*turn.width);
}

static void detail_stop(void)
{
    if (!turn.body) return;
    if (turn.timeout) lv_timer_delete(turn.timeout);
    lv_anim_delete(turn.body,turn_move);
    lv_obj_set_x(turn.body,turn.origin);
    if (turn.next) lv_obj_delete(turn.next);
    memset(&turn,0,sizeof turn);
    slide_rate(LV_DEF_REFR_PERIOD);
}

static void turn_timeout(lv_timer_t *timer)
{
    (void)timer;
    detail_stop();
}

static void turn_done(lv_anim_t *a)
{
    (void)a;
    int target=turn.target,dir=turn.direction;
    enum swipe_kind kind=turn.kind;
    bool accepted=turn.commit && !waiting && turn_target(kind,dir)==target;
    if (!accepted) {
        detail_stop();
        return;
    }
    slide_rate(LV_DEF_REFR_PERIOD);
    turn.timeout=lv_timer_create(turn_timeout,1800,NULL);
    switch (kind) {
    case SWIPE_CONTENT: navigate_to(target); break;
    case SWIPE_CONTROL: swipe_controls(dir); break;
    case SWIPE_AGENDA: request_agenda(target); break;
    case SWIPE_FORECAST: request_forecast(target); break;
    case SWIPE_ENERGY: energy_select(target); break;
    case SWIPE_LIST:
        if (printf("TURN %d %d\n",target,dir)<0 || fflush(stdout)) finish(8);
        break;
    }
}

static void turn_preview(void)
{
    int w=turn.width,h=lv_obj_get_height(turn.body);
    lv_obj_t *box=block(lv_obj_get_parent(turn.body),0,lv_obj_get_y(turn.body),w,h,BASE,20);
    turn.next=box;
    const char *name=pages[page], *icon=symbols[page];
    char label[64];
    int i=turn.target;
    if (turn.kind==SWIPE_CONTENT) {
        if (page==VISITOR_PAGE) {
            snprintf(label,sizeof label,"%d / %d",i-VISIT_TARGET+1,visit_total);
            name=label;
            icon="person";
        } else {
            name=tiles[i-100].name;
            icon=tiles[i-100].icon;
        }
    } else if (turn.kind==SWIPE_FORECAST) {
        name=i==1?TR("Daily","Tage"):i==2?TR("Hourly","Stunden"):TR("Day/night","Tag/Nacht");
        icon="partly";
    } else if (turn.kind==SWIPE_ENERGY) {
        const char *names[]={TR("Overview","Übersicht"),TR("Profile","Profil"),
                             TR("Power flow","Leistungsfluss"),TR("Balance","Bilanz")};
        name=names[i];
        icon="bolt";
    } else if (turn.kind==SWIPE_CONTROL || turn.kind==SWIPE_AGENDA) {
        snprintf(label,sizeof label,"%d / %d",i+1,turn.kind==SWIPE_CONTROL?control_pages:agenda_pages);
        name=label;
        icon=tiles[detail].icon;
    }
    symbol(box,w/2-32,h/2-66,64,BLUE,icon);
    center(box,0,h/2+20,w,name,WHITE,fit(name,w-48,F(24)));
}

static void detail_drag(enum swipe_kind kind,int dx)
{
    lv_obj_t *body=kind==SWIPE_ENERGY?power_box:kind==SWIPE_LIST?page_body:detail_panel;
    if (!body) return;
    if (!turn.body) {
        turn.body=body;
        turn.origin=lv_obj_get_x(body);
        turn.width=lv_obj_get_width(body);
        turn.kind=kind;
        slide_rate(16);
    }
    int dir=dx<0?1:-1;
    if (dir!=turn.direction) {
        if (turn.next) lv_obj_delete(turn.next);
        turn.next=NULL;
        turn.direction=dir;
        turn.target=turn_target(kind,dir);
        if (turn.target>=0) turn_preview();
    }
    turn.distance=LV_CLAMP(-turn.width,turn.next?dx:dx/6,turn.width);
    turn_move(body,turn.distance);
}

static void detail_settle(bool release)
{
    if (!turn.body) return;
    turn.commit=turn.next && release && abs(turn.distance)>=turn.width/4;
    int end=turn.commit?-turn.direction*turn.width:0;
    lv_anim_t a;
    lv_anim_init(&a);
    lv_anim_set_var(&a,turn.body);
    lv_anim_set_exec_cb(&a,turn_move);
    lv_anim_set_values(&a,turn.distance,end);
    glide(&a,abs(end-turn.distance));
    lv_anim_set_completed_cb(&a,turn_done);
    lv_anim_start(&a);
}
