#ifndef C300X_MEDIA_RTP_TRANSPORT_H
#define C300X_MEDIA_RTP_TRANSPORT_H

#include "media_srtp.h"

/* Caller owns the sockets, SRTP sessions and packet buffers. */
void send_stun_binding_request(int fd, int port);
void store_be16(unsigned char *out, uint16_t value);
uint16_t load_be16(const unsigned char *in);
void store_be32(unsigned char *out, uint32_t value);
int protect_and_send_srtp(c300x_srtp_t session, int fd, int port, unsigned char *packet, int packet_len);
void send_srtcp_receiver_report(int fd, int port, c300x_srtp_t session, uint32_t sender_ssrc);
void send_srtcp_pli(int fd, int port, c300x_srtp_t session, uint32_t sender_ssrc, uint32_t media_ssrc);
int bind_udp_port(int port);
int bind_udp_loopback_port(int port);
void set_socket_receive_buffer(int fd, int size_bytes);

#endif
