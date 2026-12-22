#define _POSIX_C_SOURCE 200809L

#include "media_ring_signaling.h"
#include "media_ids.h"
#include "media_sip_dialog.h"
#include "media_sip_io.h"
#include "string_util.h"

#include <stdio.h>
#include <string.h>
#include <time.h>

#define RING_REGISTER_EXPIRES_SECONDS 300

/* video_key NULL: the station's INVITE has no video (a unit without a
 * camera), and the answer has none either. */
bool build_ring_sdp(
    char *out,
    size_t out_len,
    const char *from_user,
    const char *audio_key,
    const char *video_key,
    bool audio_active,
    bool use_pcmu
) {
    int session_id = (int)(time(NULL) % 10000);

    int length = snprintf(
        out,
        out_len,
        "v=0\r\n"
        "o=%s %d %d IN IP4 127.0.0.1\r\n"
        "s=Talk\r\n"
        "c=IN IP4 127.0.0.1\r\n"
        "b=AS:380\r\n"
        "t=0 0\r\n"
        "a=rtcp-xr:rcvr-rtt=all:10000 stat-summary=loss,dup,jitt,TTL voip-metrics\r\n"
        "m=audio %d RTP/SAVP %s 101\r\n"
        "%s"
        "a=rtpmap:101 telephone-event/8000\r\n"
        "%s"
        "a=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:%s\r\n"
        "a=rtcp-fb:* trr-int 5000\r\n"
        "a=rtcp-fb:* ccm tmmbr\r\n",
        from_user,
        session_id,
        audio_active ? 2 : 1,
        RING_AUDIO_RTP_PORT,
        use_pcmu ? "0" : "96",
        use_pcmu
            ? "a=rtpmap:0 PCMU/8000\r\n"
            : "a=rtpmap:96 speex/8000\r\na=fmtp:96 vbr=on\r\n",
        audio_active ? "" : "a=inactive\r\n",
        audio_key
    );
    if (length < 0 || length >= (int)out_len) return false;
    return video_key == NULL || snprintf(
        out + length,
        out_len - (size_t)length,
        "m=video %d RTP/SAVP 96\r\n"
        "a=rtpmap:96 H264/90000\r\n"
        "a=fmtp:96 profile-level-id=42801F\r\n"
        "a=recvonly\r\n"
        "a=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:%s\r\n"
        "a=rtcp-fb:* trr-int 5000\r\n"
        "a=rtcp-fb:* ccm tmmbr\r\n"
        "a=rtcp-fb:96 nack pli\r\n"
        "a=rtcp-fb:96 ccm fir\r\n",
        RING_VIDEO_RTP_PORT,
        video_key
    ) < (int)(out_len - (size_t)length);
}

bool send_ring_response(
    media_bridge_t *bridge,
    int fd,
    const char *invite,
    int code,
    const char *reason,
    const char *to_tag,
    const char *from_aor,
    const char *sdp
) {
    char to[512];
    char tagged_to[640];
    char from[512];
    char call_id[128];
    char cseq[64];
    char response[SIP_BUFFER_SIZE];
    char instance_uuid[MEDIA_INSTANCE_UUID_LEN];
    size_t used = 0;

    c300x_media_sip_header_value(invite, "To:", to, sizeof(to));
    c300x_media_sip_header_value(invite, "From:", from, sizeof(from));
    c300x_media_sip_header_value(invite, "Call-ID:", call_id, sizeof(call_id));
    c300x_media_sip_header_value(invite, "CSeq:", cseq, sizeof(cseq));
    if (to[0] == '\0' || from[0] == '\0' || call_id[0] == '\0' || cseq[0] == '\0') {
        return false;
    }
    if (code == 100) {
        snprintf(tagged_to, sizeof(tagged_to), "%s", to);
    } else {
        c300x_media_sip_make_tagged_to(to, to_tag, tagged_to, sizeof(tagged_to));
    }

    used += (size_t)snprintf(response + used, sizeof(response) - used, "SIP/2.0 %d %s\r\n", code, reason);
    c300x_media_sip_append_headers(response, sizeof(response), &used, invite, "Via:");
    c300x_media_sip_append_headers(response, sizeof(response), &used, invite, "Record-Route:");
    if (used >= sizeof(response)) {
        return false;
    }
    (void)c300x_appendf(
        response,
        sizeof(response),
        &used,
        "From: %s\r\n"
        "To: %s\r\n"
        "Call-ID: %s\r\n"
        "CSeq: %s\r\n",
        from,
        tagged_to,
        call_id,
        cseq
    );
    if (code == 200) {
        if (!bridge_instance_uuid(bridge, bridge->ring_instance_uuid, "ring", instance_uuid, sizeof(instance_uuid))) {
            return false;
        }
        (void)c300x_appendf(
            response,
            sizeof(response),
            &used,
            "Contact: <sip:%s;gr=urn:uuid:%s>;+sip.instance=\"<urn:uuid:%s>\"\r\n"
            "User-Agent: " C300X_MEDIA_SIP_USER_AGENT "\r\n"
            "Allow: INVITE, ACK, CANCEL, OPTIONS, BYE, REFER, NOTIFY, MESSAGE, SUBSCRIBE, INFO, PRACK, UPDATE\r\n"
            "Supported: replaces, outbound, gruu\r\n",
            from_aor,
            instance_uuid,
            instance_uuid
        );
    } else {
        (void)c300x_appendf(
            response,
            sizeof(response),
            &used,
            "User-Agent: " C300X_MEDIA_SIP_USER_AGENT "\r\n"
            "Supported: replaces, outbound, gruu\r\n"
        );
    }
    if (used >= sizeof(response)) {
        return false;
    }
    if (sdp != NULL) {
        (void)c300x_appendf(
            response,
            sizeof(response),
            &used,
            "Content-Type: application/sdp\r\n"
            "Content-Length: %zu\r\n\r\n%s",
            strlen(sdp),
            sdp
        );
    } else {
        (void)c300x_appendf(response, sizeof(response), &used, "Content-Length: 0\r\n\r\n");
    }
    if (used >= sizeof(response)) {
        return false;
    }
    return c300x_media_sip_send_all(fd, response, used) == (ssize_t)used;
}

static bool send_ring_registration(
    media_bridge_t *bridge,
    int fd,
    const char *domain,
    const char *from_aor,
    int cseq,
    int expires
) {
    char request[2048];
    char response[SIP_BUFFER_SIZE];
    char instance_uuid[MEDIA_INSTANCE_UUID_LEN];
    long unique_id = random_sip_id();
    if (!bridge_instance_uuid(bridge, bridge->ring_instance_uuid, "ring", instance_uuid, sizeof(instance_uuid))) {
        return false;
    }
    int len = snprintf(
        request,
        sizeof(request),
        "REGISTER sip:%s SIP/2.0\r\n"
        "Via: SIP/2.0/TCP 127.0.0.1:%d;branch=z9hG4bKringreg%ld;rport\r\n"
        "Max-Forwards: 70\r\n"
        "To: <sip:%s>\r\n"
        "From: <sip:%s>;tag=ha-ring%ld\r\n"
        "Call-ID: ha-ring-register-%ld\r\n"
        "CSeq: %d REGISTER\r\n"
        "Supported: replaces, outbound, gruu\r\n"
        "Allow: INVITE, ACK, CANCEL, OPTIONS, BYE, REFER, NOTIFY, MESSAGE, SUBSCRIBE, INFO, UPDATE\r\n"
        "Contact: <sip:%s;transport=tcp>;expires=%d;+sip.instance=\"<urn:uuid:%s>\"\r\n"
        "User-Agent: " C300X_MEDIA_SIP_USER_AGENT "\r\n"
        "Expires: %d\r\n"
        "Content-Length: 0\r\n\r\n",
        domain,
        C300X_MEDIA_SIP_DEFAULT_PORT,
        unique_id,
        from_aor,
        from_aor,
        unique_id,
        unique_id,
        cseq,
        from_aor,
        expires,
        instance_uuid,
        expires
    );
    if (len <= 0 || len >= (int)sizeof(request)) {
        return false;
    }
    if (c300x_media_sip_send_all(fd, request, (size_t)len) <= 0) {
        return false;
    }
    if (c300x_media_sip_read_message(fd, response, sizeof(response), 3 * 1000) <= 0) {
        return false;
    }
    return c300x_media_sip_status_code(response) >= 200 && c300x_media_sip_status_code(response) < 300;
}

bool send_ring_register(
    media_bridge_t *bridge,
    int fd,
    const char *domain,
    const char *from_aor,
    int cseq
) {
    return send_ring_registration(bridge, fd, domain, from_aor, cseq, RING_REGISTER_EXPIRES_SECONDS);
}

void send_ring_unregister(
    media_bridge_t *bridge,
    int fd,
    const char *domain,
    const char *from_aor,
    int cseq
) {
    (void)send_ring_registration(bridge, fd, domain, from_aor, cseq, 0);
}
