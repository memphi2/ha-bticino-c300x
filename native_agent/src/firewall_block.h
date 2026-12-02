#ifndef C300X_FIREWALL_BLOCK_H
#define C300X_FIREWALL_BLOCK_H

#include <stddef.h>

/* Whether the ACCEPT rules the managed block (the lines from begin_marker
 * to end_marker) adds to INPUT for the given ports are reached when the
 * boot script runs. The IPv4 block appends its rules (block_inserts 0),
 * the IPv6 block inserts them at the top of INPUT (1).
 *
 * Not a shell parser: every line outside the block must be blank, a
 * comment, a plain assignment, a for loop line or a `tool` command made of
 * plain words. 1 when none of them puts an INPUT DROP or REJECT rule that
 * could match the ports ahead of the block's rules; 0 when one does; -1
 * for any line it cannot classify. A rule counts as narrowed, and so
 * harmless, only by a match that provably leaves the ports out: an ICMP or
 * IGMP protocol, destination ports that are all other ports, or a state
 * without NEW. */
int c300x_firewall_block_reached(
    const char *content,
    size_t len,
    const char *begin_marker,
    const char *end_marker,
    const char *tool,
    int block_inserts,
    const unsigned *ports,
    size_t port_count
);

#endif
