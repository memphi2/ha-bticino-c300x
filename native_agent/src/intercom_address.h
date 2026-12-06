#ifndef C300X_INTERCOM_ADDRESS_H
#define C300X_INTERCOM_ADDRESS_H

#include "intercom_frame.h"

const char *c300x_intercom_call_kind(const struct c300x_intercom_bus_frame *frame);
int c300x_intercom_incoming_target(const struct c300x_intercom_bus_frame *frame, const char *own);
/* Writes the display's end frame; returns the kind the call started with (possibly NULL). */
const char *c300x_intercom_end_frame(const struct c300x_intercom *call, const char *own, char *out, size_t size);

#endif
