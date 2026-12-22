#pragma once
#include <stdbool.h>

/* The live panel that HA starts on the station. */
bool live_start(bool local_alpha);
void live_disconnect(void);
void live_reconnect(void);
bool live_step(void);
bool live_loaded(void);
int live_result(void);
void live_wait(unsigned delay);
