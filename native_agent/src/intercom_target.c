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
    char kind[12], address[sizeof(target->where)];
    int peer, named, addressed;

    memset(target, 0, sizeof(*target));
    peer = c300x_json_string_field_checked(body, "peer", target->where, sizeof(target->where));
    named = c300x_json_string_field_checked(body, "kind", kind, sizeof(kind));
    addressed = c300x_json_string_field_checked(body, "address", address, sizeof(address));
    if (addressed != 0) {
        if (peer != 0 || named != 1 || (strcmp(kind, "internal") && strcmp(kind, "external"))) return "invalid_kind";
        if (addressed != 1 || !peer_valid(address)) return "invalid_peer";
        c300x_copy_string(target->where, sizeof(target->where), address);
        target->kind = !strcmp(kind, "external") ? 7 : 6;
        return NULL;
    }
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

const char *c300x_intercom_target_check(struct c300x_intercom_target *target, int *status)
{
    int kind;

    *status = 404;
    if (!strcmp(target->where, "4")) {
        /* The display offers them only with their archive object. */
        return c300x_inventory_has(strcmp(target->name, "general") == 0 ? "general_intercom" : "pager")
            ? NULL : "not_configured";
    }
    /* Also the own where: the archive lists a unit there only for another
     * station at the same address, which the display calls the same way. */
    kind = c300x_inventory_intercom_kind(target->where);
    if (kind < 0) {
        *status = 409;
        return kind == C300X_PEER_INCOMPLETE ? "peer_inventory_incomplete" : "ambiguous_peer";
    }
    if (kind == 0) {
        return "unknown_peer";
    }
    if (target->kind && target->kind != kind) {
        *status = 409;
        return "peer_kind_mismatch";
    }
    target->kind = kind;
    target->name = kind == 7 ? "external" : "internal";
    return NULL;
}
