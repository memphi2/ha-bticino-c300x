/* With QT_STUB: stands in for Qt's GUI library, with QApplication's start
 * drag distance as Qt keeps it (4 pixels until it is set).
 * Without: stands in for the display program linked against it; prints the
 * distance as the program sees it once it runs. */
#include <stdio.h>

void set_start_drag_distance(int pixels) __asm__("_ZN12QApplication20setStartDragDistanceEi");
int start_drag_distance(void) __asm__("_ZN12QApplication17startDragDistanceEv");

#ifdef QT_STUB
static int distance = 4;

void set_start_drag_distance(int pixels)
{
    distance = pixels;
}

int start_drag_distance(void)
{
    return distance;
}
#else
int main(void)
{
    printf("%d\n", start_drag_distance());
    return 0;
}
#endif
