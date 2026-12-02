#ifndef C300X_FIREWALL_BLOCK_H
#define C300X_FIREWALL_BLOCK_H

#include <stddef.h>

/* What c300x_firewall_block_reached returns. */
#define C300X_BLOCK_REACHED 1
/* A rule before the block's rules stops a port: applying the Firewall
 * switch again does not change that. */
#define C300X_BLOCK_STOPPED 0
#define C300X_BLOCK_UNKNOWN (-1)
/* The block lacks a port's rule: applying the Firewall switch rewrites it. */
#define C300X_BLOCK_INCOMPLETE (-2)

/* Whether the ACCEPT rules of the managed block (the lines begin_marker
 * to end_marker) are reached for the given ports when the boot script
 * runs. The block must hold exactly the line sequence the agent writes,
 * each guard with its own rule, and every line in `rules`.
 *
 * No shell parser: every line outside the block must be blank, a comment,
 * a top-level assignment, a for/do/done line in valid loop syntax, or a
 * `tool` command of plain words and known options. Names set must contain
 * a lowercase letter or be one the stock 3.0.6 script sets; $name stands
 * only for such a set name, and only as an option value.
 *
 * REACHED when no line can put an INPUT DROP or REJECT rule that may match
 * the ports ahead of the block's rules; STOPPED when one does; INCOMPLETE
 * when none does but a rule is missing from the block; UNKNOWN for any
 * line it cannot classify, and for a jump to
 * another chain or RETURN that is not narrowed, a flush of INPUT after
 * the block, an OUTPUT policy other than ACCEPT or an OUTPUT rule with a
 * target other than ACCEPT or LOG (the replies leave through OUTPUT).
 * A rule is narrowed, and so harmless, only by a match that provably
 * leaves the ports out: an ICMP or IGMP protocol, destination ports that
 * are all other ports, or the state INVALID alone, none of them negated. */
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
