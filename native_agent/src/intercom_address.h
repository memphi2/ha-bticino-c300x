#ifndef C300X_INTERCOM_ADDRESS_H
#define C300X_INTERCOM_ADDRESS_H

#include "intercom_frame.h"

int c300x_intercom_peer_valid(const char *peer);
int c300x_intercom_kind_number(const char *kind);
/* An OPEN answer or end for this call. Only a match may refine the kind or peer. */
int c300x_intercom_accept_follow(struct c300x_intercom *call, const struct c300x_intercom_bus_frame *frame,
                                 const char *own);
const char *c300x_intercom_call_kind(const struct c300x_intercom_bus_frame *frame);
int c300x_intercom_incoming_target(const struct c300x_intercom_bus_frame *frame, const char *own);
/* A start frame with the own where in front: 1 the station calls, 0 not, -1
 * only its call state tells (5 calling, 1 or 2 ringing here). That is the
 * own where 125 (address 25), the placeholder of an incoming call, before
 * another target, and the own where before itself on aswm: the display's
 * call to another station at the same address, or bt_vct passing on that
 * station's call to this one. */
int c300x_intercom_own_start(const struct c300x_intercom_bus_frame *frame, const char *own, int gui);
/* Writes the display's end frame; returns the kind the call started with (possibly NULL). */
const char *c300x_intercom_end_frame(const struct c300x_intercom *call, const char *own, char *out, size_t size);

#endif
