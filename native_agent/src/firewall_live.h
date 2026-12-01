#ifndef C300X_FIREWALL_LIVE_H
#define C300X_FIREWALL_LIVE_H

#include <stddef.h>

/* Whether the kernel filters incoming traffic of one address family, read
 * from its iptables filter table without changing it. */
enum c300x_input_filter {
    C300X_INPUT_FILTER_UNKNOWN = 0,
    /* No filter table, or INPUT accepts everything: policy ACCEPT and only
     * ACCEPT or RETURN rules. */
    C300X_INPUT_FILTER_OFF,
    /* A DROP policy or any rule that may drop, reject or jump elsewhere. */
    C300X_INPUT_FILTER_ON,
};

/* family is AF_INET or AF_INET6. */
enum c300x_input_filter c300x_firewall_live_input(int family);
const char *c300x_input_filter_name(enum c300x_input_filter filter);
/* The INPUT chain of a filter table as IPT_SO_GET_ENTRIES returns it. */
enum c300x_input_filter c300x_firewall_classify_input(
    int family,
    const unsigned char *table,
    size_t table_size,
    unsigned int hook_entry,
    unsigned int underflow
);

#endif
