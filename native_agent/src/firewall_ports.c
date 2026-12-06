#include "firewall_live.h"

#include <netinet/in.h>
#include <linux/netfilter_ipv4/ip_tables.h>
#include <linux/netfilter/xt_conntrack.h>
#include <stdint.h>
#include <string.h>

/* Match valid incoming TCP/UDP traffic. A conditional rule contributes a
 * possible verdict; report a result only when all possible paths agree. */
enum match { NEVER, MAYBE, ALWAYS };
enum outcome { OPEN = 1, CLOSED = 2, EITHER = OPEN | CLOSED };

static enum match ports(const uint16_t src[2], const uint16_t dst[2],
                        unsigned port, unsigned inv)
{
    int inside = port >= dst[0] && port <= dst[1];
    if (inside == !!(inv & XT_TCP_INV_DSTPT)) {
        return NEVER;
    }
    return src[0] == 0 && src[1] == UINT16_MAX && !(inv & ~XT_TCP_INV_DSTPT) ? ALWAYS : MAYBE;
}

static enum match extension(const struct xt_entry_match *m, unsigned proto, unsigned port)
{
    size_t size = m->u.user.match_size - sizeof(*m);
    if (!memcmp(m->u.user.name, "tcp", 4) && !m->u.user.revision && proto == IPPROTO_TCP
        && size >= sizeof(struct xt_tcp)) {
        struct xt_tcp t;
        memcpy(&t, m->data, sizeof(t));
        enum match r = ports(t.spts, t.dpts, port, t.invflags);
        return r == ALWAYS && (t.option || t.flg_mask) ? MAYBE : r;
    }
    if (!memcmp(m->u.user.name, "udp", 4) && !m->u.user.revision && proto == IPPROTO_UDP
        && size >= sizeof(struct xt_udp)) {
        struct xt_udp u;
        memcpy(&u, m->data, sizeof(u));
        return ports(u.spts, u.dpts, port, u.invflags);
    }
    if (!memcmp(m->u.user.name, "conntrack", 10)) {
        /* Never classify a DROP restricted to INVALID as blocking valid media. */
#define INVALID_ONLY(type) do { struct type ct; if (size >= sizeof(ct)) { \
    memcpy(&ct, m->data, sizeof(ct)); if ((ct.match_flags & XT_CONNTRACK_STATE) && \
    !(ct.invert_flags & XT_CONNTRACK_STATE) && ct.state_mask == XT_CONNTRACK_STATE_INVALID) return NEVER; } } while (0)
        switch (m->u.user.revision) {
        case 1: INVALID_ONLY(xt_conntrack_mtinfo1); break;
        case 2: INVALID_ONLY(xt_conntrack_mtinfo2); break;
        case 3: INVALID_ONLY(xt_conntrack_mtinfo3); break;
        }
#undef INVALID_ONLY
    }
    return MAYBE;
}

int c300x_firewall_ipv4_port(const unsigned char *table, size_t size, unsigned start,
                            unsigned policy, unsigned proto, unsigned port)
{
    unsigned possible = 0;
    if (!table || start != XT_ALIGN(start) || policy >= size || start > policy) return -1;
    for (size_t pos = start; pos <= policy;) {
        struct ipt_entry e;
        const struct ipt_ip any = {0};
        if (size - pos < sizeof(e)) return -1;
        memcpy(&e, table + pos, sizeof(e));
        if (e.target_offset < sizeof(e) || e.next_offset > size - pos ||
            e.next_offset < e.target_offset + sizeof(struct xt_entry_target)) return -1;
        enum match rule = ALWAYS;
        if (e.ip.proto && (e.ip.proto == proto) == !!(e.ip.invflags & IPT_INV_PROTO)) rule = NEVER;
        /* Traffic from Home Assistant does not arrive on the loopback interface. */
        if (!memcmp(e.ip.iniface, "lo", 3) && e.ip.iniface_mask[0] == 255 &&
            e.ip.iniface_mask[1] == 255 && e.ip.iniface_mask[2] == 255 &&
            !(e.ip.invflags & IPT_INV_VIA_IN)) rule = NEVER;
        e.ip.proto = 0;
        e.ip.invflags &= ~IPT_INV_PROTO;
        if (rule == ALWAYS && memcmp(&e.ip, &any, sizeof(any))) rule = MAYBE;
        for (size_t i = sizeof(e); i < e.target_offset;) {
            if (e.target_offset - i < sizeof(struct xt_entry_match)) return -1;
            const struct xt_entry_match *m = (const void *)(table + pos + i);
            unsigned n = m->u.user.match_size;
            if (n < sizeof(*m) || n > e.target_offset - i || n != XT_ALIGN(n)) return -1;
            enum match ext = extension(m, proto, port);
            if (ext < rule) rule = ext;
            i += n;
        }
        struct xt_entry_target t;
        memcpy(&t, table + pos + e.target_offset, sizeof(t));
        if (t.u.user.target_size < sizeof(t) || t.u.user.target_size > e.next_offset - e.target_offset) return -1;
        unsigned verdict = EITHER;
        if (!t.u.user.name[0] && t.u.user.target_size >= sizeof(struct xt_standard_target)) {
            struct xt_standard_target st;
            memcpy(&st, table + pos + e.target_offset, sizeof(st));
            if (st.verdict == -NF_ACCEPT - 1) verdict = OPEN;
            else if (st.verdict == -NF_DROP - 1) verdict = CLOSED;
            else if (st.verdict >= 0 && (size_t)st.verdict == pos + e.next_offset) rule = NEVER;
        } else if (!memcmp(t.u.user.name, "REJECT", 7)) verdict = CLOSED;
        else if (!memcmp(t.u.user.name, "LOG", 4)) rule = NEVER;
        if (rule != NEVER) possible |= verdict;
        if (rule == ALWAYS || possible == EITHER)
            return possible == OPEN ? 1 : possible == CLOSED ? 0 : -1;
        if (e.next_offset != XT_ALIGN(e.next_offset)) return -1;
        pos += e.next_offset;
    }
    return -1;
}
