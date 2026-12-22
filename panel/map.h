/* A map frame from HA: drag to move it, zoom with its own buttons.
 * The station's touch input reports one contact, so there is no pinch.
 * Taps and drags stay mutually exclusive. */
static struct {
    lv_point_t start, last;
    int serial, steps, scale, carry_x, carry_y;
    uint32_t sent_at;
    bool dragged;
} map_drag;

/* Reuse the current pixels until HA replaces the frame. Clip out the
 * control strip and credit so they stay fixed and readable. */
static struct {
    lv_obj_t *clip, *image;
    lv_image_dsc_t crop;
    int scale, target, dx, dy;
    uint32_t released;
    bool settling;
} map_view;

/* At most one translation in flight. Keep newer finger motion relative
 * to the last accepted image, even across consecutive drags. */
static struct {
    int serial, x, y;
    bool held;
} map_pan;

static void map_deleted(lv_event_t *e)
{
    (void)e;
    lv_image_cache_drop(&map_view.crop);
    map_view.clip=map_view.image=NULL;
}

static void map_clear(void)
{
    if (map_view.clip) lv_obj_delete(map_view.clip);
}

static void map_reset(void)
{
    map_clear();
    memset(&map_pan,0,sizeof map_pan);
}

static void map_tick(void)
{
    if (map_view.clip && !map_pan.held && map_view.settling &&
        lv_tick_elaps(map_view.released)>(map_pan.serial ? 7500u : 1800u))
        map_reset();
}

static void map_transform(void *image, int32_t progress)
{
    int scale=map_view.scale+(map_view.target-map_view.scale)*progress/256;
    lv_image_set_scale(image,scale);
    lv_obj_set_pos(image,map_view.dx,map_view.dy);
}

static void map_preview(struct picture *p, int dx, int dy, bool release)
{
    if (!p->widget || !p->image.data) return;
    if (map_view.clip && !release && !map_view.settling &&
        map_view.dx==dx && map_view.dy==dy) return;
    if (!map_view.clip) {
        map_view.clip=block(lv_obj_get_parent(p->widget),0,0,920,383,0x192c3b,0);
        lv_obj_add_event_cb(map_view.clip,map_deleted,LV_EVENT_DELETE,NULL);
        map_view.image=lv_image_create(map_view.clip);
        lv_obj_set_clickable(map_view.image,false);
        map_view.crop=p->image;
        map_view.crop.header.w=920;
        map_view.crop.header.h=383;
        lv_image_set_src(map_view.image,&map_view.crop);
        lv_image_set_antialias(map_view.image,false);
    }
    lv_image_set_pivot(map_view.image,map_drag.start.x-18,map_drag.start.y-78);
    map_view.dx=dx;
    map_view.dy=dy;
    map_view.scale=map_drag.scale;
    map_view.target=map_drag.steps<0 ? 256>>(-map_drag.steps) : 256<<map_drag.steps;
    map_view.settling=release;
    map_transform(map_view.image,0);
    if (!release) return;
    map_view.released=lv_tick_get();
    if (map_view.scale==map_view.target) return;
    lv_anim_t a;
    lv_anim_init(&a);
    lv_anim_set_var(&a,map_view.image);
    lv_anim_set_exec_cb(&a,map_transform);
    lv_anim_set_values(&a,0,256);
    lv_anim_set_duration(&a,140);
    lv_anim_set_path_cb(&a,lv_anim_path_ease_out);
    lv_anim_start(&a);
}

static void map_send_pan(int dx, int dy)
{
    if (map_pan.serial || (!dx && !dy)) return;
    map_pan.serial=board_serial;
    map_pan.x=LV_CLAMP(-1024,dx,1024);
    map_pan.y=LV_CLAMP(-600,dy,600);
    map_drag.sent_at=lv_tick_get();
    if (printf("M %d 0 460 212 %d %d\n",board_serial,map_pan.x,map_pan.y)<0 ||
        fflush(stdout)) finish(8);
}

/* A new serial is HA's answer to the last move; the same serial only adds
 * tiles to the frame the preview already shows. */
static void map_frame(int serial, unsigned char *pixels)
{
    struct picture *p=&pictures[first_slot(page)%16];
    bool moving=map_view.clip && !map_drag.steps;
    if (map_view.clip && !moving && serial==board_serial) {
        free(pixels);
        return;
    }
    int x=map_view.dx, y=map_view.dy;
    if (moving && map_pan.serial && serial!=map_pan.serial) {
        x-=map_pan.x;
        y-=map_pan.y;
        map_drag.carry_x-=map_pan.x;
        map_drag.carry_y-=map_pan.y;
        map_pan.serial=0;
    }
    map_clear();
    board_serial=serial;
    show_picture(first_slot(page),988,424,pixels);
    if (!moving) {
        map_pan.serial=0;
        return;
    }
    map_drag.serial=serial;
    if (x || y || map_pan.held) {
        map_preview(p,x,y,!map_pan.held);
        if (!map_pan.held) map_send_pan(x,y);
    }
}

/* The + and − buttons zoom the current pixels until HA's frame arrives. */
static void map_button_preview(int x, int y)
{
    if (x<922 || x>981 || y<6 || y>116 || (y>58 && y<64)) return;
    map_drag.start=(lv_point_t){478,290};
    map_drag.scale=256;
    map_drag.steps=y<=58 ? 1 : -1;
    map_preview(&pictures[first_slot(page)%16],0,0,true);
}

static void map_touch(lv_event_t *e)
{
    if (waiting || board!=page || !map_active || !lv_indev_active()) return;
    lv_point_t pt;
    lv_indev_get_point(lv_indev_active(),&pt);
    lv_event_code_t code=lv_event_get_code(e);
    if (code==LV_EVENT_PRESSED) {
        bool resume=map_view.clip && map_pan.serial && pt.x<938;
        if (!resume) map_reset();
        map_drag.carry_x=resume ? map_view.dx : 0;
        map_drag.carry_y=resume ? map_view.dy : 0;
        map_pan.held=true;
        map_drag.sent_at=lv_tick_get();
        map_drag.scale=256;
        map_drag.start=map_drag.last=pt;
        map_drag.serial=board_serial;
        map_drag.dragged=false;
        map_drag.steps=0;
    }
    if (code==LV_EVENT_CLICKED) {
        if (map_drag.dragged || map_drag.serial!=board_serial)
            lv_event_stop_processing(e);
        return;
    }
    if (code==LV_EVENT_RELEASED) map_pan.held=false;
    if (map_drag.serial!=board_serial || !board_serial || map_drag.start.x>=938) return;
    map_drag.last=pt;
    int dx=map_drag.last.x-map_drag.start.x, dy=map_drag.last.y-map_drag.start.y;
    if (abs(dx)>10 || abs(dy)>10) map_drag.dragged=true;
    dx+=map_drag.carry_x;
    dy+=map_drag.carry_y;
    struct picture *p=&pictures[first_slot(page)%16];
    if (code!=LV_EVENT_RELEASED) {
        if (map_drag.dragged) map_preview(p,dx,dy,false);
        if (map_drag.dragged && lv_tick_elaps(map_drag.sent_at)>=180 &&
            (abs(dx)>=48 || abs(dy)>=48)) map_send_pan(dx,dy);
        return;
    }
    if (!map_drag.dragged) {
        if (map_pan.serial || map_drag.carry_x || map_drag.carry_y) {
            map_drag.dragged=true;
            map_preview(p,map_drag.carry_x,map_drag.carry_y,true);
            map_send_pan(map_drag.carry_x,map_drag.carry_y);
            return;
        }
        map_clear();
        return;
    }
    map_preview(p,dx,dy,true);
    map_send_pan(dx,dy);
    if (!map_pan.serial) map_clear();
}

static void bind_map(lv_obj_t *obj)
{
    lv_obj_set_press_lock(obj,true);
    lv_obj_add_event_cb(obj,map_touch,LV_EVENT_PRESSED,NULL);
    lv_obj_add_event_cb(obj,map_touch,LV_EVENT_PRESSING,NULL);
    lv_obj_add_event_cb(obj,map_touch,LV_EVENT_RELEASED,NULL);
    lv_obj_add_event_cb(obj,map_touch,LV_EVENT_CLICKED,NULL);
}
