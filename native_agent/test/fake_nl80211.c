/* LD_PRELOAD stand-in for the kernel's nl80211 family. A generic netlink
 * socket becomes one end of a socket pair served by a thread that answers like
 * cfg80211 for one client interface. State lives in $TEST_NL80211_DIR:
 *   sets       every power save write, one "0" or "1" per line
 *   reload     present: the driver comes back with power save on and a new
 *              interface index, then the file is removed
 *   malformed  present: station replies carry attributes with broken lengths
 *   slow       present: every request blocks the sender for 1.5 s and
 *              then for as long as the file stays, as a driver waiting on a
 *              wedged chip does inside sendmsg()
 *   nothread   present: a thread with a 128 KiB stack, which only the
 *              agent's Wi-Fi worker asks for, cannot be created */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <linux/genetlink.h>
#include <linux/netlink.h>
#include <linux/nl80211.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

#define FAMILY 0x24

static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static int power_save = 1;
static uint32_t ifindex = 3;
static int broken;
/* Client ends of the socket pairs, so only their sends are slowed. */
static int client_fds[64];
static int client_count;

static int is_client(int fd, int remove_it)
{
    int found = 0;
    pthread_mutex_lock(&lock);
    for (int i = 0; i < client_count; i++) {
        if (client_fds[i] != fd) continue;
        found = 1;
        if (remove_it) client_fds[i] = client_fds[--client_count];
        break;
    }
    pthread_mutex_unlock(&lock);
    return found;
}

struct reply {
    unsigned char data[4096];
    size_t used;
    size_t start;
};

static int flag(const char *name, int remove_it)
{
    char path[512];
    const char *dir = getenv("TEST_NL80211_DIR");
    if (dir == NULL) return 0;
    snprintf(path, sizeof(path), "%s/%s", dir, name);
    if (access(path, F_OK) != 0) return 0;
    if (remove_it) unlink(path);
    return 1;
}

static void record_set(int value)
{
    char path[512];
    const char *dir = getenv("TEST_NL80211_DIR");
    if (dir == NULL) return;
    snprintf(path, sizeof(path), "%s/sets", dir);
    FILE *file = fopen(path, "a");
    if (file) {
        fprintf(file, "%d\n", value);
        fclose(file);
    }
}

static void begin(struct reply *reply, uint16_t type, uint16_t flags, uint32_t seq, uint8_t cmd)
{
    struct nlmsghdr header = {.nlmsg_type = type, .nlmsg_flags = flags, .nlmsg_seq = seq};
    struct genlmsghdr genl = {.cmd = cmd, .version = 1};
    reply->start = reply->used;
    memcpy(reply->data + reply->used, &header, sizeof(header));
    memcpy(reply->data + reply->used + NLMSG_HDRLEN, &genl, sizeof(genl));
    reply->used += NLMSG_LENGTH(GENL_HDRLEN);
}

static size_t attr(struct reply *reply, uint16_t type, const void *value, size_t len)
{
    size_t at = reply->used;
    struct nlattr header = {.nla_len = (uint16_t)(NLA_HDRLEN + len), .nla_type = type};
    if (broken) header.nla_len = 0xfff0;
    memset(reply->data + at, 0, NLA_ALIGN(NLA_HDRLEN + len));
    memcpy(reply->data + at, &header, sizeof(header));
    if (value) memcpy(reply->data + at + NLA_HDRLEN, value, len);
    reply->used += NLA_ALIGN(NLA_HDRLEN + len);
    return at;
}

static void nest_end(struct reply *reply, size_t at)
{
    struct nlattr header;
    memcpy(&header, reply->data + at, sizeof(header));
    if (!broken) header.nla_len = (uint16_t)(reply->used - at);
    memcpy(reply->data + at, &header, sizeof(header));
}

static void u32_attr(struct reply *reply, uint16_t type, uint32_t value)
{
    attr(reply, type, &value, sizeof(value));
}

static void end(struct reply *reply)
{
    uint32_t len = (uint32_t)(reply->used - reply->start);
    memcpy(reply->data + reply->start, &len, sizeof(len));
}

static void control(struct reply *reply, uint16_t type, uint32_t seq, int error)
{
    struct nlmsghdr header = {.nlmsg_len = NLMSG_LENGTH(sizeof(int) + sizeof(struct nlmsghdr)),
                              .nlmsg_type = type, .nlmsg_seq = seq};
    memcpy(reply->data + reply->used, &header, sizeof(header));
    memcpy(reply->data + reply->used + NLMSG_HDRLEN, &error, sizeof(error));
    memset(reply->data + reply->used + NLMSG_HDRLEN + sizeof(int), 0, sizeof(struct nlmsghdr));
    reply->used += NLMSG_ALIGN(header.nlmsg_len);
}

static int request_u32(const unsigned char *attrs, size_t len, uint16_t type, uint32_t *value)
{
    while (len >= NLA_HDRLEN) {
        struct nlattr header;
        memcpy(&header, attrs, sizeof(header));
        if (header.nla_len < NLA_HDRLEN || header.nla_len > len) return 0;
        if (header.nla_type == type && header.nla_len >= NLA_HDRLEN + 4) {
            memcpy(value, attrs + NLA_HDRLEN, 4);
            return 1;
        }
        if ((size_t)NLA_ALIGN(header.nla_len) >= len) return 0;
        attrs += NLA_ALIGN(header.nla_len);
        len -= NLA_ALIGN(header.nla_len);
    }
    return 0;
}

static void answer(int fd, const unsigned char *message, size_t len)
{
    struct nlmsghdr header;
    struct genlmsghdr genl;
    struct reply reply = {.used = 0};
    uint32_t index = 0, state = 0;
    if (len < NLMSG_LENGTH(GENL_HDRLEN)) return;
    memcpy(&header, message, sizeof(header));
    memcpy(&genl, message + NLMSG_HDRLEN, sizeof(genl));
    const unsigned char *attrs = message + NLMSG_LENGTH(GENL_HDRLEN);
    size_t attrs_len = header.nlmsg_len - NLMSG_LENGTH(GENL_HDRLEN);
    uint32_t seq = header.nlmsg_seq;

    pthread_mutex_lock(&lock);
    if (flag("reload", 1)) {
        power_save = 1;
        ifindex++;
    }
    if (header.nlmsg_type == GENL_ID_CTRL && genl.cmd == CTRL_CMD_GETFAMILY) {
        uint16_t id = FAMILY;
        begin(&reply, GENL_ID_CTRL, 0, seq, CTRL_CMD_NEWFAMILY);
        attr(&reply, CTRL_ATTR_FAMILY_NAME, "nl80211", 8);
        attr(&reply, CTRL_ATTR_FAMILY_ID, &id, sizeof(id));
        end(&reply);
        control(&reply, NLMSG_ERROR, seq, 0);
    } else if (header.nlmsg_type == FAMILY && genl.cmd == NL80211_CMD_GET_INTERFACE) {
        begin(&reply, FAMILY, NLM_F_MULTI, seq, NL80211_CMD_NEW_INTERFACE);
        u32_attr(&reply, NL80211_ATTR_IFTYPE, NL80211_IFTYPE_P2P_DEVICE);
        end(&reply);
        begin(&reply, FAMILY, NLM_F_MULTI, seq, NL80211_CMD_NEW_INTERFACE);
        u32_attr(&reply, NL80211_ATTR_IFINDEX, ifindex);
        attr(&reply, NL80211_ATTR_IFNAME, "wlan0", 6);
        u32_attr(&reply, NL80211_ATTR_IFTYPE, NL80211_IFTYPE_STATION);
        u32_attr(&reply, NL80211_ATTR_WIPHY_FREQ, 5180);
        attr(&reply, NL80211_ATTR_SSID, "HomeNet", 7);
        end(&reply);
        control(&reply, NLMSG_DONE, seq, 0);
    } else if (header.nlmsg_type == FAMILY && genl.cmd == NL80211_CMD_GET_STATION) {
        static const unsigned char mac[6] = {0x02, 0xaa, 0xbb, 0xcc, 0xdd, 0xee};
        int8_t signal = -63, average = -61;
        uint16_t legacy = 650;
        broken = flag("malformed", 0);
        if (request_u32(attrs, attrs_len, NL80211_ATTR_IFINDEX, &index) && index == ifindex) {
            begin(&reply, FAMILY, NLM_F_MULTI, seq, NL80211_CMD_NEW_STATION);
            u32_attr(&reply, NL80211_ATTR_IFINDEX, ifindex);
            attr(&reply, NL80211_ATTR_MAC, mac, sizeof(mac));
            size_t info = attr(&reply, NL80211_ATTR_STA_INFO, NULL, 0);
            attr(&reply, NL80211_STA_INFO_SIGNAL, &signal, 1);
            attr(&reply, NL80211_STA_INFO_SIGNAL_AVG, &average, 1);
            size_t tx = attr(&reply, NL80211_STA_INFO_TX_BITRATE, NULL, 0);
            u32_attr(&reply, NL80211_RATE_INFO_BITRATE32, 866);
            nest_end(&reply, tx);
            size_t rx = attr(&reply, NL80211_STA_INFO_RX_BITRATE, NULL, 0);
            attr(&reply, NL80211_RATE_INFO_BITRATE, &legacy, sizeof(legacy));
            nest_end(&reply, rx);
            nest_end(&reply, info);
            end(&reply);
        }
        broken = 0;
        control(&reply, NLMSG_DONE, seq, 0);
    } else if (header.nlmsg_type == FAMILY && genl.cmd == NL80211_CMD_GET_POWER_SAVE) {
        if (request_u32(attrs, attrs_len, NL80211_ATTR_IFINDEX, &index) && index == ifindex) {
            begin(&reply, FAMILY, 0, seq, NL80211_CMD_GET_POWER_SAVE);
            u32_attr(&reply, NL80211_ATTR_PS_STATE, (uint32_t)power_save);
            end(&reply);
            control(&reply, NLMSG_ERROR, seq, 0);
        } else {
            control(&reply, NLMSG_ERROR, seq, -ENODEV);
        }
    } else if (header.nlmsg_type == FAMILY && genl.cmd == NL80211_CMD_SET_POWER_SAVE) {
        if (request_u32(attrs, attrs_len, NL80211_ATTR_IFINDEX, &index) && index == ifindex
            && request_u32(attrs, attrs_len, NL80211_ATTR_PS_STATE, &state) && state <= 1) {
            power_save = (int)state;
            record_set((int)state);
            control(&reply, NLMSG_ERROR, seq, 0);
        } else {
            control(&reply, NLMSG_ERROR, seq, -EINVAL);
        }
    } else {
        control(&reply, NLMSG_ERROR, seq, -EOPNOTSUPP);
    }
    pthread_mutex_unlock(&lock);
    /* One datagram per message, as a dump arrives in parts. */
    size_t offset = 0;
    while (offset < reply.used) {
        uint32_t message_len;
        memcpy(&message_len, reply.data + offset, sizeof(message_len));
        if (send(fd, reply.data + offset, message_len, MSG_NOSIGNAL) < 0) return;
        offset += NLMSG_ALIGN(message_len);
    }
}

static void *serve(void *arg)
{
    int fd = (int)(intptr_t)arg;
    unsigned char message[1024];
    for (;;) {
        ssize_t received = recv(fd, message, sizeof(message), 0);
        if (received <= 0) break;
        answer(fd, message, (size_t)received);
    }
    close(fd);
    return NULL;
}

int socket(int domain, int type, int protocol)
{
    int (*original)(int, int, int) = (int (*)(int, int, int))dlsym(RTLD_NEXT, "socket");
    if (domain != AF_NETLINK || protocol != NETLINK_GENERIC || getenv("TEST_NL80211_DIR") == NULL)
        return original(domain, type, protocol);
    int pair[2];
    pthread_t thread;
    if (socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, pair) != 0) return -1;
    if (pthread_create(&thread, NULL, serve, (void *)(intptr_t)pair[1]) != 0) {
        close(pair[0]);
        close(pair[1]);
        errno = ENOMEM;
        return -1;
    }
    pthread_detach(thread);
    pthread_mutex_lock(&lock);
    if (client_count < 64) client_fds[client_count++] = pair[0];
    pthread_mutex_unlock(&lock);
    return pair[0];
}

ssize_t send(int fd, const void *data, size_t len, int flags)
{
    ssize_t (*original)(int, const void *, size_t, int) =
        (ssize_t (*)(int, const void *, size_t, int))dlsym(RTLD_NEXT, "send");
    if (is_client(fd, 0) && flag("slow", 0)) {
        usleep(1500000);
        while (flag("slow", 0)) usleep(50000);
    }
    return original(fd, data, len, flags);
}

int pthread_attr_setstacksize(pthread_attr_t *attr, size_t size)
{
    int (*original)(pthread_attr_t *, size_t) =
        (int (*)(pthread_attr_t *, size_t))dlsym(RTLD_NEXT, "pthread_attr_setstacksize");
    if (size == 128 * 1024 && flag("nothread", 0)) return EAGAIN;
    return original(attr, size);
}

int close(int fd)
{
    int (*original)(int) = (int (*)(int))dlsym(RTLD_NEXT, "close");
    (void)is_client(fd, 1);
    return original(fd);
}
