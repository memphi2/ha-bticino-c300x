#define _POSIX_C_SOURCE 200809L

#include "media_rtp_transport.h"
#include "media_ids.h"

#include <arpa/inet.h>
#include <string.h>
#include <unistd.h>

static void send_udp_loopback(int fd, int port, const unsigned char *data, size_t len) {
    struct sockaddr_in target;

    if (fd < 0 || port <= 0) {
        return;
    }
    memset(&target, 0, sizeof(target));
    target.sin_family = AF_INET;
    target.sin_port = htons((uint16_t)port);
    (void)inet_pton(AF_INET, "127.0.0.1", &target.sin_addr);
    (void)sendto(fd, data, len, 0, (struct sockaddr *)&target, sizeof(target));
}

void send_stun_binding_request(int fd, int port) {
    unsigned char packet[20] = {
        0x00, 0x01, 0x00, 0x00,
        0x21, 0x12, 0xa4, 0x42,
    };

    fill_random_bytes(packet + 8, sizeof(packet) - 8);
    send_udp_loopback(fd, port, packet, sizeof(packet));
}

void store_be16(unsigned char *out, uint16_t value) {
    out[0] = (unsigned char)((value >> 8) & 0xff);
    out[1] = (unsigned char)(value & 0xff);
}

uint16_t load_be16(const unsigned char *in) {
    return (uint16_t)(((uint16_t)in[0] << 8) | in[1]);
}

void store_be32(unsigned char *out, uint32_t value) {
    out[0] = (unsigned char)((value >> 24) & 0xff);
    out[1] = (unsigned char)((value >> 16) & 0xff);
    out[2] = (unsigned char)((value >> 8) & 0xff);
    out[3] = (unsigned char)(value & 0xff);
}

int protect_and_send_srtp(c300x_srtp_t session, int fd, int port, unsigned char *packet, int packet_len) {
    c300x_srtp_api_t *api = srtp_api();
    int protected_len = packet_len;

    if (api == NULL || session == NULL || fd < 0 || port <= 0) {
        return 0;
    }
    if (api->srtp_protect(session, packet, &protected_len) != 0) {
        return 0;
    }
    send_udp_loopback(fd, port, packet, (size_t)protected_len);
    return 1;
}

static int protect_and_send_srtcp(c300x_srtp_t session, int fd, int port, unsigned char *packet, int packet_len) {
    c300x_srtp_api_t *api = srtp_api();
    int protected_len = packet_len;

    if (api == NULL || session == NULL || fd < 0 || port <= 0) {
        return 0;
    }
    if (api->srtp_protect_rtcp(session, packet, &protected_len) != 0) {
        return 0;
    }
    send_udp_loopback(fd, port, packet, (size_t)protected_len);
    return 1;
}

void send_srtcp_receiver_report(int fd, int port, c300x_srtp_t session, uint32_t sender_ssrc) {
    unsigned char packet[64];

    packet[0] = 0x80;
    packet[1] = 201;
    packet[2] = 0x00;
    packet[3] = 0x01;
    store_be32(packet + 4, sender_ssrc);
    (void)protect_and_send_srtcp(session, fd, port, packet, 8);
}

void send_srtcp_pli(int fd, int port, c300x_srtp_t session, uint32_t sender_ssrc, uint32_t media_ssrc) {
    unsigned char packet[64];

    packet[0] = 0x81;
    packet[1] = 206;
    packet[2] = 0x00;
    packet[3] = 0x02;
    store_be32(packet + 4, sender_ssrc);
    store_be32(packet + 8, media_ssrc);
    (void)protect_and_send_srtcp(session, fd, port, packet, 12);
}

int bind_udp_port(int port) {
    int fd = socket(AF_INET, SOCK_DGRAM, 0);
    if (fd < 0) {
        return -1;
    }
    int opt = 1;
    setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &opt, sizeof(opt));
    struct sockaddr_in addr;
    memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_port = htons((uint16_t)port);
    addr.sin_addr.s_addr = htonl(INADDR_ANY);
    if (bind(fd, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        close(fd);
        return -1;
    }
    return fd;
}

int bind_udp_loopback_port(int port) {
    int fd = socket(AF_INET, SOCK_DGRAM, 0);
    if (fd < 0) {
        return -1;
    }
    int opt = 1;
    setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &opt, sizeof(opt));
    struct sockaddr_in addr;
    memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_port = htons((uint16_t)port);
    if (inet_pton(AF_INET, "127.0.0.1", &addr.sin_addr) != 1) {
        close(fd);
        return -1;
    }
    if (bind(fd, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        close(fd);
        return -1;
    }
    return fd;
}

void set_socket_receive_buffer(int fd, int size_bytes) {
    if (fd < 0 || size_bytes <= 0) {
        return;
    }
    (void)setsockopt(fd, SOL_SOCKET, SO_RCVBUF, &size_bytes, sizeof(size_bytes));
}
