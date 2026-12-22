#pragma once
#include <stdint.h>

/* The panel lays out 1024 x 600 pixels. The station shows 800 x 480. */
#define SOURCE_WIDTH 1024
#define SOURCE_HEIGHT 600
#define SCREEN_WIDTH 800
#define SCREEN_HEIGHT 480

/* Scale the screen pixels that the source rectangle x1..x2, y1..y2 (inclusive)
 * affects, with bilinear filtering. Both images are XRGB8888; stride is in
 * pixels. The source holds the complete current frame. */
void scale_area(const uint32_t *source, uint32_t *screen, int screen_stride, int x1, int y1,
                int x2, int y2);
