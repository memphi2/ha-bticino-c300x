#ifndef PANEL_DIRECT_VIDEO_H
#define PANEL_DIRECT_VIDEO_H
#include <stdbool.h>

/* The picture area of a live camera inside the 1024 x 600 layout. */
struct video_rect { int x, y, w, h; };
struct video_rect video_rect(int ratio);
bool video_rect_test(void);
#endif
