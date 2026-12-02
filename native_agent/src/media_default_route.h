#ifndef C300X_MEDIA_DEFAULT_ROUTE_H
#define C300X_MEDIA_DEFAULT_ROUTE_H

#include "outdoor_units.h"

/* Full where remains the identity. Only the explicitly declared, uniquely
 * mapped archive default can use a different SIP destination. */
const char *c300x_unit_stream_dial(const struct c300x_config *config, const struct c300x_outdoor_units *units,
                                  int index);
#endif
