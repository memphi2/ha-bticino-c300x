#ifndef C300X_CAPABILITIES_MAINTENANCE_H
#define C300X_CAPABILITIES_MAINTENANCE_H

#include "capabilities.h"

#include <stddef.h>

/* The "maintenance" member of the capabilities answer, with its comma. */
int c300x_capabilities_maintenance_json(const struct c300x_config *config,
    const struct c300x_capabilities_context *context, char *out, size_t out_len);

#endif
