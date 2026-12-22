#ifndef C300X_FIREWALL_ROUTES_H
#define C300X_FIREWALL_ROUTES_H

#include "agent_update.h"
#include "http_maintenance.h"

#include <stddef.h>

#define C300X_FIREWALL_BUFFER_SIZE 49152

/* The managed block of one address family in its vendor boot script. The
 * two families share every step; what differs is named here. */
struct c300x_firewall_family {
    const char *name;          /* "family" in the status body */
    const char *write_class;   /* what a changed file is recorded as */
    const char *status_route;  /* GET */
    const char *apply_route;   /* POST */
    const char *restore_route; /* POST */
    const char *apply_confirmation;
    const char *restore_confirmation;
    const char *begin_marker;
    const char *end_marker;
    /* Offsets in struct c300x_config: int enabled, char path[]. */
    size_t enabled;
    size_t path;
    /* base followed by the block for the configured ports. */
    int (*build_content)(const struct c300x_config *config, const char *base, char *out, size_t out_len);
    /* Adds the block's rules to the running kernel tables. */
    int (*apply_runtime_rules)(const struct c300x_config *config);
};

extern const struct c300x_firewall_family c300x_firewall_ipv4;
extern const struct c300x_firewall_family c300x_firewall_ipv6;

/* What a boot script holds of the family's block: "missing" (no script),
 * "original", "patched", or "partial" (a begin marker without its end, or an
 * end marker without a begin). The self test reads it the same way. */
const char *c300x_firewall_state_for_content(const struct c300x_firewall_family *family, const char *content,
    int exists);

/* Both return nonzero on success. state names what was found or reached:
 * "patched", "original", "missing", "partial", "runtime_apply_failed". */
int c300x_firewall_apply(const struct c300x_firewall_family *family, const struct c300x_config *config,
    int *exists, int *changed_files, char *state, size_t state_len);
int c300x_firewall_restore(const struct c300x_firewall_family *family, const struct c300x_config *config,
    int *exists, int *changed_files, char *state, size_t state_len);

/* --firewall-bootstrap <boot script> <api port> <rtsp port> <media 0|1>: the
 * IPv4 block the installer lays over the boot script, made by the same code
 * as POST /api/v1/maintenance/firewall/actions/apply, and the ports opened.
 * Prints changed_files=0 or 1; 2 for wrong arguments, 1 on failure. */
int c300x_firewall_cli(int argc, char **argv);

/* After an agent update: writes again the blocks whose text changed, for
 * the families that are enabled and patched. */
int c300x_firewall_reapply_after_update(const struct c300x_config *config,
    struct agent_update_change_summary *summary);

/* Once at the agent's start: the rules of every family whose block is kept. */
void c300x_firewall_start(const struct c300x_config *config);

/* The status, apply and restore routes of both families; 0 for any other
 * path or method. Called only after API admission. */
int c300x_firewall_route(struct c300x_http_maintenance *owner, int client_fd,
    const struct c300x_config *config, const struct request *request);

#endif
