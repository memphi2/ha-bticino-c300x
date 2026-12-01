#include "wifi_nl80211.h"

#include <errno.h>
#include <linux/genetlink.h>
#include <linux/netlink.h>
#include <linux/nl80211.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

/* The kernel sizes dump parts to the reader's buffer, at most 8 KiB with 4 KiB pages. */
#define WIFI_NL_BUFFER_LEN 16384
#define WIFI_NL_MAX_READS 32

struct wifi_nl {
    int fd;
    uint16_t family;
    uint32_t seq;
    unsigned char *buffer;
};

struct wifi_request {
    struct nlmsghdr header;
    struct genlmsghdr genl;
    unsigned char attrs[48];
};

typedef void (*wifi_message_fn)(void *ctx, const unsigned char *attrs, size_t len);
typedef void (*wifi_attr_fn)(void *ctx, uint16_t type, const unsigned char *data, size_t len);

static void each_attr(const unsigned char *data, size_t len, wifi_attr_fn fn, void *ctx)
{
    while (len >= NLA_HDRLEN) {
        struct nlattr attr;
        memcpy(&attr, data, sizeof(attr));
        if (attr.nla_len < NLA_HDRLEN || attr.nla_len > len) return;
        fn(ctx, attr.nla_type & NLA_TYPE_MASK, data + NLA_HDRLEN, attr.nla_len - NLA_HDRLEN);
        size_t step = NLA_ALIGN(attr.nla_len);
        if (step >= len) return;
        data += step;
        len -= step;
    }
}

static int attr_u32(const unsigned char *data, size_t len, uint32_t *value)
{
    if (len < sizeof(*value)) return 0;
    memcpy(value, data, sizeof(*value));
    return 1;
}

static int request_init(struct wifi_request *request, uint16_t type, uint8_t command)
{
    memset(request, 0, sizeof(*request));
    request->header.nlmsg_len = NLMSG_LENGTH(GENL_HDRLEN);
    request->header.nlmsg_type = type;
    request->genl.cmd = command;
    request->genl.version = 1;
    return 1;
}

static int request_attr(struct wifi_request *request, uint16_t type, const void *data, uint16_t len)
{
    size_t offset = NLMSG_ALIGN(request->header.nlmsg_len);
    size_t size = NLA_ALIGN(NLA_HDRLEN + len);
    if (offset + size > sizeof(*request)) return 0;
    struct nlattr attr = {.nla_len = (uint16_t)(NLA_HDRLEN + len), .nla_type = type};
    unsigned char *target = (unsigned char *)request + offset;
    memset(target, 0, size);
    memcpy(target, &attr, sizeof(attr));
    memcpy(target + NLA_HDRLEN, data, len);
    request->header.nlmsg_len = (uint32_t)(offset + size);
    return 1;
}

static int request_u32(struct wifi_request *request, uint16_t type, uint32_t value)
{
    return request_attr(request, type, &value, sizeof(value));
}

/* Sends one request and hands every reply message of its type to fn; ends at
 * the dump's end or the kernel's acknowledgement. */
static int exchange(struct wifi_nl *nl, struct wifi_request *request, int dump, wifi_message_fn fn, void *ctx)
{
    uint16_t type = request->header.nlmsg_type;
    request->header.nlmsg_flags = NLM_F_REQUEST | (dump ? NLM_F_DUMP : NLM_F_ACK);
    request->header.nlmsg_seq = ++nl->seq;
    if (send(nl->fd, request, request->header.nlmsg_len, 0) != (ssize_t)request->header.nlmsg_len) return 0;
    for (int reads = 0; reads < WIFI_NL_MAX_READS; reads++) {
        struct sockaddr_nl sender;
        struct iovec iov = {.iov_base = nl->buffer, .iov_len = WIFI_NL_BUFFER_LEN};
        struct msghdr message = {.msg_name = &sender, .msg_namelen = sizeof(sender), .msg_iov = &iov, .msg_iovlen = 1};
        ssize_t received = recvmsg(nl->fd, &message, 0);
        if (received <= 0 || (message.msg_flags & MSG_TRUNC)) return 0;
        /* Only the kernel answers; a user port could only fake values. */
        if (message.msg_namelen >= sizeof(sender) && sender.nl_pid != 0) continue;
        size_t left = (size_t)received;
        const unsigned char *cursor = nl->buffer;
        while (left >= NLMSG_HDRLEN) {
            struct nlmsghdr header;
            memcpy(&header, cursor, sizeof(header));
            if (header.nlmsg_len < NLMSG_HDRLEN || header.nlmsg_len > left) return 0;
            if (header.nlmsg_seq == nl->seq) {
                if (header.nlmsg_type == NLMSG_DONE) return 1;
                if (header.nlmsg_type == NLMSG_ERROR) {
                    int error = -EPROTO;
                    if (header.nlmsg_len >= NLMSG_LENGTH(sizeof(int)))
                        memcpy(&error, cursor + NLMSG_HDRLEN, sizeof(error));
                    if (error == 0) return 1;
                    errno = error < 0 ? -error : EPROTO;
                    return 0;
                }
                if (header.nlmsg_type == type && header.nlmsg_len >= NLMSG_LENGTH(GENL_HDRLEN) && fn != NULL)
                    fn(ctx, cursor + NLMSG_LENGTH(GENL_HDRLEN), header.nlmsg_len - NLMSG_LENGTH(GENL_HDRLEN));
            }
            size_t step = NLMSG_ALIGN(header.nlmsg_len);
            if (step >= left) break;
            cursor += step;
            left -= step;
        }
    }
    return 0;
}

static void family_attr(void *ctx, uint16_t type, const unsigned char *data, size_t len)
{
    if (type == CTRL_ATTR_FAMILY_ID && len >= sizeof(uint16_t)) memcpy(ctx, data, sizeof(uint16_t));
}

static void family_message(void *ctx, const unsigned char *attrs, size_t len)
{
    each_attr(attrs, len, family_attr, ctx);
}

static int nl_open(struct wifi_nl *nl)
{
    struct wifi_request request;
    struct timeval timeout = {.tv_sec = 0, .tv_usec = 300000};
    memset(nl, 0, sizeof(*nl));
    nl->fd = socket(AF_NETLINK, SOCK_RAW | SOCK_CLOEXEC, NETLINK_GENERIC);
    if (nl->fd < 0) return 0;
    nl->buffer = malloc(WIFI_NL_BUFFER_LEN);
    if (nl->buffer == NULL || setsockopt(nl->fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) != 0)
        return 0;
    request_init(&request, GENL_ID_CTRL, CTRL_CMD_GETFAMILY);
    if (!request_attr(&request, CTRL_ATTR_FAMILY_NAME, NL80211_GENL_NAME, sizeof(NL80211_GENL_NAME))
        || !exchange(nl, &request, 0, family_message, &nl->family))
        return 0;
    return nl->family != 0;
}

static void nl_close(struct wifi_nl *nl)
{
    if (nl->fd >= 0) close(nl->fd);
    free(nl->buffer);
    nl->fd = -1;
    nl->buffer = NULL;
}

struct interface_entry {
    uint32_t ifindex, iftype, frequency;
    int has_ifindex, has_iftype, has_frequency;
};

static void interface_attr(void *ctx, uint16_t type, const unsigned char *data, size_t len)
{
    struct interface_entry *entry = ctx;
    if (type == NL80211_ATTR_IFINDEX) entry->has_ifindex = attr_u32(data, len, &entry->ifindex);
    else if (type == NL80211_ATTR_IFTYPE) entry->has_iftype = attr_u32(data, len, &entry->iftype);
    else if (type == NL80211_ATTR_WIPHY_FREQ) entry->has_frequency = attr_u32(data, len, &entry->frequency);
}

static void interface_message(void *ctx, const unsigned char *attrs, size_t len)
{
    struct c300x_wifi_link *link = ctx;
    struct interface_entry entry = {0};
    if (link->present) return;
    each_attr(attrs, len, interface_attr, &entry);
    if (!entry.has_ifindex || entry.ifindex == 0 || entry.ifindex > 0x7fffffffU
        || !entry.has_iftype || entry.iftype != NL80211_IFTYPE_STATION)
        return;
    link->present = 1;
    link->ifindex = (int)entry.ifindex;
    if (entry.has_frequency && entry.frequency >= 2400 && entry.frequency <= 7200) {
        link->has_frequency = 1;
        link->frequency_mhz = entry.frequency;
    }
}

static void rate_attr(void *ctx, uint16_t type, const unsigned char *data, size_t len)
{
    uint32_t *rate = ctx;
    uint16_t legacy;
    if (type == NL80211_RATE_INFO_BITRATE32) {
        (void)attr_u32(data, len, &rate[0]);
    } else if (type == NL80211_RATE_INFO_BITRATE && len >= sizeof(legacy)) {
        memcpy(&legacy, data, sizeof(legacy));
        rate[1] = legacy;
    }
}

static void store_rate(const unsigned char *data, size_t len, int *has, unsigned *value)
{
    uint32_t rate[2] = {0, 0};
    each_attr(data, len, rate_attr, rate);
    uint32_t best = rate[0] ? rate[0] : rate[1];
    if (best > 0 && best <= 100000) {
        *has = 1;
        *value = best;
    }
}

struct station_entry {
    struct c300x_wifi_link *link;
    int signal, signal_avg;
};

static void station_info_attr(void *ctx, uint16_t type, const unsigned char *data, size_t len)
{
    struct station_entry *entry = ctx;
    if ((type == NL80211_STA_INFO_SIGNAL || type == NL80211_STA_INFO_SIGNAL_AVG) && len >= 1) {
        int value = (int8_t)data[0];
        if (value < 0 && value >= -110) {
            if (type == NL80211_STA_INFO_SIGNAL) entry->signal = value;
            else entry->signal_avg = value;
        }
    } else if (type == NL80211_STA_INFO_TX_BITRATE) {
        store_rate(data, len, &entry->link->has_tx_bitrate, &entry->link->tx_bitrate_100kbps);
    } else if (type == NL80211_STA_INFO_RX_BITRATE) {
        store_rate(data, len, &entry->link->has_rx_bitrate, &entry->link->rx_bitrate_100kbps);
    }
}

static void station_attr(void *ctx, uint16_t type, const unsigned char *data, size_t len)
{
    if (type == NL80211_ATTR_STA_INFO) each_attr(data, len, station_info_attr, ctx);
}

static void station_message(void *ctx, const unsigned char *attrs, size_t len)
{
    struct c300x_wifi_link *link = ctx;
    struct station_entry entry = {.link = link};
    /* A client interface has one station: its access point. */
    if (link->connected) return;
    link->connected = 1;
    each_attr(attrs, len, station_attr, &entry);
    int signal = entry.signal_avg ? entry.signal_avg : entry.signal;
    if (signal) {
        link->has_signal = 1;
        link->signal_dbm = signal;
    }
}

static void power_save_attr(void *ctx, uint16_t type, const unsigned char *data, size_t len)
{
    uint32_t state;
    if (type == NL80211_ATTR_PS_STATE && attr_u32(data, len, &state) && state <= 1) *(int *)ctx = (int)state;
}

static void power_save_message(void *ctx, const unsigned char *attrs, size_t len)
{
    each_attr(attrs, len, power_save_attr, ctx);
}

static int read_interface(struct wifi_nl *nl, struct c300x_wifi_link *link)
{
    struct wifi_request request;
    memset(link, 0, sizeof(*link));
    link->power_save = -1;
    request_init(&request, nl->family, NL80211_CMD_GET_INTERFACE);
    return exchange(nl, &request, 1, interface_message, link) && link->present;
}

static int read_power_save(struct wifi_nl *nl, struct c300x_wifi_link *link)
{
    struct wifi_request request;
    request_init(&request, nl->family, NL80211_CMD_GET_POWER_SAVE);
    return request_u32(&request, NL80211_ATTR_IFINDEX, (uint32_t)link->ifindex)
        && exchange(nl, &request, 0, power_save_message, &link->power_save)
        && link->power_save >= 0;
}

static int read_station(struct wifi_nl *nl, struct c300x_wifi_link *link)
{
    struct wifi_request request;
    request_init(&request, nl->family, NL80211_CMD_GET_STATION);
    return request_u32(&request, NL80211_ATTR_IFINDEX, (uint32_t)link->ifindex)
        && exchange(nl, &request, 1, station_message, link);
}

static int read_link(struct c300x_wifi_link *link, int with_station)
{
    struct wifi_nl nl;
    int ok = nl_open(&nl) && read_interface(&nl, link);
    if (ok) {
        (void)read_power_save(&nl, link);
        if (with_station) (void)read_station(&nl, link);
    } else {
        memset(link, 0, sizeof(*link));
        link->power_save = -1;
    }
    nl_close(&nl);
    return ok;
}

int c300x_wifi_read(struct c300x_wifi_link *link)
{
    return read_link(link, 1);
}

int c300x_wifi_read_power_save(struct c300x_wifi_link *link)
{
    return read_link(link, 0);
}

int c300x_wifi_set_power_save(int enabled, struct c300x_wifi_link *link)
{
    struct wifi_nl nl;
    struct wifi_request request;
    int ok = nl_open(&nl) && read_interface(&nl, link);
    if (ok) {
        request_init(&request, nl.family, NL80211_CMD_SET_POWER_SAVE);
        ok = request_u32(&request, NL80211_ATTR_IFINDEX, (uint32_t)link->ifindex)
            && request_u32(&request, NL80211_ATTR_PS_STATE, enabled ? NL80211_PS_ENABLED : NL80211_PS_DISABLED)
            && exchange(&nl, &request, 0, NULL, NULL);
        (void)read_power_save(&nl, link);
        ok = ok && link->power_save == (enabled ? 1 : 0);
    } else {
        memset(link, 0, sizeof(*link));
        link->power_save = -1;
    }
    nl_close(&nl);
    return ok;
}

static const char *json_bool(int present, int value)
{
    return !present ? "null" : value ? "true" : "false";
}

static void json_number(char *out, size_t len, int present, unsigned value, int tenths)
{
    if (!present) snprintf(out, len, "null");
    else if (tenths) snprintf(out, len, "%u.%u", value / 10, value % 10);
    else snprintf(out, len, "%u", value);
}

int c300x_wifi_link_json(const struct c300x_wifi_link *link, const char *prefix, char *out, size_t out_len)
{
    char signal[16], tx[16], rx[16], frequency[16];
    if (link->has_signal) snprintf(signal, sizeof(signal), "%d", link->signal_dbm);
    else snprintf(signal, sizeof(signal), "null");
    json_number(tx, sizeof(tx), link->has_tx_bitrate, link->tx_bitrate_100kbps, 1);
    json_number(rx, sizeof(rx), link->has_rx_bitrate, link->rx_bitrate_100kbps, 1);
    json_number(frequency, sizeof(frequency), link->has_frequency, link->frequency_mhz, 0);
    int written = snprintf(out, out_len,
        "\"%sconnected\":%s,\"%spower_save\":%s,\"%ssignal_dbm\":%s,\"%stx_bitrate_mbps\":%s,"
        "\"%srx_bitrate_mbps\":%s,\"%sfrequency_mhz\":%s",
        prefix, json_bool(link->present, link->connected),
        prefix, json_bool(link->power_save >= 0, link->power_save == 1),
        prefix, signal, prefix, tx, prefix, rx, prefix, frequency);
    return written >= 0 && (size_t)written < out_len;
}
