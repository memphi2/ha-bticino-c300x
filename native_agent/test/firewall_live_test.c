/* The live filter check against a fake kernel: socket() and getsockopt()
 * are wrapped and answer IPT_SO_GET_INFO / IPT_SO_GET_ENTRIES (and the
 * IPv6 pair) with filter tables laid out as the kernel copies them out,
 * built from the same uapi structs. Prints "case=state" per case. */
#include <errno.h>
#include <fcntl.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <unistd.h>

#include <linux/netfilter_ipv4/ip_tables.h>
#include <linux/netfilter_ipv6/ip6_tables.h>
#include <linux/netfilter/xt_tcpudp.h>
#include <linux/netfilter/xt_conntrack.h>

#include "../src/firewall_live.h"

#define TABLE_MAX 16384

struct fake_table {
    unsigned char data[TABLE_MAX];
    unsigned int size;
    unsigned int valid_hooks;
    unsigned int hook_entry[NF_INET_NUMHOOKS];
    unsigned int underflow[NF_INET_NUMHOOKS];
    unsigned int entries;
};

static struct fake_table g_table;
/* raw and mangle; the filter table is g_table. */
static struct {
    const char *name;
    int present;
    int info_errno;
    int entries_errno;
    struct fake_table table;
} g_others[] = {{"raw", 0, 0, 0, {{0}, 0, 0, {0}, {0}, 0}}, {"mangle", 0, 0, 0, {{0}, 0, 0, {0}, {0}, 0}}};
static int g_family;
static int g_socket_errno;
static int g_info_errno;
static int g_entries_errno;
static int g_eagain_left;
static unsigned int g_reported_size;
static int g_last_fd = -1;
static int g_bad_call;

int __real_socket(int domain, int type, int protocol);
int __real_getsockopt(int fd, int level, int optname, void *optval, socklen_t *optlen);

int __wrap_socket(int domain, int type, int protocol)
{
    if (domain != g_family || (type & SOCK_RAW) != SOCK_RAW || (type & SOCK_CLOEXEC) == 0
        || protocol != IPPROTO_RAW) {
        g_bad_call = 1;
    }
    if (g_socket_errno != 0) {
        errno = g_socket_errno;
        return -1;
    }
    g_last_fd = open("/dev/null", O_RDONLY | O_CLOEXEC);
    return g_last_fd;
}

int __wrap_getsockopt(int fd, int level, int optname, void *optval, socklen_t *optlen)
{
    int v6 = g_family == AF_INET6;
    size_t entries_header = v6 ? sizeof(struct ip6t_get_entries) : sizeof(struct ipt_get_entries);
    size_t entries_start = v6
        ? offsetof(struct ip6t_get_entries, entrytable)
        : offsetof(struct ipt_get_entries, entrytable);

    if (fd != g_last_fd || level != (v6 ? IPPROTO_IPV6 : IPPROTO_IP)) {
        g_bad_call = 1;
        errno = EINVAL;
        return -1;
    }
    if (optname == (v6 ? IP6T_SO_GET_INFO : IPT_SO_GET_INFO)) {
        struct ipt_getinfo info;

        /* Same layout for both families. */
        if (*optlen != sizeof(info) || sizeof(struct ip6t_getinfo) != sizeof(info)) {
            g_bad_call = 1;
            errno = EINVAL;
            return -1;
        }
        memcpy(&info, optval, sizeof(info));
        for (size_t i = 0; i < sizeof(g_others) / sizeof(g_others[0]); i++) {
            if (strcmp(info.name, g_others[i].name) == 0) {
                const struct fake_table *other = &g_others[i].table;

                if (!g_others[i].present || g_others[i].info_errno != 0) {
                    errno = g_others[i].present ? g_others[i].info_errno : ENOENT;
                    return -1;
                }
                info.valid_hooks = other->valid_hooks;
                memcpy(info.hook_entry, other->hook_entry, sizeof(info.hook_entry));
                memcpy(info.underflow, other->underflow, sizeof(info.underflow));
                info.num_entries = other->entries;
                info.size = other->size;
                memcpy(optval, &info, sizeof(info));
                return 0;
            }
        }
        if (strcmp(info.name, "filter") != 0) {
            g_bad_call = 1;
            errno = ENOENT;
            return -1;
        }
        if (g_info_errno != 0) {
            errno = g_info_errno;
            return -1;
        }
        info.valid_hooks = g_table.valid_hooks;
        memcpy(info.hook_entry, g_table.hook_entry, sizeof(info.hook_entry));
        memcpy(info.underflow, g_table.underflow, sizeof(info.underflow));
        info.num_entries = g_table.entries;
        info.size = g_reported_size;
        memcpy(optval, &info, sizeof(info));
        return 0;
    }
    if (optname == (v6 ? IP6T_SO_GET_ENTRIES : IPT_SO_GET_ENTRIES)) {
        struct ipt_get_entries get;

        if (g_entries_errno != 0) {
            errno = g_entries_errno;
            return -1;
        }
        memcpy(&get, optval, sizeof(get.name) + sizeof(get.size));
        /* The reader keeps its own cap and never asks for more. */
        if (get.size > 256U * 1024U) {
            g_bad_call = 1;
        }
        for (size_t i = 0; i < sizeof(g_others) / sizeof(g_others[0]); i++) {
            if (strcmp(get.name, g_others[i].name) == 0) {
                if (!g_others[i].present || *optlen != entries_header + get.size
                    || get.size != g_others[i].table.size) {
                    g_bad_call = 1;
                    errno = EINVAL;
                    return -1;
                }
                if (g_others[i].entries_errno != 0) {
                    errno = g_others[i].entries_errno;
                    return -1;
                }
                memcpy((unsigned char *)optval + entries_start, g_others[i].table.data, get.size);
                return 0;
            }
        }
        /* The kernel's own checks. */
        if (*optlen != entries_header + get.size || strcmp(get.name, "filter") != 0) {
            g_bad_call = 1;
            errno = EINVAL;
            return -1;
        }
        if (g_eagain_left > 0 || get.size != g_table.size) {
            g_eagain_left--;
            errno = EAGAIN;
            return -1;
        }
        memcpy((unsigned char *)optval + entries_start, g_table.data, g_table.size);
        return 0;
    }
    g_bad_call = 1;
    errno = ENOPROTOOPT;
    return -1;
}

static size_t entry_head(void)
{
    return g_family == AF_INET6 ? XT_ALIGN(sizeof(struct ip6t_entry)) : XT_ALIGN(sizeof(struct ipt_entry));
}

/* One entry: optional tcp dport match, then the target. */
static unsigned int add_entry(const char *target, int verdict, int dport, int target_extra)
{
    unsigned char *entry = g_table.data + g_table.size;
    size_t offset = entry_head();
    size_t target_size;
    struct xt_entry_target header;
    unsigned int at = g_table.size;
    uint16_t target_offset;
    uint16_t next_offset;

    if (dport == -1) {
        struct xt_entry_match match = {0};
        struct xt_conntrack_mtinfo3 ct = {.match_flags = XT_CONNTRACK_STATE, .state_mask = XT_CONNTRACK_STATE_INVALID};
        match.u.user.match_size = XT_ALIGN(sizeof(match) + sizeof(ct));
        strcpy(match.u.user.name, "conntrack");
        match.u.user.revision = 3;
        const size_t match_len = sizeof(match);
        memcpy(entry + offset, &match, match_len);
        memcpy(entry + offset + match_len, &ct, sizeof(ct));
        offset += match.u.user.match_size;
    } else if (dport > 0) {
        struct xt_entry_match match;
        struct xt_tcp tcp;
        size_t match_size = XT_ALIGN(sizeof(match) + sizeof(tcp));

        memset(&match, 0, sizeof(match));
        memset(&tcp, 0, sizeof(tcp));
        match.u.user.match_size = (uint16_t)match_size;
        strcpy(match.u.user.name, "tcp");
        tcp.spts[1] = 0xFFFF;
        tcp.dpts[0] = tcp.dpts[1] = (uint16_t)dport;
        memcpy(entry + offset, &match, sizeof(match));
        memcpy(entry + offset + sizeof(match), &tcp, sizeof(tcp));
        offset += match_size;
    }
    target_size = target[0] == '\0'
        ? XT_ALIGN(sizeof(struct xt_standard_target))
        : XT_ALIGN(sizeof(header) + (size_t)target_extra);
    memset(&header, 0, sizeof(header));
    header.u.user.target_size = (uint16_t)target_size;
    strcpy(header.u.user.name, target);
    memcpy(entry + offset, &header, sizeof(header));
    if (target[0] == '\0') {
        memcpy(entry + offset + offsetof(struct xt_standard_target, verdict), &verdict, sizeof(verdict));
    }
    target_offset = (uint16_t)offset;
    next_offset = (uint16_t)(offset + target_size);
    if (g_family == AF_INET6) {
        memcpy(entry + offsetof(struct ip6t_entry, target_offset), &target_offset, sizeof(target_offset));
        memcpy(entry + offsetof(struct ip6t_entry, next_offset), &next_offset, sizeof(next_offset));
    } else {
        memcpy(entry + offsetof(struct ipt_entry, target_offset), &target_offset, sizeof(target_offset));
        memcpy(entry + offsetof(struct ipt_entry, next_offset), &next_offset, sizeof(next_offset));
    }
    g_table.size += next_offset;
    g_table.entries++;
    return at;
}

/* Sets an entry's standard verdict to the offset of the entry after it,
 * plus extra. */
static void set_verdict(unsigned int at, int extra)
{
    uint16_t target_offset;
    uint16_t next_offset;
    int verdict;

    memcpy(&target_offset, g_table.data + at + (g_family == AF_INET6
        ? offsetof(struct ip6t_entry, target_offset)
        : offsetof(struct ipt_entry, target_offset)), sizeof(target_offset));
    memcpy(&next_offset, g_table.data + at + (g_family == AF_INET6
        ? offsetof(struct ip6t_entry, next_offset)
        : offsetof(struct ipt_entry, next_offset)), sizeof(next_offset));
    verdict = (int)(at + next_offset) + extra;
    memcpy(g_table.data + at + target_offset + offsetof(struct xt_standard_target, verdict),
           &verdict, sizeof(verdict));
}

#define ACCEPT (-NF_ACCEPT - 1)
#define DROP (-NF_DROP - 1)

static void port_rule(int verdict, unsigned proto, int port)
{
    unsigned at = add_entry("", verdict, port, 0);
    struct ipt_entry *e = (void *)(g_table.data + at);
    e->ip.proto = proto;
    if (proto == IPPROTO_UDP) {
        struct xt_entry_match *m = (void *)e->elems;
        struct xt_udp u = {.spts = {0, 65535}, .dpts = {port, port}};
        strcpy(m->u.user.name, "udp");
        memcpy(m->data, &u, sizeof(u));
    }
}

static void begin_table(int family)
{
    memset(&g_table, 0, sizeof(g_table));
    g_family = family;
    g_socket_errno = 0;
    g_info_errno = 0;
    g_entries_errno = 0;
    g_eagain_left = 0;
    g_table.valid_hooks = (1U << NF_INET_LOCAL_IN) | (1U << NF_INET_FORWARD) | (1U << NF_INET_LOCAL_OUT);
    g_table.hook_entry[NF_INET_LOCAL_IN] = 0;
    for (size_t i = 0; i < sizeof(g_others) / sizeof(g_others[0]); i++) {
        g_others[i].present = 0;
        g_others[i].info_errno = 0;
        g_others[i].entries_errno = 0;
    }
}

/* INPUT policy, FORWARD DROP, OUTPUT ACCEPT and the closing ERROR entry,
 * as iptables-restore leaves the vendor table. */
static void end_table(int input_policy)
{
    g_table.underflow[NF_INET_LOCAL_IN] = add_entry("", input_policy, 0, 0);
    g_table.hook_entry[NF_INET_FORWARD] = g_table.underflow[NF_INET_FORWARD] = add_entry("", DROP, 0, 0);
    g_table.hook_entry[NF_INET_LOCAL_OUT] = g_table.underflow[NF_INET_LOCAL_OUT] = add_entry("", ACCEPT, 0, 0);
    (void)add_entry("ERROR", 0, 0, XT_FUNCTION_MAXNAMELEN);
    g_reported_size = g_table.size;
}

/* The same with one OUTPUT rule (target or standard verdict) and policy. */
static void end_table_output(int input_policy, const char *rule, int rule_verdict, int output_policy)
{
    g_table.underflow[NF_INET_LOCAL_IN] = add_entry("", input_policy, 0, 0);
    g_table.hook_entry[NF_INET_FORWARD] = g_table.underflow[NF_INET_FORWARD] = add_entry("", DROP, 0, 0);
    g_table.hook_entry[NF_INET_LOCAL_OUT] = add_entry(rule, rule_verdict, 0, rule[0] != '\0' ? 8 : 0);
    g_table.underflow[NF_INET_LOCAL_OUT] = add_entry("", output_policy, 0, 0);
    (void)add_entry("ERROR", 0, 0, XT_FUNCTION_MAXNAMELEN);
    g_reported_size = g_table.size;
}

/* Builds raw (0) or mangle (1) with every hook in `hooks`: an optional
 * rule (target name, or standard verdict when rule is "") on `rule_hook`,
 * then each chain's policy. The filter table stays as built. */
static void other_table(size_t which, unsigned int hooks, int policy, unsigned int rule_hook, const char *rule, int verdict)
{
    struct fake_table filter = g_table;

    memset(&g_table, 0, sizeof(g_table));
    g_table.valid_hooks = hooks;
    for (unsigned int hook = 0; hook < NF_INET_NUMHOOKS; hook++) {
        if ((hooks & (1U << hook)) == 0) {
            continue;
        }
        g_table.hook_entry[hook] = g_table.size;
        if (rule != NULL && hook == rule_hook) {
            (void)add_entry(rule, verdict, 0, rule[0] != '\0' ? 8 : 0);
        }
        g_table.underflow[hook] = add_entry("", policy, 0, 0);
    }
    (void)add_entry("ERROR", 0, 0, XT_FUNCTION_MAXNAMELEN);
    g_others[which].table = g_table;
    g_others[which].present = 1;
    g_table = filter;
}

#define RAW_HOOKS ((1U << NF_INET_PRE_ROUTING) | (1U << NF_INET_LOCAL_OUT))
#define MANGLE_HOOKS ((1U << NF_INET_NUMHOOKS) - 1U)

static unsigned char *first_target(uint16_t *target_offset)
{
    memcpy(target_offset, g_table.data + (g_family == AF_INET6
        ? offsetof(struct ip6t_entry, target_offset)
        : offsetof(struct ipt_entry, target_offset)), sizeof(*target_offset));
    return g_table.data + *target_offset;
}

static int fd_closed(void)
{
    return g_last_fd < 0 || (fcntl(g_last_fd, F_GETFD) == -1 && errno == EBADF);
}

static void run(const char *name)
{
    enum c300x_input_filter result = c300x_firewall_live_input(g_family);

    printf("%s=%s%s%s\n", name, c300x_input_filter_name(result),
           fd_closed() ? "" : ",fd_leak", g_bad_call ? ",bad_call" : "");
    g_last_fd = -1;
    g_bad_call = 0;
}

static void vendor_rules(void)
{
    static const int ports[] = {22, 5061, 20000, 40005, 49152};

    (void)add_entry("", ACCEPT, 0, 0);
    (void)add_entry("", DROP, 0, 0);
    for (size_t i = 0; i < sizeof(ports) / sizeof(ports[0]); i++) {
        (void)add_entry("", ACCEPT, ports[i], 0);
    }
}

int main(void)
{
    int families[] = {AF_INET, AF_INET6};

    for (size_t i = 0; i < 2; i++) {
        const char *prefix = families[i] == AF_INET6 ? "v6_" : "v4_";
        char name[64];

#define CASE(label) (snprintf(name, sizeof(name), "%s%s", prefix, label), name)
        begin_table(families[i]);
        end_table(ACCEPT);
        run(CASE("firewall_off"));

        begin_table(families[i]);
        (void)add_entry("", ACCEPT, 8080, 0);
        (void)add_entry("", ACCEPT, 6554, 0);
        (void)add_entry("", XT_RETURN, 0, 0);
        end_table(ACCEPT);
        run(CASE("accept_rules_only"));

        begin_table(families[i]);
        vendor_rules();
        end_table(DROP);
        run(CASE("vendor_filter"));

        begin_table(families[i]);
        (void)add_entry("", ACCEPT, 22, 0);
        end_table(DROP);
        run(CASE("drop_policy_only"));

        begin_table(families[i]);
        vendor_rules();
        end_table(ACCEPT);
        run(CASE("accept_policy_drop_rule"));

        begin_table(families[i]);
        (void)add_entry("REJECT", 0, 21, (int)sizeof(int));
        end_table(ACCEPT);
        run(CASE("accept_policy_reject_rule"));

        begin_table(families[i]);
        (void)add_entry("", 0, 0, 0);
        end_table(ACCEPT);
        run(CASE("accept_policy_jump"));

        /* -A INPUT -p tcp --dport 22 (no -j): libiptc's verdict is the
         * offset of the next entry. */
        begin_table(families[i]);
        set_verdict(add_entry("", 0, 22, 0), 0);
        end_table(ACCEPT);
        run(CASE("counter_rule_accept_policy"));

        begin_table(families[i]);
        set_verdict(add_entry("", 0, 22, 0), 0);
        end_table(DROP);
        run(CASE("counter_rule_drop_policy"));

        /* A jump past the next entry is a real jump. */
        begin_table(families[i]);
        set_verdict(add_entry("", 0, 22, 0), 8);
        (void)add_entry("", ACCEPT, 0, 0);
        end_table(ACCEPT);
        run(CASE("jump_past_next_entry"));

        begin_table(families[i]);
        g_info_errno = ENOENT;
        run(CASE("no_filter_table"));

        begin_table(families[i]);
        g_info_errno = ENOPROTOOPT;
        run(CASE("no_iptables_in_kernel"));

        begin_table(families[i]);
        g_socket_errno = EPERM;
        run(CASE("no_raw_socket"));

        begin_table(families[i]);
        g_info_errno = EPERM;
        run(CASE("info_refused"));

        begin_table(families[i]);
        end_table(ACCEPT);
        g_entries_errno = EFAULT;
        run(CASE("entries_refused"));

        begin_table(families[i]);
        end_table(ACCEPT);
        g_eagain_left = 1;
        run(CASE("table_changed_once"));

        begin_table(families[i]);
        end_table(ACCEPT);
        g_eagain_left = 100;
        run(CASE("table_keeps_changing"));

        begin_table(families[i]);
        end_table(ACCEPT);
        g_reported_size = 300U * 1024U;
        run(CASE("table_too_large"));

        begin_table(families[i]);
        end_table(ACCEPT);
        g_table.valid_hooks &= ~(1U << NF_INET_LOCAL_IN);
        run(CASE("no_input_hook"));

        begin_table(families[i]);
        (void)add_entry("", ACCEPT, 0, 0);
        end_table(ACCEPT);
        memset(g_table.data + (families[i] == AF_INET6
            ? offsetof(struct ip6t_entry, next_offset)
            : offsetof(struct ipt_entry, next_offset)), 0, sizeof(uint16_t));
        run(CASE("zero_next_offset"));

        begin_table(families[i]);
        (void)add_entry("", ACCEPT, 0, 0);
        end_table(ACCEPT);
        g_table.underflow[NF_INET_LOCAL_IN] += 8;
        run(CASE("underflow_between_entries"));

        /* Each malformed table below reads as "on" if its one guard is
         * missing: the bytes behind it hold a DROP or a named target. */
        begin_table(families[i]);
        (void)add_entry("", DROP, 0, 0);
        end_table(ACCEPT);
        {
            uint16_t at;
            uint16_t moved = 8;
            unsigned char *target = first_target(&at);

            memmove(g_table.data + moved, target, XT_ALIGN(sizeof(struct xt_standard_target)));
            memcpy(g_table.data + (families[i] == AF_INET6
                ? offsetof(struct ip6t_entry, target_offset)
                : offsetof(struct ipt_entry, target_offset)), &moved, sizeof(moved));
        }
        run(CASE("target_inside_entry_header"));

        begin_table(families[i]);
        (void)add_entry("", DROP, 0, 0);
        end_table(ACCEPT);
        {
            uint16_t at;
            uint16_t size = (uint16_t)sizeof(struct xt_entry_target);
            unsigned char *target = first_target(&at);

            memcpy(target + offsetof(struct xt_entry_target, u.user.target_size), &size, sizeof(size));
        }
        run(CASE("short_standard_target"));

        begin_table(families[i]);
        (void)add_entry("REJECT", 0, 0, (int)sizeof(int));
        end_table(ACCEPT);
        {
            uint16_t at;
            unsigned char *target = first_target(&at);

            memset(target + offsetof(struct xt_entry_target, u.user.name), 'A',
                   sizeof(((struct xt_entry_target *)0)->u.user.name));
        }
        run(CASE("unterminated_target_name"));

        begin_table(families[i]);
        end_table(ACCEPT);
        g_table.hook_entry[NF_INET_LOCAL_IN] = g_table.hook_entry[NF_INET_FORWARD];
        run(CASE("hook_after_underflow"));

        /* The INPUT policy ACCEPT is the first entry: each table below reads
         * "off" if its one bounds check is missing. */
        begin_table(families[i]);
        end_table(ACCEPT);
        {
            uint16_t beyond = 0xFFF8;

            memcpy(g_table.data + (families[i] == AF_INET6
                ? offsetof(struct ip6t_entry, next_offset)
                : offsetof(struct ipt_entry, next_offset)), &beyond, sizeof(beyond));
        }
        run(CASE("next_offset_beyond_table"));

        begin_table(families[i]);
        end_table(ACCEPT);
        {
            uint16_t at;
            uint16_t size = 200;
            unsigned char *target = first_target(&at);

            memcpy(target + offsetof(struct xt_entry_target, u.user.target_size), &size, sizeof(size));
        }
        run(CASE("target_size_beyond_entry"));

        /* A named target smaller than its own header: reads "on" without
         * the header size check, which the standard-target size check
         * does not cover on this path. */
        begin_table(families[i]);
        (void)add_entry("REJECT", 0, 0, (int)sizeof(int));
        end_table(ACCEPT);
        {
            uint16_t at;
            uint16_t size = 8;
            unsigned char *target = first_target(&at);

            memcpy(target + offsetof(struct xt_entry_target, u.user.target_size), &size, sizeof(size));
        }
        run(CASE("named_target_below_header_size"));

        begin_table(families[i]);
        g_table.underflow[NF_INET_LOCAL_IN] = add_entry("LOG", 0, 0, 8);
        g_reported_size = g_table.size;
        run(CASE("named_policy"));

        /* The replies leave through filter OUTPUT. */
        begin_table(families[i]);
        end_table_output(ACCEPT, "", ACCEPT, DROP);
        run(CASE("output_drop_policy"));

        begin_table(families[i]);
        end_table_output(ACCEPT, "", DROP, ACCEPT);
        run(CASE("output_drop_rule"));

        begin_table(families[i]);
        end_table_output(ACCEPT, "REJECT", 0, ACCEPT);
        run(CASE("output_reject_rule"));

        begin_table(families[i]);
        end_table_output(ACCEPT, "", ACCEPT, ACCEPT);
        run(CASE("output_accept_rule"));

        /* raw and mangle see the traffic before and after filter. */
        begin_table(families[i]);
        end_table(ACCEPT);
        other_table(0, RAW_HOOKS, ACCEPT, 0, NULL, 0);
        other_table(1, MANGLE_HOOKS, ACCEPT, 0, NULL, 0);
        run(CASE("raw_mangle_accept"));

        begin_table(families[i]);
        end_table(ACCEPT);
        other_table(0, RAW_HOOKS, ACCEPT, NF_INET_PRE_ROUTING, "", DROP);
        run(CASE("raw_drop_rule"));

        begin_table(families[i]);
        end_table(ACCEPT);
        other_table(0, RAW_HOOKS, DROP, 0, NULL, 0);
        run(CASE("raw_drop_policy"));

        begin_table(families[i]);
        end_table(ACCEPT);
        other_table(1, MANGLE_HOOKS, ACCEPT, NF_INET_LOCAL_OUT, "", DROP);
        run(CASE("mangle_output_drop"));

        begin_table(families[i]);
        end_table(ACCEPT);
        other_table(1, MANGLE_HOOKS, ACCEPT, NF_INET_POST_ROUTING, "MARK", 0);
        run(CASE("mangle_mark_rule"));

        /* Forwarded traffic is not the station's own. */
        begin_table(families[i]);
        end_table(ACCEPT);
        other_table(1, MANGLE_HOOKS, ACCEPT, NF_INET_FORWARD, "", DROP);
        run(CASE("mangle_forward_drop"));

        begin_table(families[i]);
        end_table(ACCEPT);
        other_table(1, MANGLE_HOOKS, ACCEPT, 0, NULL, 0);
        g_others[1].info_errno = EPERM;
        run(CASE("mangle_info_refused"));

        begin_table(families[i]);
        end_table(ACCEPT);
        other_table(0, RAW_HOOKS, ACCEPT, 0, NULL, 0);
        g_others[0].entries_errno = EFAULT;
        run(CASE("raw_entries_refused"));

        /* filter INPUT decides first. */
        begin_table(families[i]);
        vendor_rules();
        end_table(DROP);
        other_table(0, RAW_HOOKS, DROP, 0, NULL, 0);
        run(CASE("input_on_raw_drop"));

        /* No filter table, but raw drops. */
        begin_table(families[i]);
        g_info_errno = ENOENT;
        other_table(0, RAW_HOOKS, ACCEPT, NF_INET_PRE_ROUTING, "", DROP);
        run(CASE("no_filter_table_raw_drop"));
#undef CASE
    }
    for (int scenario = 0; scenario < 4; scenario++) {
        struct c300x_media_ports p = {.api = 8091, .rtsp = 6554, .rtp = 40004};
        begin_table(AF_INET);
        add_entry("", DROP, -1, 0); /* As a stock station has it: INVALID-only DROP */
        port_rule(DROP, IPPROTO_TCP, 21);
        if (scenario == 1) port_rule(DROP, IPPROTO_UDP, 40004);
        if (scenario == 2) port_rule(DROP, IPPROTO_TCP, 6554);
        if (scenario == 3) add_entry("custom", 0, 0, 0);
        port_rule(ACCEPT, IPPROTO_TCP, 8091);
        port_rule(ACCEPT, IPPROTO_TCP, 6554);
        port_rule(ACCEPT, IPPROTO_UDP, 40004);
        end_table(DROP);
        c300x_firewall_live_media(&p);
        printf("media_%d=%d,%d,%d\n", scenario, p.api_ok, p.rtsp_ok, p.udp_ok);
    }
    {
        unsigned char tiny[8] = {0};

        printf("classify_short_table=%s\n", c300x_input_filter_name(
            c300x_firewall_classify_input(AF_INET, tiny, sizeof(tiny), 0, 0)));
        printf("classify_underflow_outside=%s\n", c300x_input_filter_name(
            c300x_firewall_classify_input(AF_INET, tiny, sizeof(tiny), 0, 8)));
        printf("classify_bad_family=%s\n", c300x_input_filter_name(
            c300x_firewall_classify_input(AF_UNIX, tiny, sizeof(tiny), 0, 0)));
    }
    return 0;
}
