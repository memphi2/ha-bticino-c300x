#ifndef C300X_FIRMWARE_VERSION_H
#define C300X_FIRMWARE_VERSION_H

#include "c300x_agent.h"

/* The firmware the station's web server file declares, when it is a plain
 * version (digits, letters, '.', '-', '_'); empty otherwise. */
void resolve_device_firmware(char *out, size_t out_len);

#endif
