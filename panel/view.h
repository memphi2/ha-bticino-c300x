#pragma once
#include <stdbool.h>

/* The development demo. It is not part of the station executable. */
enum page { FAVORITES, LIGHTS, CLIMATE, DEMO_PAGES };
void panel_show(enum page page);
bool panel_closed(void);
int panel_test(void);
