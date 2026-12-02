/* Bounds of the nl80211 reply parser, built with ASan and UBSan. */
#include "../src/wifi_nl80211.c"

#include <assert.h>
#include <signal.h>

static size_t bytes_seen;

static void read_all(void *ctx, uint16_t type, const unsigned char *data, size_t len)
{
    (void)ctx;
    (void)type;
    volatile unsigned char sum = 0;
    for (size_t i = 0; i < len; i++) sum ^= data[i];
    bytes_seen += len;
}

/* One heap block of exactly the given bytes, so any read past it is caught. */
static unsigned char *exact(const void *data, size_t len)
{
    unsigned char *copy = malloc(len);
    assert(copy != NULL);
    memcpy(copy, data, len);
    return copy;
}

static void put_attr(unsigned char *at, uint16_t len, uint16_t type)
{
    struct nlattr attr = {.nla_len = len, .nla_type = type};
    memcpy(at, &attr, sizeof(attr));
}

static void test_attribute_lengths(void)
{
    unsigned char raw[16] = {0};
    /* Claims 200 bytes in a 16-byte buffer. */
    put_attr(raw, 200, 1);
    unsigned char *block = exact(raw, sizeof(raw));
    bytes_seen = 0;
    each_attr(block, sizeof(raw), read_all, NULL);
    assert(bytes_seen == 0);
    free(block);

    /* Shorter than its own header: no wrap-around, no endless loop. */
    for (uint16_t len = 0; len < NLA_HDRLEN; len++) {
        memset(raw, 0, sizeof(raw));
        put_attr(raw, len, 1);
        block = exact(raw, sizeof(raw));
        bytes_seen = 0;
        each_attr(block, sizeof(raw), read_all, NULL);
        assert(bytes_seen == 0);
        free(block);
    }

    /* A valid one followed by one running past the end. */
    memset(raw, 0, sizeof(raw));
    put_attr(raw, 8, 1);
    put_attr(raw + 8, 12, 2);
    block = exact(raw, sizeof(raw));
    bytes_seen = 0;
    each_attr(block, sizeof(raw), read_all, NULL);
    assert(bytes_seen == 4);
    free(block);

    /* A trailing partial header is ignored. */
    block = exact(raw, 10);
    bytes_seen = 0;
    each_attr(block, 10, read_all, NULL);
    assert(bytes_seen == 4);
    free(block);
}

static size_t messages;

static void count_message(void *ctx, const unsigned char *attrs, size_t len)
{
    (void)ctx;
    messages++;
    each_attr(attrs, len, read_all, NULL);
}

static size_t message(unsigned char *at, uint16_t type, uint32_t seq, uint32_t len)
{
    struct nlmsghdr header = {.nlmsg_len = len, .nlmsg_type = type, .nlmsg_seq = seq};
    memset(at, 0, NLMSG_ALIGN(len));
    memcpy(at, &header, sizeof(header));
    return NLMSG_ALIGN(len);
}

static size_t genl_message(unsigned char *at, uint16_t type, uint32_t seq)
{
    size_t used = message(at, type, seq, NLMSG_LENGTH(GENL_HDRLEN) + 8);
    put_attr(at + NLMSG_LENGTH(GENL_HDRLEN), 8, NL80211_ATTR_IFINDEX);
    return used;
}

static size_t done(unsigned char *at, uint32_t seq)
{
    return message(at, NLMSG_DONE, seq, NLMSG_LENGTH(sizeof(int)));
}

static size_t error_message(unsigned char *at, uint32_t seq, int error)
{
    size_t used = message(at, NLMSG_ERROR, seq, NLMSG_LENGTH(sizeof(int) + sizeof(struct nlmsghdr)));
    memcpy(at + NLMSG_HDRLEN, &error, sizeof(error));
    return used;
}

/* The request goes to the peer and is dropped; the datagrams are its replies. */
static int run_exchange(unsigned char datagrams[][256], const size_t *sizes, size_t count)
{
    int pair[2];
    struct timeval timeout = {.tv_sec = 0, .tv_usec = 200000};
    struct wifi_request request;
    assert(socketpair(AF_UNIX, SOCK_SEQPACKET, 0, pair) == 0);
    for (size_t i = 0; i < count; i++) assert(send(pair[1], datagrams[i], sizes[i], 0) == (ssize_t)sizes[i]);
    struct wifi_nl nl = {.fd = pair[0], .family = 0x20, .seq = 41, .buffer = malloc(WIFI_NL_BUFFER_LEN)};
    assert(nl.buffer != NULL);
    assert(setsockopt(nl.fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) == 0);
    request_init(&request, 0x20, NL80211_CMD_GET_INTERFACE);
    messages = 0;
    int ok = exchange(&nl, &request, 1, count_message, NULL);
    free(nl.buffer);
    close(pair[0]);
    close(pair[1]);
    return ok;
}

static void test_datagrams(void)
{
    unsigned char datagrams[3][256];
    size_t sizes[3];

    /* Several messages and the end in one datagram. */
    sizes[0] = genl_message(datagrams[0], 0x20, 42);
    sizes[0] += genl_message(datagrams[0] + sizes[0], 0x20, 42);
    sizes[0] += done(datagrams[0] + sizes[0], 42);
    assert(run_exchange(datagrams, sizes, 1) == 1 && messages == 2);

    /* A stale sequence and another type are skipped; the end comes later. */
    sizes[0] = genl_message(datagrams[0], 0x20, 7);
    sizes[0] += genl_message(datagrams[0] + sizes[0], 0x21, 42);
    sizes[1] = genl_message(datagrams[1], 0x20, 42);
    sizes[2] = done(datagrams[2], 42);
    assert(run_exchange(datagrams, sizes, 3) == 1 && messages == 1);

    /* The second message claims more than the datagram holds. */
    sizes[0] = genl_message(datagrams[0], 0x20, 42);
    size_t second = sizes[0];
    sizes[0] += genl_message(datagrams[0] + second, 0x20, 42);
    struct nlmsghdr header;
    memcpy(&header, datagrams[0] + second, sizeof(header));
    header.nlmsg_len = 200;
    memcpy(datagrams[0] + second, &header, sizeof(header));
    assert(run_exchange(datagrams, sizes, 1) == 0 && messages == 1);

    /* Shorter than a message header. */
    sizes[0] = message(datagrams[0], 0x20, 42, 8);
    assert(run_exchange(datagrams, sizes, 1) == 0 && messages == 0);

    /* A kernel error ends it with errno set; an ack ends it well. */
    sizes[0] = error_message(datagrams[0], 42, -ENODEV);
    errno = 0;
    assert(run_exchange(datagrams, sizes, 1) == 0 && errno == ENODEV);
    sizes[0] = error_message(datagrams[0], 42, 0);
    assert(run_exchange(datagrams, sizes, 1) == 1);

    /* No end at all: the read times out. */
    sizes[0] = genl_message(datagrams[0], 0x20, 42);
    assert(run_exchange(datagrams, sizes, 1) == 0 && messages == 1);
}

static void test_truncated_datagram(void)
{
    int pair[2];
    struct timeval timeout = {.tv_sec = 0, .tv_usec = 200000};
    struct wifi_request request;
    size_t size = WIFI_NL_BUFFER_LEN + 1024;
    unsigned char *big = calloc(1, size);
    int sndbuf = (int)size * 2;
    assert(big != NULL && socketpair(AF_UNIX, SOCK_SEQPACKET, 0, pair) == 0);
    assert(setsockopt(pair[1], SOL_SOCKET, SO_SNDBUF, &sndbuf, sizeof(sndbuf)) == 0);
    (void)done(big, 42);
    assert(send(pair[1], big, size, 0) == (ssize_t)size);
    struct wifi_nl nl = {.fd = pair[0], .family = 0x20, .seq = 41, .buffer = malloc(WIFI_NL_BUFFER_LEN)};
    assert(nl.buffer != NULL);
    assert(setsockopt(nl.fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) == 0);
    request_init(&request, 0x20, NL80211_CMD_GET_INTERFACE);
    /* The end would be valid, but the datagram did not fit. */
    assert(exchange(&nl, &request, 1, count_message, NULL) == 0);
    free(nl.buffer);
    free(big);
    close(pair[0]);
    close(pair[1]);
}

/* A reply from a user port, not the kernel, is never taken. */
static void test_foreign_sender(void)
{
    struct sockaddr_nl own = {.nl_family = AF_NETLINK}, peer = {.nl_family = AF_NETLINK};
    socklen_t len = sizeof(own);
    struct timeval timeout = {.tv_sec = 0, .tv_usec = 200000};
    struct wifi_request request;
    unsigned char reply[64];
    int agent = socket(AF_NETLINK, SOCK_RAW, NETLINK_USERSOCK);
    int forger = socket(AF_NETLINK, SOCK_RAW, NETLINK_USERSOCK);
    if (agent < 0 || forger < 0) {
        fprintf(stderr, "skip: no NETLINK_USERSOCK\n");
        exit(77);
    }
    assert(bind(agent, (struct sockaddr *)&own, sizeof(own)) == 0);
    assert(bind(forger, (struct sockaddr *)&peer, sizeof(peer)) == 0);
    assert(getsockname(agent, (struct sockaddr *)&own, &len) == 0);
    len = sizeof(peer);
    assert(getsockname(forger, (struct sockaddr *)&peer, &len) == 0);
    assert(own.nl_pid != 0 && peer.nl_pid != 0);
    /* The request goes to the forger instead of the kernel. */
    assert(connect(agent, (struct sockaddr *)&peer, sizeof(peer)) == 0);
    size_t size = done(reply, 42);
    assert(sendto(forger, reply, size, 0, (struct sockaddr *)&own, sizeof(own)) == (ssize_t)size);
    struct wifi_nl nl = {.fd = agent, .family = 0x20, .seq = 41, .buffer = malloc(WIFI_NL_BUFFER_LEN)};
    assert(nl.buffer != NULL);
    assert(setsockopt(agent, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) == 0);
    request_init(&request, 0x20, NL80211_CMD_GET_INTERFACE);
    assert(exchange(&nl, &request, 1, count_message, NULL) == 0);
    free(nl.buffer);
    close(agent);
    close(forger);
}

int main(void)
{
    alarm(20);
    test_attribute_lengths();
    test_datagrams();
    test_truncated_datagram();
    test_foreign_sender();
    puts("ok");
    return 0;
}
