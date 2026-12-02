#ifndef C300X_FIREWALL_LIVE_H
#define C300X_FIREWALL_LIVE_H

#include <stddef.h>

/* Whether the kernel filters incoming traffic of one address family, read
 * from its iptables tables without changing them. */
enum c300x_input_filter {
    C300X_INPUT_FILTER_UNKNOWN = 0,
    /* No filter table, or INPUT accepts everything: policy ACCEPT and only
     * ACCEPT, RETURN or counting rules; and filter OUTPUT, raw PREROUTING
     * and OUTPUT, and every mangle chain but FORWARD accept everything too
     * (a missing raw or mangle table counts as accepting). */
    C300X_INPUT_FILTER_OFF,
    /* filter INPUT has a DROP policy or a rule that may drop, reject or
     * jump elsewhere. Anything else that is not plain ACCEPT in the other
     * chains, or a table that cannot be read, is UNKNOWN. */
    C300X_INPUT_FILTER_ON,
};

/* family is AF_INET or AF_INET6. */
enum c300x_input_filter c300x_firewall_live_input(int family);
const char *c300x_input_filter_name(enum c300x_input_filter filter);
/* One built-in chain (its hook entry to its policy at the underflow) of a
 * table as IPT_SO_GET_ENTRIES returns it. */
enum c300x_input_filter c300x_firewall_classify_input(
    int family,
    const unsigned char *table,
    size_t table_size,
    unsigned int hook_entry,
    unsigned int underflow
);

#endif
