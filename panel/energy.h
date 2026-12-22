/* Dashboard subviews keep touch targets separate from page navigation. */
static int energy_mode, energy_mask=1, hidden_curves, flow_room, flow_count;
/* The accent follows the selected theme, so read it at draw time. */
static int energy_color(int i)
{
    const int colors[]={GOLD,BLUE,GREEN,0xc5a5ff};
    return colors[i];
}
static int profile_points[4][288], gauges[5];
static bool profile_loaded, gauges_loaded, hourly_view;
static char flow_title[41];
static struct flow_row { char name[41]; int id, watts; } flow_rows[5];
static int flow_total, profile_low, profile_high;

static bool energy_number(char **s, int *out)
{
    char *value=strsep(s,"\t");
    if (!value) return false;
    if (EQ(value,"-")) *out=INT32_MIN;
    else if (digits(value+(*value=='-'),9)) *out=atoi(value);
    else return false;
    return true;
}

static bool energy_data(char *s)
{
    char kind=*s++;
    int n,m;
    if (kind=='V') {
        if (!energy_number(&s,&n) || n<1 || n>15 || !energy_number(&s,&m) ||
            m<0 || m>3 || !(n & (1<<m)) || s) return false;
        energy_mask=n;
        energy_mode=m;
    } else if (kind=='C' && !*s) {
        profile_loaded=gauges_loaded=false;
    } else if (kind=='P') {
        if (!energy_number(&s,&n) || n<0 || n>=4 || !energy_number(&s,&m) ||
            m<0 || m>240 || m%48) return false;
        for (int j=0;j<48;j++)
            if (!energy_number(&s,&profile_points[n][m+j])) return false;
        if (s) return false;
        if (!n && !m) profile_loaded=false;
        if (n==3 && m==240) profile_loaded=true;
    } else if (kind=='B') {
        for (int j=0;j<5;j++)
            if (!energy_number(&s,&gauges[j])) return false;
        if (s) return false;
        gauges_loaded=true;
    } else if (kind=='F') {
        if (!energy_number(&s,&flow_room) || flow_room<0) return false;
        char *title=strsep(&s,"\t");
        if (!title || strlen(title)>40 || !energy_number(&s,&flow_total)) return false;
        strcpy(flow_title,title);
        flow_count=0;
        while (s) {
            if (flow_count>=5) return false;
            struct flow_row *row=&flow_rows[flow_count++];
            if (!energy_number(&s,&row->id) || row->id<0 ||
                !energy_number(&s,&row->watts) || row->watts<0 || !s) return false;
            char *name=strsep(&s,"\t");
            if (strlen(name)>40) return false;
            strcpy(row->name,name);
        }
    } else return false;
    energy_day_changed=power_changed=true;
    return true;
}

static void energy_select(int action)
{
    if (action<0) {
        if (action==-5) hourly_view=!hourly_view;
        else hidden_curves^=1<<(-1-action);
        energy_day_changed=power_changed=true;
        return;
    }
    int mode=action>=4 ? 2 : action;
    if (printf("E %d %d\n",mode,action>=4?action-4:0)<0 || fflush(stdout)) finish(8);
}

static void energy_press(lv_event_t *e)
{
    if (!waiting && page==POWER_PAGE && detail<0) energy_select(arg(e));
}

static void energy_tabs(lv_obj_t *root)
{
    const char *names[]={TR("Overview","Übersicht"),TR("Profile","Profil"),
                         TR("Power flow","Leistungsfluss"),TR("Balance","Bilanz")};
    int count=__builtin_popcount((unsigned)energy_mask), x=18;
    int w=1000/count;
    for (int i=0;i<4;i++) if (energy_mask & (1<<i)) {
        lv_obj_t *b=block(root,x,78,w-12,49,i==energy_mode?0x204054:0x192331,16);
        center(b,0,13,w-12,names[i],i==energy_mode?BLUE:MUTED,F(18));
        if (count>1) bind_swipe(b,SWIPE_ENERGY);
        click(b,energy_press,i);
        x+=w;
    }
}

static void energy_curves(lv_event_t *e)
{
    double lo=profile_low, hi=profile_high;
    for (int i=0;i<4;i++) if (!(hidden_curves&(1<<i))) {
        int prev=-1;
        for (int j=0;j<288;j++) {
            int v=profile_points[i][j];
            if (v==INT32_MIN) {prev=-1;continue;}
            int y=6+(int)round(202*(hi-v)/(hi-lo)),x=5+j*3;
            stroke(e,prev<0?x-1:x-3,prev<0?y:prev,x,y,2,energy_color(i));
            prev=y;
        }
    }
}

static void energy_profile(lv_obj_t *root)
{
    lv_obj_t *o=block(root,18,139,988,302,0x1c2633,22);
    heading(o,20,13,925,TR("Power today  /  kW","Leistung heute  /  kW"),F(20));
    int lo=0,hi=1;
    bool found=false;
    for (int i=0;profile_loaded && i<4;i++) if (!(hidden_curves&(1<<i))) {
        for (int j=0;j<288;j++) {
            int v=profile_points[i][j];
            if (v==INT32_MIN) continue;
            found=true;
            lo=LV_MIN(lo,v);
            hi=LV_MAX(hi,v);
        }
    }
    if (!found) {
        center(o,0,143,988,TR("No readings","Keine Messwerte"),MUTED,F(20));
        return;
    }
    profile_low=lo;
    profile_high=hi;
    for (int i=0;i<=4;i++) {
        char label[32];
        snprintf(label,sizeof label,"%.2f",(hi-(hi-(double)lo)*i/4.0)/1000);
        text(o,12,43+51*i,76,label,MUTED,F(16));
        block(o,87,52+51*i,867,1,0x384759,0);
    }
    for (int i=0;i<=6;i++) {
        char label[16];
        snprintf(label,sizeof label,"%02d:00",4*i);
        center(o,55+144*i,269,72,label,MUTED,F(16));
    }
    lv_obj_t *chart=block(o,85,46,874,218,BASE,0);
    lv_obj_set_style_bg_opa(chart,LV_OPA_TRANSP,0);
    lv_obj_add_event_cb(chart,energy_curves,LV_EVENT_DRAW_MAIN,NULL);
}

static void energy_arc(lv_event_t *e)
{
    int i=arg(e);
    lv_area_t a;
    lv_obj_get_coords(lv_event_get_target_obj(e),&a);
    lv_draw_arc_dsc_t d;
    lv_draw_arc_dsc_init(&d);
    d.center=(lv_point_t){a.x1+lv_area_get_width(&a)/2,a.y1+151};
    d.radius=100; d.width=14; d.rounded=1;
    d.start_angle=180; d.end_angle=360;
    d.color=lv_color_hex(0x394857);
    lv_draw_arc(lv_event_get_layer(e),&d);
    if (!gauges_loaded || gauges[i]==INT32_MIN) return;
    double fraction=i?gauges[i]/100.0:fabs((double)gauges[i])/(double)LV_MAX(1,gauges[4]);
    if (fraction<=0) return;
    d.color=lv_color_hex(energy_color((i+1)%4));
    d.end_angle=180+(int)round(180*fmin(fraction,1));
    lv_draw_arc(lv_event_get_layer(e),&d);
}

static void energy_balance(lv_obj_t *root)
{
    const char *names[]={TR("Net grid import","Netzbezug netto"),TR("Solar self-use","PV-Eigenverbrauch"),
                         TR("Self-sufficiency","Autarkie"),TR("Low-carbon energy","CO2-armer Strom")};
    int count=0;
    for (int i=0;gauges_loaded && i<4;i++) if (gauges[i]!=INT32_MIN) count++;
    if (!count) center(root,18,304,988,TR("No statistics today","Keine Tagesstatistik"),MUTED,F(20));
    int k=0;
    for (int i=0;gauges_loaded && i<4;i++) if (gauges[i]!=INT32_MIN) {
        int w=(k==count-1 && count%2)?988:488;
        lv_obj_t *o=block(root,18+500*(k%2),139+190*(k/2),w,178,0x1c2633,20);
        lv_obj_add_event_cb(o,energy_arc,LV_EVENT_DRAW_MAIN,(void *)(intptr_t)i);
        center(o,0,12,w,names[i],WHITE,F(18));
        char label[32];
        if (i) snprintf(label,sizeof label,"%d %%",gauges[i]);
        else snprintf(label,sizeof label,"%.2f kWh",gauges[i]/1000.0);
        center(o,0,112,w,label,WHITE,fit(label,165,F(24)));
        k++;
    }
}

static void energy_ribbon(lv_event_t *e, int x, int y, int end, int target, int width, int color)
{
    for (int j=1;j<=16;j++) {
        double f=j/16.0;
        int next=x+(end-x)/(17-j);
        double t=(j-1)/16.0;
        int a=y+round((target-y)*t*t*(3-2*t));
        int b=y+round((target-y)*f*f*(3-2*f));
        stroke(e,x,a,next,b,width,color);
        x=next;
    }
}

/* Where the arrow of source row i points: into Home for a positive reading,
   back to its box for charging or export. Returns 0 without a flow. */
static int flow_tip(int i, double watts, int *x, int *y)
{
    if (!watts) return 0;
    *x=watts>0?375:165;
    *y=watts>0?158+25*i:88+i*102;
    return watts>0?1:-1;
}

static void flow_graph(lv_event_t *e)
{
    int order[]={1,0,2};
    double total=fmax(1,atof(power[3]));
    for (int i=0;i<3;i++) {
        int n=order[i], y=88+i*102, tx, ty;
        double watts=atof(power[n]);
        int dir=flow_tip(i,watts,&tx,&ty);
        if (!dir) continue;
        int width=4+round(40*fmin(1,fabs(watts)/total)), half=width/2+8;
        energy_ribbon(e,165,y,375,158+25*i,width,energy_color(n));
        stroke(e,tx+dir*12,ty,tx-dir*6,ty-half,4,energy_color(n));
        stroke(e,tx+dir*12,ty,tx-dir*6,ty+half,4,energy_color(n));
    }
    for (int i=0;i<flow_count;i++) {
        int width=3+round(38*fmin(1,flow_rows[i].watts/total));
        energy_ribbon(e,478,155+14*i,638,79+i*52,width,flow_rows[i].id?BLUE:0x7094a8);
    }
}

static void energy_flow(lv_obj_t *root)
{
    lv_obj_t *o=block(root,18,139,988,368,0x1c2633,22);
    lv_obj_add_event_cb(o,flow_graph,LV_EVENT_DRAW_MAIN,NULL);
    const char *names[]={TR("Solar","Solar"),atoi(power[1])<0?TR("Export","Einspeisung"):TR("Grid","Netz"),
                         atoi(power[2])<0?TR("Charging","Laden"):TR("Battery","Akku"),TR("Home","Haus")};
    const int order[]={1,0,2,3};
    for (int i=0;i<4;i++) {
        int n=order[i],x=i==3?342:10,y=i==3?143:49+i*102;
        lv_obj_t *box=block(o,x,y,166,81,0x121e2c,20);
        center(box,0,11,166,names[n],energy_color(n),F(18));
        char label[32]="-";
        if (energy_valid(n)) snprintf(label,sizeof label,"%.0f W",fabs(atof(power[n])));
        center(box,0,40,166,label,WHITE,fit(label,160,F(24)));
    }
    if (flow_room) {
        lv_obj_t *back=block(o,590,2,380,46,0x284152,14);
        center(back,0,12,375,flow_title,BLUE,F(18));
        symbol(back,12,12,21,BLUE,"back");
        click(back,energy_press,4);
    } else {
        heading(o,20,10,530,TR("Power now","Aktueller Leistungsfluss"),F(20));
        text(o,651,12,315,TR("Rooms","Räume"),MUTED,F(18));
    }
    if (!flow_count) center(o,600,160,368,TR("No active devices","Keine aktiven Geräte"),MUTED,F(18));
    for (int i=0;i<flow_count;i++) {
        struct flow_row *row=&flow_rows[i];
        lv_obj_t *b=block(o,627,55+52*i,345,46,0x2a394b,13);
        text(b,12,12,213,row->name,row->id?BLUE:WHITE,fit(row->name,212,F(18)));
        char label[32];
        snprintf(label,sizeof label,"%d W",row->watts);
        center(b,223,12,120,label,WHITE,fit(label,118,F(18)));
        if (row->id) click(b,energy_press,4+row->id);
    }
    if (!flow_room && flow_total>=0 && energy_valid(3) && atof(power[3])>flow_total) {
        char label[64];
        snprintf(label,sizeof label,"%s   %.0f W",TR("Untracked","Nicht erfasst"),atof(power[3])-flow_total);
        center(o,590,327,390,label,MUTED,F(18));
    }
}

static void distribution_lines(lv_event_t *e)
{
    if (energy_valid(5)) stroke(e,106,135,463,135,5,BLUE);
    if (energy_valid(4)) stroke(e,273,79,453,135,4,GOLD);
    if (energy_valid(7)) stroke(e,273,191,453,135,4,GREEN);
}

static void distribution(lv_obj_t *root)
{
    lv_obj_t *o=block(root,18,239,565,268,0x1c2633,22);
    click(o,energy_press,-5);
    lv_obj_add_event_cb(o,distribution_lines,LV_EVENT_DRAW_MAIN,NULL);
    heading(o,18,14,205,TR("Today","Heute"),F(20));
    text(o,428,15,139,TR("Hourly  >","Stunden  >"),BLUE,F(16));
    int xs[]={222,40,222,402},ys[]={10,76,142,76},index[]={4,5,7,9};
    const char *names[]={"Solar",TR("Import","Bezug"),TR("Discharge","Entladen"),TR("Home","Haus")};
    for (int i=0;i<4;i++) {
        lv_obj_t *circle=block(o,xs[i],ys[i],116,116,0x121e2c,58);
        lv_obj_set_style_border_width(circle,3,0);
        lv_obj_set_style_border_color(circle,lv_color_hex(energy_color(i)),0);
        center(circle,0,29,110,names[i],energy_color(i),F(16));
        char label[32]="-";
        if (energy_valid(index[i])) snprintf(label,sizeof label,"%.2f",atof(power[index[i]])/1000);
        center(circle,0,53,110,label,WHITE,fit(label,102,F(20)));
        center(circle,0,80,110,"kWh",MUTED,F(14));
    }
    o=block(root,595,239,411,268,0x1c2633,22);
    heading(o,20,15,370,TR("Net grid use today","Netzbilanz heute"),F(20));
    char label[48]="-";
    double in=atof(power[5]),out=atof(power[6]);
    if (energy_valid(5) && energy_valid(6)) snprintf(label,sizeof label,"%.2f kWh",(in-out)/1000);
    text(o,20,47,371,label,BLUE,F(24));
    block(o,20,87,370,10,0x35465a,5);
    if (energy_valid(5) && energy_valid(6) && in+out>0 && in>=0 && out>=0) {
        int w=round(370*in/(in+out));
        if (w) block(o,20,87,w,10,BLUE,5);
        if (w<370) block(o,20+w,87,370-w,10,GOLD,5);
    }
    const char *rows[]={TR("Import","Bezug"),TR("Export","Einspeisung"),TR("Charge","Laden"),TR("Discharge","Entladen")};
    int ids[]={5,6,8,7};
    for (int i=0;i<4;i++) {
        text(o,20,115+36*i,190,rows[i],MUTED,F(18));
        strcpy(label,"-");
        if (energy_valid(ids[i])) snprintf(label,sizeof label,"%.2f kWh",atof(power[ids[i]])/1000);
        lv_obj_t *v=text(o,191,115+36*i,197,label,WHITE,F(18));
        lv_obj_set_style_text_align(v,LV_TEXT_ALIGN_RIGHT,0);
    }
}
