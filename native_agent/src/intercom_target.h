#ifndef C300X_INTERCOM_TARGET_H
#define C300X_INTERCOM_TARGET_H

#include <stddef.h>

/* What POST /api/v1/intercom/actions/call asks the station to call: one
 * intercom unit ({"kind":"internal|external","address":"<where>"} or the
 * legacy {"peer":"<where>"}) or every unit ({"kind":"general"} or
 * {"kind":"pager"}), as the station's display does. */
struct c300x_intercom_target {
    const char *name; /* internal, external, general, pager */
    int kind;         /* the bus kind: 6, 7 or 14 */
    char where[8];    /* the unit's where, or 4 for every unit */
};

/* The request body: NULL, or the refusal (invalid_peer, invalid_kind). */
const char *c300x_intercom_target_parse(const char *body, struct c300x_intercom_target *target);
/* The station's archive: NULL, or the refusal with *status (404
 * unknown_peer, not_configured; 409 ambiguous_peer, peer_inventory_incomplete,
 * peer_kind_mismatch). A unit at the station's own where is called only when
 * the archive lists one there: another station at the same address. */
const char *c300x_intercom_target_check(struct c300x_intercom_target *target, int *status);

#endif
