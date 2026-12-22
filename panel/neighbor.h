/* Render a read-only neighbor using the same grid. No camera, access
 * session, or subscription is started by a tentative gesture. */
static void draw_neighbor(void)
{
    lv_obj_clean(neighbor);
    lv_obj_t *body = page_body;
    int saved_page = page, saved_offset = offset, saved_detail = detail, saved_room = room;
    page_body = neighbor;
    page = neighbor_page;
    offset = LV_MAX(0,neighbor_bank);
    detail = -1;
    if (neighbor_bank<0) room = CLIMATE_BASE;
    int first = first_slot(page), n = counts[page];
    int probe=offset;
    if (neighbor_bank>=0 && page==3 && room-first<=probe) probe++;
    if (page == POWER_PAGE) {
        power_view();
        power_box = NULL;
    } else if (probe>=0 && probe<16 && *peek_tiles[probe].domain && (n <= 8 || capacity(page) || page == 3 || page == ALARM_PAGE)) {
        lv_obj_t *old_cards[16], *old_readouts[16];
        memcpy(old_cards,cards+first,n*sizeof *cards);
        memcpy(old_readouts,readouts+first,n*sizeof *readouts);
        memset(cards+first,0,n*sizeof *cards);
        memset(readouts+first,0,n*sizeof *readouts);
        struct picture saved[16];
        struct tile original[16];
        memcpy(saved, pictures, sizeof saved);
        memset(pictures, 0, sizeof pictures);
        memcpy(original, tiles+first, n*sizeof *tiles);
        memcpy(tiles+first, peek_tiles, n*sizeof *tiles);
        if (neighbor_bank>=0 && page==3) tiles[room]=original[room-first];
        previewing = true;
        if (page == ALARM_PAGE)
            wide(first, 0, false);
        else
            draw_grid(n, tab_count==1 && (page==0 || page>=4));
        previewing = false;
        memcpy(tiles+first, original, n*sizeof *tiles);
        memcpy(pictures, saved, sizeof pictures);
        memcpy(cards+first,old_cards,n*sizeof *cards);
        memcpy(readouts+first,old_readouts,n*sizeof *readouts);
    } else {
        lv_obj_t *box = card(18,78,988,424,BLUE);
        symbol(box,462,142,64,BLUE,symbols[page]);
        center(box,0,230,988,pages[page],WHITE,F(24));
    }
    page = saved_page;
    offset = saved_offset;
    detail = saved_detail;
    room = saved_room;
    page_body = body;
    lv_obj_t *shield = block(neighbor, 0, 76, PAGE_WIDTH, 440, BASE, 0);
    lv_obj_set_style_bg_opa(shield, LV_OPA_TRANSP, 0);
    lv_obj_set_clickable(shield, true);
}
