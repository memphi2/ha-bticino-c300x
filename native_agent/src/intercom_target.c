#include "intercom_target.h"

#include <string.h>

#include "json_util.h"
#include "station_inventory.h"
#include "string_util.h"

/* An indoor unit: 1 and its address, one or two digits, and #2 behind it
 * for a unit on the public riser, as the archive names it. */
static int peer_valid(const char *peer)
{
    size_t length = strspn(peer, "0123456789");

    return length >= 2 && length <= 3 && peer[0] == '1' && (!peer[length] || !strcmp(peer + length, "#2"));
}

const char *c300x_intercom_target_parse(const char *body, struct c300x_intercom_target *target)
{
    char kind[12];
    int peer, named;

    memset(target, 0, sizeof(*target));
    peer = c300x_json_string_field_checked(body, "peer", target->where, sizeof(target->where));
    named = c300x_json_string_field_checked(body, "kind", kind, sizeof(kind));
    if (named == 0) {
        return peer == 1 && peer_valid(target->where) ? NULL : "invalid_peer";
    }
    /* Every unit: the general call (kind 6) or the pager (kind 14), target 4. */
    if (named != 1 || peer != 0 || (strcmp(kind, "general") != 0 && strcmp(kind, "pager") != 0)) {
        return "invalid_kind";
    }
    target->name = strcmp(kind, "general") == 0 ? "general" : "pager";
    target->kind = strcmp(kind, "general") == 0 ? 6 : 14;
    c300x_copy_string(target->where, sizeof(target->where), "4");
    return NULL;
}

const char *c300x_intercom_target_check(struct c300x_intercom_target *target, const char *own, int *status)
{
    int kind;

    *status = 404;
    if (target->name != NULL) {
        /* The display offers them only with their archive object. */
        return c300x_inventory_has(strcmp(target->name, "general") == 0 ? "general_intercom" : "pager")
            ? NULL : "not_configured";
    }
    kind = strcmp(target->where, own) == 0 ? 0 : c300x_inventory_intercom_kind(target->where);
    if (kind < 0) {
        /* An internal and an external unit at this where: no guess. */
        *status = 409;
        return "ambiguous_peer";
    }
    if (kind == 0) {
        return "unknown_peer";
    }
    target->kind = kind;
    target->name = kind == 7 ? "external" : "internal";
    return NULL;
}
