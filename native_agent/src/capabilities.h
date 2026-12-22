#ifndef C300X_CAPABILITIES_H
#define C300X_CAPABILITIES_H

#include "c300x_agent.h"
#include "capabilities_context.h"

/* Serialize an already resolved runtime snapshot without device or network I/O. */
int c300x_capabilities_json(
    const struct c300x_config *config,
    const struct c300x_capabilities_context *context,
    char *body,
    size_t body_len
);

#endif
