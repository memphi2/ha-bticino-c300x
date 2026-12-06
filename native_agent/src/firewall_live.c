#include "firewall_live.h"

#include <errno.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <unistd.h>

/* After netinet/in.h, which keeps linux/in.h from redefining its types. */
#include <linux/netfilter_ipv4/ip_tables.h>
#include <linux/netfilter_ipv6/ip6_tables.h>

/* The vendor filter tables hold about 60 rules, some 16 KiB. */
#define C300X_FIREWALL_LIVE_TABLE_MAX (256U * 1024U)
/* The kernel answers EAGAIN when the table changed between the two reads. */
#define C300X_FIREWALL_LIVE_ATTEMPTS 3
#define C300X_VERDICT_ACCEPT (-NF_ACCEPT - 1)
#define C300X_VERDICT_DROP (-NF_DROP - 1)

struct table_info {
    unsigned int valid_hooks;
    unsigned int hook_entry[NF_INET_NUMHOOKS];
    unsigned int underflow[NF_INET_NUMHOOKS];
    unsigned int size;
};

const char *c300x_input_filter_name(enum c300x_input_filter filter)
{
    switch (filter) {
    case C300X_INPUT_FILTER_OFF:
        return "off";
    case C300X_INPUT_FILTER_ON:
        return "on";
    case C300X_INPUT_FILTER_UNKNOWN:
    default:
        return "unknown";
    }
}

enum c300x_input_filter c300x_firewall_classify_input(
    int family,
    const unsigned char *table,
    size_t table_size,
    unsigned int hook_entry,
    unsigned int underflow
)
{
    size_t entry_size = family == AF_INET6 ? sizeof(struct ip6t_entry) : sizeof(struct ipt_entry);
    size_t target_pos = family == AF_INET6
        ? offsetof(struct ip6t_entry, target_offset)
        : offsetof(struct ipt_entry, target_offset);
    size_t next_pos = family == AF_INET6
        ? offsetof(struct ip6t_entry, next_offset)
        : offsetof(struct ipt_entry, next_offset);
    size_t offset = hook_entry;

    if (table == NULL || (family != AF_INET && family != AF_INET6)
        || hook_entry > underflow || underflow >= table_size) {
        return C300X_INPUT_FILTER_UNKNOWN;
    }
    /* The rules of a built-in chain run from its hook entry to its policy
     * entry at the underflow; every entry ends in exactly one target. */
    for (;;) {
        uint16_t target_offset;
        uint16_t next_offset;
        struct xt_entry_target target;
        int verdict;

        if (table_size - offset < entry_size) {
            return C300X_INPUT_FILTER_UNKNOWN;
        }
        memcpy(&target_offset, table + offset + target_pos, sizeof(target_offset));
        memcpy(&next_offset, table + offset + next_pos, sizeof(next_offset));
        if (target_offset < entry_size || next_offset < target_offset
            || (size_t)(next_offset - target_offset) < sizeof(target)
            || next_offset > table_size - offset) {
            return C300X_INPUT_FILTER_UNKNOWN;
        }
        memcpy(&target, table + offset + target_offset, sizeof(target));
        if (target.u.user.target_size < sizeof(target)
            || target.u.user.target_size > next_offset - target_offset
            || memchr(target.u.user.name, '\0', sizeof(target.u.user.name)) == NULL) {
            return C300X_INPUT_FILTER_UNKNOWN;
        }
        if (target.u.user.name[0] != '\0') {
            /* REJECT, LOG, MARK ...: the policy is always a plain verdict,
             * and a named target in a rule is not known to let traffic in. */
            return offset == underflow ? C300X_INPUT_FILTER_UNKNOWN : C300X_INPUT_FILTER_ON;
        }
        if (target.u.user.target_size < sizeof(struct xt_standard_target)) {
            return C300X_INPUT_FILTER_UNKNOWN;
        }
        memcpy(
            &verdict,
            table + offset + target_offset + offsetof(struct xt_standard_target, verdict),
            sizeof(verdict)
        );
        if (offset == underflow) {
            if (verdict == C300X_VERDICT_ACCEPT) {
                return C300X_INPUT_FILTER_OFF;
            }
            return verdict == C300X_VERDICT_DROP ? C300X_INPUT_FILTER_ON : C300X_INPUT_FILTER_UNKNOWN;
        }
        /* RETURN in a built-in chain hands the packet to the policy, and a
         * rule without a target (a counter) jumps to the next entry: libiptc
         * stores that entry's offset as the verdict. Every other verdict
         * drops, queues or jumps to a chain of its own. */
        if (verdict != C300X_VERDICT_ACCEPT && verdict != XT_RETURN
            && (verdict < 0 || (size_t)verdict != offset + next_offset)) {
            return C300X_INPUT_FILTER_ON;
        }
        offset += next_offset;
        if (offset > underflow) {
            return C300X_INPUT_FILTER_UNKNOWN;
        }
    }
}

_Static_assert(
    sizeof(struct ipt_getinfo) == sizeof(struct ip6t_getinfo),
    "IPT_SO_GET_INFO and IP6T_SO_GET_INFO share one layout"
);

static int read_table_info(int fd, int family, const char *name, struct table_info *out)
{
    struct ipt_getinfo info;
    socklen_t len = sizeof(info);

    memset(&info, 0, sizeof(info));
    memcpy(info.name, name, strlen(name) + 1);
    if (getsockopt(
            fd,
            family == AF_INET6 ? IPPROTO_IPV6 : IPPROTO_IP,
            family == AF_INET6 ? IP6T_SO_GET_INFO : IPT_SO_GET_INFO,
            &info,
            &len
        ) != 0) {
        return 0;
    }
    out->valid_hooks = info.valid_hooks;
    memcpy(out->hook_entry, info.hook_entry, sizeof(out->hook_entry));
    memcpy(out->underflow, info.underflow, sizeof(out->underflow));
    out->size = info.size;
    return 1;
}

/* Returns the entries (after *start bytes of header), or NULL with errno. */
static unsigned char *read_table_entries(int fd, int family, const char *name, unsigned int size, size_t *start)
{
    size_t header = family == AF_INET6 ? sizeof(struct ip6t_get_entries) : sizeof(struct ipt_get_entries);
    unsigned char *buffer = calloc(1, header + size);
    socklen_t len = (socklen_t)(header + size);
    int saved;

    if (buffer == NULL) {
        errno = ENOMEM;
        return NULL;
    }
    if (family == AF_INET6) {
        struct ip6t_get_entries *entries = (struct ip6t_get_entries *)(void *)buffer;

        memcpy(entries->name, name, strlen(name) + 1);
        entries->size = size;
        *start = offsetof(struct ip6t_get_entries, entrytable);
        if (getsockopt(fd, IPPROTO_IPV6, IP6T_SO_GET_ENTRIES, buffer, &len) == 0) {
            return buffer;
        }
    } else {
        struct ipt_get_entries *entries = (struct ipt_get_entries *)(void *)buffer;

        memcpy(entries->name, name, strlen(name) + 1);
        entries->size = size;
        *start = offsetof(struct ipt_get_entries, entrytable);
        if (getsockopt(fd, IPPROTO_IP, IPT_SO_GET_ENTRIES, buffer, &len) == 0) {
            return buffer;
        }
    }
    saved = errno;
    free(buffer);
    errno = saved;
    return NULL;
}

/* The built-in chains of one table in `hooks`: OFF when the table does not
 * exist or each of these chains it has accepts everything (policy ACCEPT,
 * only ACCEPT, RETURN and counting rules); ON as soon as one may drop,
 * reject, mark or jump; UNKNOWN when the table cannot be read. */
static enum c300x_input_filter table_chains(int fd, int family, const char *name, unsigned int hooks,
                                           struct c300x_media_ports *ports)
{
    /* The chains filter always has; raw and mangle have theirs too. */
    unsigned int required = strcmp(name, "filter") == 0 ? hooks : 0;

    for (int attempt = 0; attempt < C300X_FIREWALL_LIVE_ATTEMPTS; attempt++) {
        enum c300x_input_filter result = C300X_INPUT_FILTER_OFF;
        struct table_info info;
        unsigned char *buffer;
        size_t start = 0;

        if (!read_table_info(fd, family, name, &info)) {
            /* ENOPROTOOPT: no iptables for this family in the kernel;
             * ENOENT: no such table. Nothing filters there then: the
             * station kernels have no nftables. Any other error says
             * nothing. */
            if (errno != ENOPROTOOPT && errno != ENOENT) return C300X_INPUT_FILTER_UNKNOWN;
            if (ports != NULL) ports->api_ok = ports->rtsp_ok = ports->udp_ok = 1;
            return C300X_INPUT_FILTER_OFF;
        }
        if ((info.valid_hooks & required) != required || info.size == 0
            || info.size > C300X_FIREWALL_LIVE_TABLE_MAX) {
            return C300X_INPUT_FILTER_UNKNOWN;
        }
        buffer = read_table_entries(fd, family, name, info.size, &start);
        if (buffer == NULL) {
            if (errno == EAGAIN) {
                continue;
            }
            return C300X_INPUT_FILTER_UNKNOWN;
        }
        for (unsigned int hook = 0; hook < NF_INET_NUMHOOKS && result == C300X_INPUT_FILTER_OFF; hook++) {
            if ((hooks & (1U << hook)) != 0 && (info.valid_hooks & (1U << hook)) != 0) {
                if (ports != NULL) {
                    unsigned first = info.hook_entry[hook], last = info.underflow[hook];
                    ports->api_ok = c300x_firewall_ipv4_port(buffer + start, info.size, first, last, IPPROTO_TCP, ports->api);
                    ports->rtsp_ok = c300x_firewall_ipv4_port(buffer + start, info.size, first, last, IPPROTO_TCP, ports->rtsp);
                    ports->udp_ok = c300x_firewall_ipv4_port(buffer + start, info.size, first, last, IPPROTO_UDP, ports->rtp);
                }
                result = c300x_firewall_classify_input(
                    family, buffer + start, info.size, info.hook_entry[hook], info.underflow[hook]
                );
            }
        }
        free(buffer);
        return result;
    }
    return C300X_INPUT_FILTER_UNKNOWN;
}

static enum c300x_input_filter live_input(int family, struct c300x_media_ports *ports)
{
    /* Chains the media traffic passes through, besides filter INPUT: the
     * replies leave through OUTPUT, and raw and mangle see both ways.
     * Anything there that is not plain ACCEPT is not judged. */
    static const struct {
        const char *name;
        unsigned int hooks;
    } others[] = {
        {"filter", 1U << NF_INET_LOCAL_OUT},
        {"raw", (1U << NF_INET_PRE_ROUTING) | (1U << NF_INET_LOCAL_OUT)},
        {"mangle", (1U << NF_INET_PRE_ROUTING) | (1U << NF_INET_LOCAL_IN) | (1U << NF_INET_LOCAL_OUT)
            | (1U << NF_INET_POST_ROUTING)},
    };
    enum c300x_input_filter result;
    int fd;

    if (family != AF_INET && family != AF_INET6) {
        return C300X_INPUT_FILTER_UNKNOWN;
    }
    /* The same read-only queries iptables -S makes; they need root. */
    fd = socket(family, SOCK_RAW | SOCK_CLOEXEC, IPPROTO_RAW);
    if (fd < 0) {
        return C300X_INPUT_FILTER_UNKNOWN;
    }
    result = table_chains(fd, family, "filter", 1U << NF_INET_LOCAL_IN, ports);
    for (size_t i = 0; i < sizeof(others) / sizeof(others[0]) && (result == C300X_INPUT_FILTER_OFF || ports); i++) {
        if (table_chains(fd, family, others[i].name, others[i].hooks, NULL) != C300X_INPUT_FILTER_OFF) {
            if (ports != NULL) ports->api_ok = ports->rtsp_ok = ports->udp_ok = -1;
            result = C300X_INPUT_FILTER_UNKNOWN;
            break;
        }
    }
    close(fd);
    return result;
}

enum c300x_input_filter c300x_firewall_live_input(int family)
{
    return live_input(family, NULL);
}

enum c300x_input_filter c300x_firewall_live_media(struct c300x_media_ports *ports)
{
    ports->api_ok = ports->rtsp_ok = ports->udp_ok = -1;
    return live_input(AF_INET, ports);
}
