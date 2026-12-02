#ifndef C300X_FIREWALL_BLOCK_H
#define C300X_FIREWALL_BLOCK_H

#include <stddef.h>

/* Whether the ACCEPT rules of the managed block (the lines begin_marker to
 * end_marker) are reached for the given ports when the boot script runs.
 * Every line in `rules` must stand in the block as written (leading blanks
 * aside), and every other block line must have the shape the agent writes.
 *
 * No shell parser: every line outside the block must be blank, a comment,
 * a lowercase or stock-script assignment at the top level, a for/do/done
 * line, or a `tool` command of plain words and known options, with $name
 * only for a variable the script sets and only as an option value.
 * Returns 1 when none of these lines can put an INPUT DROP or REJECT rule
 * that may match the ports ahead of the block's rules; 0 when one does or a
 * rule is missing from the block; -1 for any line it cannot classify, and
 * for an OUTPUT policy other than ACCEPT or an OUTPUT rule with another
 * target than ACCEPT or LOG (the replies leave through OUTPUT). A rule is narrowed, and so harmless,
 * only by a match that provably leaves the ports out: an ICMP or IGMP
 * protocol, destination ports that are all other ports, or only the states
 * ESTABLISHED, RELATED and INVALID, none of them negated. */
int c300x_firewall_block_reached(
    const char *content,
    size_t len,
    const char *begin_marker,
    const char *end_marker,
    const char *tool,
    const unsigned *ports,
    size_t port_count,
    const char *const *rules,
    size_t rule_count
);

#endif
