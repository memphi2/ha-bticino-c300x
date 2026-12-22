/* A modal surface keeps design touches separate from station controls. */
static struct {
    bool list, tile_menu;
    int search, sequence;
    lv_obj_t *hints;
    int tops[16];
    bool enabled, pending, redraw, dragged, fixed;
    int pinned, count, active, first, bar, x, y;
    lv_point_t anchor;
    char tabs[PAGE_COUNT][49];
    int serial, mask, bank, banks, keyboard, received, cols, rows_count;
    char title[49], hint[49], caption[49], status[49];
    struct tile samples[16];
    struct design_row {
        int color;
        char icon[49], name[49], value[49], seed[193];
        bool keyboard, search;
    } rows[16], sides[2][8];
    lv_obj_t *sheet, *adjacent;
    int gap, axis, destination;
    lv_obj_t *layer, *dialog;
} design;

static int design_pitch(void)
{
    return design.count==7 || design.count==8 ? 832/design.count : 130;
}

static void design_text_layer(void) { design.redraw=true; }

static void design_send(int index, const char *value)
{
    if (design.pending) return;
    if (printf("D %d %d%s%s\n",design.serial,index,value?":":"",value?value:"")<0 ||
        fflush(stdout)) finish(8);
    design.pending=true;
}

static void design_text(const char *value)
{
    if (value) design_send(design.keyboard,value);
    design.keyboard=0;
    design.redraw=true;
}

static void design_find(void)
{
    if (!design.keyboard || design.search!=design.keyboard || design.pending) return;
    if (design.hints) lv_obj_clean(design.hints);
    design.sequence=design.sequence%999999999+1;
    if (printf("D %d %d ?%d:%s\n",design.serial,design.keyboard,design.sequence,edit_value)<0 ||
        fflush(stdout)) finish(8);
}

static void design_pick(lv_event_t *e)
{
    if (!design.keyboard || design.pending) return;
    if (printf("D %d %d !%d.%d\n",design.serial,design.keyboard,design.sequence,arg(e))<0 ||
        fflush(stdout)) finish(8);
    design.pending=true;
    edit_key[0]=0;
    memset(edit_value,0,sizeof edit_value);
    memset(&editor,0,sizeof editor);
    design_text(NULL);
}

static bool design_hints(char *s)
{
    char *seq=strsep(&s,"\t");
    if (!digits(seq,9)) return false;
    if (!design.keyboard || !design.hints || atoi(seq)!=design.sequence) return true;
    lv_obj_clean(design.hints);
    if (!s) center(design.hints,0,20,964,TR("No matches","Keine Treffer"),MUTED,F(18));
    for (int j=0;s;j++) {
        char *name=strsep(&s,"\t"), *key=s?strsep(&s,"\t"):NULL;
        if (j>=3 || !key || strlen(key)>48 || strlen(name)>48) return false;
        lv_obj_t *b=block(design.hints,j*324,0,316,62,0x243144,15);
        text(b,12,6,292,name,WHITE,fit(name,292,F(18)));
        text(b,12,33,292,key,BLUE,F(14));
        click(b,design_pick,j);
    }
    return true;
}

static void design_press(lv_event_t *e)
{
    if (design.pending) return;
    int index=arg(e);
    if (index<0) {
        if (printf("D %s\n",index==-2?"ADD":"OPEN")<0 || fflush(stdout)) finish(8);
        design.pending=true;
        return;
    }
    if (index==27+PAGE_COUNT) {
        design.first=design.first+6>=design.count?0:LV_MIN(design.first+5,design.count-6);
        design.redraw=true;
        return;
    }
    if (design.dragged && ((index>=6 && index<22) || (index>=27 && index<27+PAGE_COUNT))) return;
    if (index>=6 && index<22 && design.rows[index-6].keyboard) {
        const struct design_row *r=design.rows+index-6;
        struct editor_spec spec={.kind="text",.high=96};
        strcpy(spec.initial,r->seed);
        design.search=r->search?index:0;
        design.keyboard=index;
        begin_edit("design",r->name,&spec);
        design.redraw=true;
    } else design_send(index,NULL);
}

#include "design_list.h"

static bool design_line(char *s)
{
    if (EQ(s,"ON")) {
        design.enabled=true;
        return true;
    }
    if (!strncmp(s,"HIT ",4)) return list_hit(s+4);
    if (!design.enabled) return false;
    if (!strncmp(s,"HINT ",5)) return design_hints(s+5);
    if (!strncmp(s,"CARD ",5)) {
        char *label=strsep(&s,"\t")+5;
        if (!s || !*label || strlen(label+1)>48 || strlen(s)>48) return false;
        if (*label!='0' && *label!='1') return false;
        design.tile_menu=*label=='1';
        strcpy(design.caption,label+1);
        strcpy(design.status,s);
        return true;
    }
    if (!strncmp(s,"LIST ",5)) return list_start(s+5);
    if (!strncmp(s,"SEARCH ",7)) {
        if (!digits(s+7,2) || atoi(s+7)<6 || atoi(s+7)>21) return false;
        design.rows[atoi(s+7)-6].search=true;
        return true;
    }
    if (EQ(s,"END")) {
        browser.view=NULL;
        if (design.sheet) slide_rate(LV_DEF_REFR_PERIOD);
        if (design.layer) lv_obj_delete(design.layer);
        memset(&design,0,sizeof design);
        design.enabled=true;
        return true;
    }
    if (EQ(s,"SHOW")) {
        if (!design.serial || design.received!=(design.mask&~63)) return false;
        design.redraw=true;
        if (design.bar && design.active>=design.count) return false;
        design.first=design.count<=8?0:LV_MAX(0,LV_MIN(design.active-2,design.count-6));
        design.dragged=false;
        design.pending=false;
        return true;
    }
    if (!strncmp(s,"BAR ",4)) {
        int active,bar;
        if (sscanf(s+4,"%2d %2d",&active,&bar)!=2 || active<0 || active>=PAGE_COUNT || bar<1 || bar>31) return false;
        design.active=active;
        design.bar=bar;
        return true;
    }
    if (!strncmp(s,"TAB ",4)) {
        char *key=strsep(&s,"\t");
        if (!s || !digits(key+4,2) || atoi(key+4)!=design.count || design.count>=PAGE_COUNT || strlen(s)>48) return false;
        strcpy(design.tabs[design.count++],s);
        return true;
    }
    if (!strncmp(s,"GRID ",5)) {
        int c,r;
        if (sscanf(s+5,"%1d %1d",&c,&r)!=2 || c<1 || c>4 || r<1 || r>(c==1?6:4)) return false;
        design.cols=c;
        design.rows_count=r;
        return true;
    }
    if (!strncmp(s,"PINNED ",7)) {
        if (!digits(s+7,2) || atoi(s+7)>design.cols*design.rows_count) return false;
        design.pinned=atoi(s+7);
        return true;
    }
    if (EQ(s,"FIXED")) {
        design.fixed=true;
        return true;
    }
    if (!strncmp(s,"SAMPLE ",7)) {
        s+=7;
        char *fields[15];
        for (int j=0;j<15;j++) {
            fields[j]=strsep(&s,"\t");
            if (!fields[j] || !*fields[j] || strlen(fields[j])>48) return false;
        }
        if (!digits(fields[0],2)) return false;
        int j=atoi(fields[0]);
        if (j>=16 || !(design.received&(1<<(j+6)))) return false;
        char *style=strsep(&s,"\t");
        struct tile sample;
        if (style && parse_tile(fields,style,s,16,&sample)) design.samples[j]=sample;
        return true;
    }
    if (!strncmp(s,"SIDE ",5)) {
        int side,j,keyboard;
        unsigned color;
        char icon[49], *header=strsep(&s,"\t"), *name=s?strsep(&s,"\t"):NULL;
        if (!name || !s || strlen(name)>48 || strlen(s)>48 ||
            sscanf(header+5,"%1d %1d %6x %48s %1d",&side,&j,&color,icon,&keyboard)!=5 ||
            side<0 || side>1 || j<0 || j>=8) return false;
        struct design_row *r=&design.sides[side][j];
        strcpy(r->name,name);
        strcpy(r->value,s);
        if (!EQ(icon,"-")) strcpy(r->icon,icon);
        r->keyboard=keyboard;
        r->color=color;
        return true;
    }
    if (!strncmp(s,"ICON ",5)) {
        int index;
        unsigned color;
        char icon[49];
        if (sscanf(s+5,"%2d %6x %48s",&index,&color,icon)!=3 || index<0 || index>=16) return false;
        design.rows[index].color=color;
        strcpy(design.rows[index].icon,icon);
        return true;
    }
    char *head=strsep(&s,"\t"), *label=s?strsep(&s,"\t"):NULL, *value=s?strsep(&s,"\t"):NULL;
    if (!label || !value || strlen(label)>48 || strlen(value)>48) return false;
    if (!s) {
        int serial, mask, bank, banks;
        if (sscanf(head,"%9d %7d %7d %7d",&serial,&mask,&bank,&banks)!=4 ||
            serial<1 || mask<1 || mask>=(1<<22) || bank<1 || bank>banks) return false;
        design.serial=serial;
        design.mask=mask;
        design.bank=bank;
        design.banks=banks;
        design.caption[0]=0;
        design.fixed=design.list=false;
        design.pinned=design.count=design.bar=design.received=design.cols=design.rows_count=0;
        memset(design.rows,0,sizeof design.rows);
        memset(design.samples,0,sizeof design.samples);
        memset(design.sides,0,sizeof design.sides);
        strcpy(design.title,label);
        strcpy(design.hint,value);
        return true;
    }
    if (!digits(head,2)) return false;
    int i=atoi(head);
    if (i<6 || i>21 || !(design.mask&(1<<i))) return false;
    struct design_row *r=design.rows+i-6;
    char *seed=strsep(&s,"\t");
    if (!s || (!EQ(s,"1") && !EQ(s,"0")) || !entry_hex(seed,r->seed,sizeof r->seed)) return false;
    strcpy(r->name,label);
    strcpy(r->value,value);
    r->keyboard=EQ(s,"1");
    design.received|=1<<i;
    return true;
}

static void design_drag(lv_event_t *e)
{
    if (design.pending || !lv_indev_active()) return;
    lv_point_t pt;
    lv_indev_get_point(lv_indev_active(), &pt);
    lv_obj_t *obj=lv_event_get_current_target(e);
    if (lv_event_get_code(e)==LV_EVENT_PRESSED) {
        design.anchor=pt;
        design.x=lv_obj_get_x(obj);
        design.y=lv_obj_get_y(obj);
        design.dragged=false;
        return;
    }
    int dx=pt.x-design.anchor.x, dy=pt.y-design.anchor.y;
    if (abs(dx)+abs(dy)>12) design.dragged=true;
    if (!design.dragged) return;
    if (lv_event_get_code(e)==LV_EVENT_PRESSING) {
        lv_obj_move_foreground(obj);
        lv_obj_set_pos(obj,design.x+dx,design.y+dy);
        return;
    }
    lv_obj_set_pos(obj,design.x,design.y);
    int target;
    if (arg(e)>=27) {
        if (pt.y<515 || pt.x<20) return;
        if (pt.x>=798 && pt.x<852 && design.count>8) target=27+PAGE_COUNT;
        else {
            if (pt.x>=(design.count>8?798:852)) return;
            target=27+design.first+(pt.x-20)/design_pitch();
            if (target>=27+design.count) return;
        }
    } else {
        if (pt.y<78 && pt.x>=740 && pt.x<798 && (design.mask&16)) target=4;
        else if (pt.y<78 && pt.x>=932 && (design.mask&32)) target=5;
        else if (pt.y>=519 && pt.x>=20 && pt.x<(design.count>8?798:852)) {
            target=27+design.first+(pt.x-20)/design_pitch();
            if (target>=27+design.count || target==27+design.active) return;
        } else {
            if (pt.x<20 || pt.x>=1016 || pt.y<83 || pt.y>=519) return;
            int x=LV_MIN(design.cols-1,(pt.x-20)/(996/design.cols));
            target=6+x;
            while (target+design.cols<6+design.rows_count*design.cols &&
                   pt.y>=design.tops[target-6+design.cols]) target+=design.cols;
            while (target>6 && !(design.mask&(1<<target))) target--;
        }
    }
    if (target==arg(e)) return;
    if (printf("D %d %d %d\n",design.serial,arg(e),target)<0 || fflush(stdout)) finish(8);
    design.pending=true;
}

static void design_movable(lv_obj_t *b,int code)
{
    lv_obj_set_press_lock(b,true);
    lv_obj_add_event_cb(b,design_drag,LV_EVENT_PRESSED,(void *)(intptr_t)code);
    lv_obj_add_event_cb(b,design_drag,LV_EVENT_PRESSING,(void *)(intptr_t)code);
    lv_obj_add_event_cb(b,design_drag,LV_EVENT_RELEASED,(void *)(intptr_t)code);
    click(b,design_press,code);
}

static void design_button(lv_obj_t *root,int x,int y,int w,int code,const char *label)
{
    lv_obj_t *b=block(root,x,y,w,56,code==3?BLUE:0x243144,16);
    center(b,0,15,w,label,code==3?BASE:code==23?PEACH:BLUE,F(20));
    click(b,design_press,code);
}

static void design_bar(lv_obj_t *root)
{
    int pitch=design_pitch();
    for (int j=0;j<(design.count>8?6:8) && design.first+j<design.count;j++) {
        int i=design.first+j;
        bool active=i==design.active;
        lv_obj_t *b=block(root,20+j*pitch,525,pitch-6,58,active?BLUE:0x243144,18);
        center(b,4,17,pitch-14,design.tabs[i],active?BASE:WHITE,fit(design.tabs[i],pitch-14,F(18)));
        design_movable(b,27+i);
    }
    if (design.count>8) design_button(root,798,525,54,27+PAGE_COUNT,design.first+6>=design.count?LV_SYMBOL_LEFT:LV_SYMBOL_RIGHT);
    if (design.bar&1) design_button(root,858,525,68,22,LV_SYMBOL_PLUS);
    if (design.bar&2) design_button(root,938,525,68,23,LV_SYMBOL_TRASH);
    if (design.bar&4) design_button(root,317,12,56,24,LV_SYMBOL_EDIT);
    if (design.bar&8) design_button(root,379,12,56,25,LV_SYMBOL_PLUS);
    if (design.bar&16) design_button(root,441,12,56,26,LV_SYMBOL_SETTINGS);
    if (design.mask&4) design_button(root,505,12,86,2,LV_SYMBOL_REFRESH);
    if (design.mask&8) design_button(root,598,12,132,3,TR("Save","Speichern"));
}
static void design_inert(lv_obj_t *o)
{
    lv_obj_set_clickable(o,false);
    lv_obj_set_scrollable(o,false);
    for (unsigned i=0;i<lv_obj_get_child_count(o);i++)
        design_inert(lv_obj_get_child(o,i));
}

static void design_sample(lv_obj_t *box,int w,int h,const struct tile *sample)
{
    struct tile saved=tiles[0];
    lv_obj_t *readout=readouts[0];
    bool alt=alternate[0];
    alternate[0]=false;
    tiles[0]=*sample;
    lv_obj_t *face=block(box,0,0,w,h,BASE,20);
    render_tile(face,0,w,h,true,design.fixed);
    lv_obj_set_size(box,lv_obj_get_style_width(face,0),lv_obj_get_style_height(face,0));
    design_inert(face);
    tiles[0]=saved;
    alternate[0]=alt;
    readouts[0]=readout;
}

static void design_tile_controls(lv_obj_t *b, int j)
{
    design_movable(b,j+6);
    if (j>=design.pinned) return;
    lv_obj_t *trash=block(b,0,0,44,44,0x432832,16);
    lv_obj_align(trash,LV_ALIGN_TOP_RIGHT,-5,5);
    center(trash,0,11,44,LV_SYMBOL_TRASH,PEACH,F(18));
    click(trash,design_press,42+j);
}

static void design_grid(lv_obj_t *root)
{
    int w=996/design.cols, h=436/design.rows_count;
    int next[4]={83,83,83,83};
    for (int j=0;j<design.cols*design.rows_count;j++) {
        int col=j%design.cols;
        design.tops[j]=next[col];
        next[col]+=h;
        if (!(design.mask&(1<<(j+6)))) {
            if ((design.bar&8) && (!j || (design.mask&(1<<(j+5))))) {
                lv_obj_t *add=block(root,20+(j%design.cols)*w,design.tops[j],w-10,h-10,0x162638,20);
                center(add,0,h/2-36,w-10,LV_SYMBOL_PLUS,BLUE,F(24));
                center(add,0,h/2,w-10,TR("Add card","Karte oder Entität"),BLUE,F(18));
                click(add,design_press,25);
            }
            continue;
        }
        const struct design_row *r=design.rows+j;
        lv_obj_t *b=block(root,20+(j%design.cols)*w,design.tops[j],w-10,h-10,BASE,20);
        if (*design.samples[j].domain && !(design.samples[j].style&TILE_HIDDEN)) {
            lv_obj_set_style_bg_opa(b,LV_OPA_TRANSP,0);
            design_sample(b,w-10,h-10,&design.samples[j]);
            next[col]=design.tops[j]+lv_obj_get_style_height(b,0)+10;
            design_tile_controls(b,j);
            continue;
        }
        lv_obj_set_style_border_width(b,1,0);
        lv_obj_set_style_border_color(b,lv_color_hex(r->color),0);
        symbol(b,16,h/2-22,32,r->color,r->icon);
        text(b,60,h/2-32,w-83,r->name,WHITE,fit(r->name,w-83,F(20)));
        text(b,60,h/2,w-83,r->value,BLUE,fit(r->value,w-83,F(18)));
        design_tile_controls(b,j);
    }
}

static void menu_rows(lv_obj_t *root,const struct design_row *items,bool active);

static void menu_move(void *sheet,int32_t x)
{
    lv_obj_set_pos(sheet,design.axis?0:x,design.axis?x-76:-76);
    if (design.adjacent) {
        int next=x+design.gap;
        lv_obj_set_pos(design.adjacent,design.axis?0:next,design.axis?next-76:-76);
    }
}

static void menu_end(lv_anim_t *a)
{
    (void)a;
    slide_rate(LV_DEF_REFR_PERIOD);
    if (design.destination) design_send(design.destination,NULL);
    else if (design.adjacent) {
        lv_obj_delete(design.adjacent);
        design.adjacent=NULL;
        design.gap=0;
    }
}

static void menu_swipe(lv_event_t *event)
{
    static lv_point_t start;
    static bool moved,blocked;
    lv_event_code_t code=lv_event_get_code(event);
    if (code==LV_EVENT_CLICKED) {
        if (moved || blocked) lv_event_stop_processing(event);
        return;
    }
    if (!lv_indev_active() || design.pending || !design.sheet) return;
    lv_point_t pt;
    lv_indev_get_point(lv_indev_active(),&pt);
    if (code==LV_EVENT_PRESSED) {
        start=pt;
        moved=false;
        blocked=lv_anim_get(design.sheet,menu_move)!=NULL;
        return;
    }
    if (blocked) return;
    int dx=pt.x-start.x,dy=pt.y-start.y;
    if (!moved) {
        if (abs(dx)<=12 && abs(dy)<=12) return;
        design.axis=abs(dy)>abs(dx);
        moved=true;
        slide_rate(16);
    }
    int span=design.axis?440:lv_obj_get_width(design.sheet);
    int delta=LV_CLAMP(-span,design.axis?dy:dx,span);
    int key=delta<0?5:4;
    int gap=(design.mask&(1<<key))?(delta<0?span:-span):0;
    if (design.gap!=gap) {
        if (design.adjacent) lv_obj_delete(design.adjacent);
        design.adjacent=NULL;
        design.gap=gap;
        if (gap) {
            design.adjacent=block(lv_obj_get_parent(design.sheet),0,-76,
                                  lv_obj_get_width(design.sheet),516,0,0);
            lv_obj_set_style_bg_opa(design.adjacent,LV_OPA_TRANSP,0);
            menu_rows(design.adjacent,design.sides[key-4],false);
        }
    }
    if (!gap) delta/=6;
    menu_move(design.sheet,delta);
    if (code==LV_EVENT_PRESSING) return;
    design.destination=code==LV_EVENT_RELEASED && gap && abs(delta)>=span/4?key:0;
    lv_anim_t a;
    lv_anim_init(&a);
    lv_anim_set_var(&a,design.sheet);
    lv_anim_set_exec_cb(&a,menu_move);
    int end=design.destination?-gap:0;
    lv_anim_set_values(&a,delta,end);
    glide(&a,abs(end-delta));
    lv_anim_set_completed_cb(&a,menu_end);
    lv_anim_start(&a);
}

static void menu_target(lv_obj_t *obj)
{
    if (design.banks<2) return;
    lv_obj_set_clickable(obj,true);
    lv_obj_set_press_lock(obj,true);
    lv_obj_add_event_cb(obj,menu_swipe,LV_EVENT_PRESSED,NULL);
    lv_obj_add_event_cb(obj,menu_swipe,LV_EVENT_PRESSING,NULL);
    lv_obj_add_event_cb(obj,menu_swipe,LV_EVENT_RELEASED,NULL);
    lv_obj_add_event_cb(obj,menu_swipe,LV_EVENT_PRESS_LOST,NULL);
    lv_obj_add_event_cb(obj,menu_swipe,LV_EVENT_CLICKED,NULL);
}

static void menu_rows(lv_obj_t *root,const struct design_row *items,bool active)
{
    for (int j=0;j<8;j++) {
        if (active ? !(design.mask&(1<<(j+6))) : !*items[j].name) continue;
        const struct design_row *r=items+j;
        if (*design.caption) {
            lv_obj_t *b=block(root,20,80+j*54,526,50,BASE,12);
            bool remove=design.tile_menu && j==5;
            static const char *icons[]={LV_SYMBOL_LIST,LV_SYMBOL_SHUFFLE,LV_SYMBOL_SETTINGS,
                LV_SYMBOL_EYE_OPEN,LV_SYMBOL_IMAGE,LV_SYMBOL_TRASH,LV_SYMBOL_RIGHT,LV_SYMBOL_COPY};
            int left=design.tile_menu?55:16;
            if (design.tile_menu) center(b,10,14,36,icons[j],remove?PEACH:BLUE,F(18));
            int width=(*r->value?264:476)-left;
            text(b,left,13,width,r->name,remove?PEACH:WHITE,fit(r->name,width,F(18)));
            if (*r->value) text(b,270,14,207,r->value,BLUE,fit(r->value,207,F(18)));
            center(b,480,14,36,r->keyboard?LV_SYMBOL_EDIT:LV_SYMBOL_RIGHT,MUTED,F(18));
            if (active) { menu_target(b); click(b,design_press,j+6); }
            continue;
        }
        lv_obj_t *b=block(root,20+(j%2)*498,83+(j/2)*109,486,97,BASE,20);
        bool selected=EQ(r->value,"+");
        bool toggle=EQ(r->value,TR("On","An")) || EQ(r->value,TR("Off","Aus"));
        bool on=toggle && EQ(r->value,TR("On","An"));
        bool subtitle=*r->value && !selected && !toggle;
        int left=*r->icon?88:22;
        int accent=selected?GREEN:*r->icon?r->color:BLUE;
        lv_obj_set_style_bg_color(b,lv_color_hex(selected?0x173b38:0x1b2736),0);
        lv_obj_set_style_border_width(b,1,0);
        lv_obj_set_style_border_color(b,lv_color_hex(selected?GREEN:0x2a394b),0);
        lv_obj_set_style_bg_color(b,lv_color_hex(0x2e4660),LV_STATE_PRESSED);
        if (*r->icon) {
            lv_obj_t *disc=block(b,16,20,56,56,accent,28);
            if (!EQ(r->icon,"swatch")) {
                lv_obj_set_style_bg_opa(disc,36,0);
                symbol(disc,12,12,32,accent,r->icon);
            }
        }
        int width=(toggle?387:426)-left;
        text(b,left,subtitle?18:35,width,r->name,WHITE,fit(r->name,width,F(20)));
        if (subtitle) text(b,left,54,width,r->value,MUTED,fit(r->value,width,F(18)));
        if (toggle) {
            lv_obj_t *track=block(b,399,30,66,36,on?BLUE:0x45596b,18);
            block(track,on?34:4,4,28,28,on?BASE:WHITE,14);
        } else center(b,432,36,42,selected?LV_SYMBOL_OK:r->keyboard?LV_SYMBOL_EDIT:LV_SYMBOL_RIGHT,accent,F(18));
        if (active) { menu_target(b); click(b,design_press,j+6); }
    }
}

static void design_draw(void)
{
    design.redraw=false;
    if (design.sheet) {
        lv_obj_delete(lv_obj_get_parent(design.sheet));
        slide_rate(LV_DEF_REFR_PERIOD);
    }
    design.sheet=design.adjacent=NULL;
    design.gap=design.destination=0;
    if (!design.layer) {
        design.layer=block(lv_layer_top(),0,0,1024,600,0x0e1219,0);
        lv_obj_set_clickable(design.layer,true);
    }
    lv_obj_t *root=design.layer;
    browser.view=NULL;
    design.hints=NULL;
    if (design.dialog) {
        lv_obj_delete(design.dialog);
        design.dialog=NULL;
    }
    if (*design.caption && !design.keyboard) {
        design.dialog=block(root,0,0,1024,600,0x020712,0);
        lv_obj_set_style_bg_opa(design.dialog,LV_OPA_80,0);
        lv_obj_set_clickable(design.dialog,true);
        root=design.dialog;
        block(root,8,6,1008,582,0x141d2a,26);
    } else lv_obj_clean(root);
    if (design.keyboard) {
        edit_view(root);
        if (design.search) {
            design.hints=block(root,30,8,964,62,0x0e1219,0);
            design_find();
        }
        return;
    }
    if (design.bar) {
        design_bar(root);
        heading(root,84,25,228,design.title,fit(design.title,228,F(24)));
    } else heading(root,90,25,605,design.title,F(24));
    char bank[32];
    snprintf(bank,sizeof bank,"%d / %d",design.bank,design.banks);
    if (design.banks>1) center(root,802,26,125,bank,BLUE,F(20));
    const char *titles[]={LV_SYMBOL_LEFT,TR("Done","Fertig"),TR("Undo","Schritt zurück"),
                          TR("Save","Speichern"),LV_SYMBOL_LEFT,LV_SYMBOL_RIGHT};
    const int xs[]={20,20,190,797,740,932}, widths[]={54,160,197,207,58,58};
    for (int i=0;i<6;i++) {
        if (!(design.mask&(1<<i))) continue;
        if (design.bar && i>=1 && i<=3) continue;
        lv_obj_t *b=block(root,xs[i],i>=1 && i<=3?523:12,widths[i],56,i==3?BLUE:0x243144,18);
        center(b,0,15,widths[i],titles[i],i==3?BASE:WHITE,i==2?F(24):F(20));
        click(b,design_press,i);
    }
    if (!design.bar) text(root,402,541,386,design.hint,PEACH,fit(design.hint,385,F(18)));
    else if (!design.cols && *design.hint) center(root,22,452,980,design.hint,PEACH,F(18));
    if (design.list) { list_draw(root); return; }
    if (design.cols) {
        design_grid(root);
        if (*design.hint) {
            lv_obj_t *note=block(root,251,446,522,56,0x243144,18);
            center(note,5,16,512,design.hint,PEACH,F(18));
        }
        return;
    }
    if (*design.caption) {
        lv_obj_t *preview=block(root,565,82,438,427,0x151f2c,22);
        text(preview,22,22,390,TR("Preview","Vorschau"),BLUE,F(18));
        if (*design.samples[0].domain) {
            lv_obj_t *box=block(preview,18,74,402,245,BASE,20);
            design_sample(box,402,245,&design.samples[0]);
        } else {
            text(preview,22,92,390,design.caption,WHITE,F(20));
            text(preview,22,142,390,design.status,MUTED,F(18));
        }
        text(preview,22,371,390,TR("Done returns to your page","Fertig bringt dich zur Seite"),MUTED,F(16));
    }
    if (design.banks>1) {
        int width=*design.caption?555:1024;
        lv_obj_t *clip=block(root,0,76,width,440,0,0);
        lv_obj_set_style_bg_opa(clip,LV_OPA_TRANSP,0);
        design.sheet=block(clip,0,-76,width,516,0,0);
        lv_obj_set_style_bg_opa(design.sheet,LV_OPA_TRANSP,0);
        menu_target(design.sheet);
        root=design.sheet;
    }
    menu_rows(root,design.rows,true);
}
