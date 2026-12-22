/* Where a decoded camera picture sits in the layout. The socket decoder is the
 * only video path: the panel scales every frame into its own LVGL image. */
#include "direct_video.h"
#include "scale.h"

#define MIN(a, b) ((a) < (b) ? (a) : (b))

struct video_rect video_rect(int ratio)
{
    /* Fit the display aspect, not the slightly wider LVGL canvas. */
    const int screen = (SCREEN_WIDTH * 10000 + SCREEN_HEIGHT / 2) / SCREEN_HEIGHT;
    int w = MIN(SOURCE_WIDTH, (SOURCE_WIDTH * ratio + screen / 2) / screen);
    int h = MIN(SOURCE_HEIGHT, (SOURCE_HEIGHT * screen + ratio / 2) / ratio);
    return (struct video_rect){(SOURCE_WIDTH - w) / 2, (SOURCE_HEIGHT - h) / 2, w, h};
}

bool video_rect_test(void)
{
    struct video_rect wide = video_rect(17778), narrow = video_rect(13333);
    struct video_rect full = video_rect(16667);
    return wide.w == 1024 && wide.h == 563 && wide.y == 18 && narrow.w == 819 &&
           narrow.h == 600 && full.w == 1024 && full.h == 600;
}
