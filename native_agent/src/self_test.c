#include "self_test.h"
#include "device_profile.h"

#include "device_user.h"
#include "device_routing.h"
#include "firewall_block.h"
#include "firewall_live.h"
#include "firewall_script.h"
#include "firmware_version.h"
#include "string_util.h"
#include "http_util.h"

#include <errno.h>
#include <limits.h>
#include <netinet/in.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#ifndef PATH_MAX
#define PATH_MAX 4096
#endif

#define C300X_SELF_TEST_API_VERSION "1.1"
#define C300X_SELF_TEST_FIREWALL_BEGIN "# c300x-native-agent firewall begin"
#define C300X_SELF_TEST_FIREWALL_END "# c300x-native-agent firewall end"
#define C300X_SELF_TEST_IPV6_FIREWALL_BEGIN "# c300x-native-agent ipv6 firewall begin"
#define C300X_SELF_TEST_IPV6_FIREWALL_END "# c300x-native-agent ipv6 firewall end"
#define C300X_SELF_TEST_FILE_MAX 49152
#define C300X_AGENT_INIT_SCRIPT "/etc/init.d/c300x-native-agent"
#define C300X_AGENT_INIT_LINK "/etc/rc5.d/S40c300x-native-agent"

static const char *bool_json(int value)
{
    return value ? "true" : "false";
}

static const char *check_json(int value)
{
    if (value < 0) {
        return "null";
    }
    return bool_json(value);
}

static const char *firmware_family(const struct c300x_config *config)
{
    char version[C300X_MAX_VERSION_LEN];
    resolve_device_firmware(config, version, sizeof(version));
    return c300x_device_firmware_family(version);
}

static const char *json_string(const char *value, char *out, size_t out_len)
{
    size_t used = 0;

    if (out_len == 0) {
        return "";
    }
    out[0] = '\0';
    if (!c300x_appendf(out, out_len, &used, "\"")) {
        return out;
    }
    if (value == NULL) {
        value = "";
    }
    for (const unsigned char *p = (const unsigned char *)value; *p != '\0'; p++) {
        if (*p == '"' || *p == '\\') {
            if (!c300x_appendf(out, out_len, &used, "\\%c", *p)) {
                return out;
            }
        } else if (*p == '\n') {
            if (!c300x_appendf(out, out_len, &used, "\\n")) {
                return out;
            }
        } else if (*p == '\r') {
            if (!c300x_appendf(out, out_len, &used, "\\r")) {
                return out;
            }
        } else if (*p == '\t') {
            if (!c300x_appendf(out, out_len, &used, "\\t")) {
                return out;
            }
        } else if (*p < 0x20) {
            if (!c300x_appendf(out, out_len, &used, "\\u%04x", *p)) {
                return out;
            }
        } else if (!c300x_appendf(out, out_len, &used, "%c", *p)) {
            return out;
        }
    }
    (void)c300x_appendf(out, out_len, &used, "\"");
    return out;
}

/* A file larger than buffer_len - 1 bytes fails. *content_len counts every
 * byte read, NUL bytes included. */
static int read_text_file(const char *path, char *buffer, size_t buffer_len, int *exists, size_t *content_len)
{
    FILE *file;
    size_t read_len;

    *content_len = 0;
    if (exists != NULL) {
        *exists = 0;
    }
    if (buffer_len == 0) {
        return 0;
    }
    buffer[0] = '\0';
    file = fopen(path, "rb");
    if (file == NULL) {
        return errno == ENOENT;
    }
    if (exists != NULL) {
        *exists = 1;
    }
    read_len = fread(buffer, 1, buffer_len - 1, file);
    if (ferror(file)) {
        fclose(file);
        return 0;
    }
    buffer[read_len] = '\0';
    if (read_len == buffer_len - 1 && fgetc(file) != EOF) {
        fclose(file);
        return 0;
    }
    fclose(file);
    *content_len = read_len;
    return 1;
}

static int agent_init_link_matches(void)
{
    char current[C300X_MAX_PATH_LEN];
    char resolved[PATH_MAX];
    ssize_t len = readlink(C300X_AGENT_INIT_LINK, current, sizeof(current) - 1);

    if (len < 0) {
        return 0;
    }
    current[len] = '\0';
    if (strcmp(current, C300X_AGENT_INIT_SCRIPT) == 0) {
        return 1;
    }
    if (realpath(C300X_AGENT_INIT_LINK, resolved) == NULL) {
        return 0;
    }
    return strcmp(resolved, C300X_AGENT_INIT_SCRIPT) == 0;
}

static const char *firewall_state_for(
    const char *content,
    int exists,
    const char *begin_marker,
    const char *end_marker
)
{
    const char *begin;
    const char *end;

    if (!exists) {
        return "missing";
    }
    begin = strstr(content, begin_marker);
    if (begin == NULL) {
        return "original";
    }
    end = strstr(begin, end_marker);
    if (end == NULL || strstr(content, end_marker) != end) {
        return "partial";
    }
    return "patched";
}

/* Whether the media ports get through, now and after the next boot: our
 * block in the boot script opens them when nothing before it stops all
 * input (block_reached). Without it, a script that filters input closes
 * them again at boot whatever the kernel holds now; with no script, or one
 * that runs no command, the kernel's filter table decides. Anything not
 * readable is not a finding. 1 open, 0 missing, -1 unknown. */
static int media_ports_state(
    const char *script_state,
    int block_reached,
    enum c300x_input_filter script,
    enum c300x_input_filter live
)
{
    if (strcmp(script_state, "patched") == 0) {
        return block_reached == C300X_BLOCK_REACHED ? 1 : block_reached == C300X_BLOCK_UNKNOWN ? -1 : 0;
    }
    if (strcmp(script_state, "original") != 0
        && strcmp(script_state, "partial") != 0
        && strcmp(script_state, "missing") != 0) {
        return -1;
    }
    if (script != C300X_INPUT_FILTER_OFF) {
        return script == C300X_INPUT_FILTER_ON ? 0 : -1;
    }
    if (live == C300X_INPUT_FILTER_UNKNOWN) {
        return -1;
    }
    return live == C300X_INPUT_FILTER_OFF;
}

/* Whether the managed block's ACCEPT rules for the API port, and with
 * video the RTSP and talkback ports, are reached when the script runs. */
static int firewall_block_reached(
    const struct c300x_config *config,
    int ipv6,
    const char *content,
    size_t content_len,
    const char *begin_marker,
    const char *end_marker
)
{
    const unsigned ports[] = {config->api_port, config->video_rtsp_port, C300X_TALKBACK_RTP_PORT};
    static const char *const protocols[] = {"tcp", "tcp", "udp"};
    char lines[3][64];
    const char *rules[3];
    size_t rule_count = config->video_enabled ? 3 : 1;

    for (size_t i = 0; i < rule_count; i++) {
        /* As the agent writes them in the block. */
        snprintf(
            lines[i],
            sizeof(lines[i]),
            "%s -p %s --dport %u -j ACCEPT",
            ipv6 ? "ip6tables -I INPUT 1" : "iptables -A INPUT",
            protocols[i],
            ports[i]
        );
        rules[i] = lines[i];
    }
    return c300x_firewall_block_reached(
        content,
        content_len,
        begin_marker,
        end_marker,
        ipv6 ? "ip6tables" : "iptables",
        ports,
        sizeof(ports) / sizeof(ports[0]),
        rules,
        rule_count
    );
}

static const char *read_firewall_state(
    const struct c300x_config *config,
    int ipv6,
    const char *path,
    const char *begin_marker,
    const char *end_marker,
    char *state,
    size_t state_len,
    int *exists,
    enum c300x_input_filter *script,
    int *block_reached
)
{
    char *content = calloc(1, C300X_SELF_TEST_FILE_MAX);
    const char *result = "read_failed";
    size_t content_len = 0;

    *script = C300X_INPUT_FILTER_UNKNOWN;
    *block_reached = -1;
    if (content == NULL) {
        c300x_copy_string(state, state_len, "out_of_memory");
        return state;
    }
    if (read_text_file(path, content, C300X_SELF_TEST_FILE_MAX, exists, &content_len)) {
        result = firewall_state_for(content, exists != NULL ? *exists : 0, begin_marker, end_marker);
        /* No script: nothing filters at boot. Larger than the buffer: read_failed. */
        *script = exists != NULL && *exists
            ? c300x_firewall_script_input(content, content_len)
            : C300X_INPUT_FILTER_OFF;
        if (strcmp(result, "patched") == 0) {
            *block_reached = firewall_block_reached(config, ipv6, content, content_len, begin_marker, end_marker);
        }
    }
    c300x_copy_string(state, state_len, result);
    free(content);
    return state;
}

int c300x_self_test_json(
    const struct c300x_config *config,
    const struct c300x_video_status *video_status,
    int agent_init_script_present,
    int agent_init_link_ok,
    char *out,
    size_t out_len
)
{
    char firmware_json[64];
    char ipv4_state[32] = "unknown";
    char ipv6_state[32] = "unknown";
    char user_error_json[C300X_DEVICE_USER_ERROR_LEN * 6 + 3];
    char routing_state_json[96];
    char routing_error_json[C300X_DEVICE_ROUTING_ERROR_LEN * 6 + 3];
    struct c300x_device_user_status user_status;
    struct c300x_device_routing_status routing_status;
    int ipv4_exists = 0;
    int ipv6_exists = 0;
    int capabilities_ok = config != NULL;
    int firewall_ok = 1;
    int ipv4_firewall_ok = 1;
    struct c300x_media_ports ports = {.api_ok = -1, .rtsp_ok = -1, .udp_ok = -1};
    int ipv6_firewall_ok = 1;
    const char *ipv4_filter = "not_checked";
    const char *ipv6_filter = "not_checked";
    enum c300x_input_filter ipv4_script = C300X_INPUT_FILTER_UNKNOWN;
    enum c300x_input_filter ipv6_script = C300X_INPUT_FILTER_UNKNOWN;
    int ipv6_script_read = 0;
    int ipv4_block_reached = -1;
    int ipv6_block_reached = -1;
    int rtsp_ok = 1;
    int talkback_ok = 1;
    int user_ok = 1;
    int routing_read_ok = 0;
    int device_routing_ok = 1;
    int startup_ok = agent_init_script_present && agent_init_link_ok;
    int video_enabled = config != NULL && config->video_enabled;
    const char *firewall_reason = "media_disabled";
    const char *rtsp_reason = "media_disabled";
    const char *talkback_reason = "media_disabled";
    const char *user_reason = "media_disabled";
    const char *device_routing_reason = "not_required_without_homeassistant_user";
    const char *startup_reason = "startup_link_ok";
    size_t used = 0;

    memset(&user_status, 0, sizeof(user_status));
    memset(&routing_status, 0, sizeof(routing_status));
    if (config == NULL || out == NULL || out_len == 0) {
        return 0;
    }

    read_firewall_state(
        config,
        0,
        config->maintenance_firewall_path,
        C300X_SELF_TEST_FIREWALL_BEGIN,
        C300X_SELF_TEST_FIREWALL_END,
        ipv4_state,
        sizeof(ipv4_state),
        &ipv4_exists,
        &ipv4_script,
        &ipv4_block_reached
    );
    if (config->maintenance_ipv6_firewall_enabled) {
        read_firewall_state(
            config,
            1,
            config->maintenance_ipv6_firewall_path,
            C300X_SELF_TEST_IPV6_FIREWALL_BEGIN,
            C300X_SELF_TEST_IPV6_FIREWALL_END,
            ipv6_state,
            sizeof(ipv6_state),
            &ipv6_exists,
            &ipv6_script,
            &ipv6_block_reached
        );
        ipv6_script_read = 1;
    } else {
        c300x_copy_string(ipv6_state, sizeof(ipv6_state), "disabled");
    }

    if (video_enabled) {
        ports.api = config->api_port;
        ports.rtsp = config->video_rtsp_port;
        ports.rtp = C300X_TALKBACK_RTP_PORT;
        enum c300x_input_filter filter = c300x_firewall_live_media(&ports);

        ipv4_filter = c300x_input_filter_name(filter);
        ipv4_firewall_ok = ports.api_ok == 0 || ports.rtsp_ok == 0 || ports.udp_ok == 0 ? 0 :
            ports.api_ok == 1 && ports.rtsp_ok == 1 && ports.udp_ok == 1 ? 1 : -1;
        if (config->maintenance_ipv6_firewall_enabled) {
            filter = c300x_firewall_live_input(AF_INET6);
            ipv6_filter = c300x_input_filter_name(filter);
            ipv6_firewall_ok = media_ports_state(ipv6_state, ipv6_block_reached, ipv6_script, filter);
        }
        /* IPv6 stays optional: it only changes the reason. */
        firewall_ok = ipv4_firewall_ok;
        if (ipv4_firewall_ok == 0 && ipv4_block_reached == C300X_BLOCK_STOPPED) {
            /* Our rules are in place; a rule of the station's own before
             * them stops the ports. Applying the Firewall switch again
             * would not change that. */
            firewall_reason = "ipv4_media_ports_blocked_before_block";
        } else if (ipv4_firewall_ok == 0) {
            firewall_reason = "ipv4_media_ports_missing";
        } else if (ipv4_firewall_ok < 0) {
            firewall_reason = "ipv4_media_ports_unknown";
        } else if (ipv6_firewall_ok == 0) {
            firewall_reason = "media_ports_open_ipv6_optional_missing";
        } else if (ipv6_firewall_ok < 0) {
            firewall_reason = "media_ports_open_ipv6_optional_unknown";
        } else {
            firewall_reason = "media_ports_open";
        }

        if (video_status == NULL) {
            rtsp_ok = 0;
            rtsp_reason = "video_runtime_unavailable";
        } else if (!video_status->enabled || !video_status->running) {
            rtsp_ok = 0;
            rtsp_reason = "rtsp_server_not_running";
        } else if (config->video_rtsp_port == 0 || config->video_rtsp_path[0] == '\0') {
            rtsp_ok = 0;
            rtsp_reason = "rtsp_config_missing";
        } else {
            rtsp_reason = "rtsp_ready";
        }

        talkback_ok = ports.udp_ok;
        if (talkback_ok > 0) {
            talkback_reason = "talkback_rtp_ready";
        } else if (talkback_ok == 0 && ipv4_block_reached == C300X_BLOCK_STOPPED) {
            talkback_reason = "talkback_rtp_blocked_before_block";
        } else if (talkback_ok < 0) {
            talkback_reason = "talkback_rtp_firewall_unknown";
        } else {
            talkback_reason = "talkback_rtp_firewall_missing";
        }

        if (!c300x_device_user_read_status(&user_status)) {
            user_ok = 0;
            device_routing_ok = 0;
            user_reason = "device_user_status_unavailable";
            device_routing_reason = "not_checked_device_user_status_unavailable";
        } else if (!user_status.supported) {
            /* Ensure refuses a route.conf it does not own, so pointing at the
             * media-user setup would send the user to a repair that cannot
             * work. A regular file is another tool's (BTicino Companion, for
             * example): foreign_active_route; a route that cannot be read or
             * links elsewhere stays unsupported_active_route. */
            int foreign = strcmp(user_status.error, "foreign_active_route") == 0;
            user_ok = 0;
            device_routing_ok = 0;
            user_reason = foreign ? "foreign_active_route" : "unsupported_active_route";
            device_routing_reason = foreign
                ? "not_checked_foreign_active_route" : "not_checked_unsupported_active_route";
        } else if (!user_status.domain_present) {
            /* media_identity_available is domain AND user, so testing it first
             * made "homeassistant_user_missing" unreachable and reported every
             * not-yet-created user as a missing identity -- which reads like a
             * device problem and sends people looking in the wrong place. Name
             * the missing half: without a domain there is nothing to attach a
             * user to, otherwise it is simply the user that has to be created. */
            user_ok = 0;
            user_reason = "media_identity_missing";
        } else if (!user_status.homeassistant_user_present) {
            user_ok = 0;
            user_reason = "homeassistant_user_missing";
        } else if (!user_status.routes_consistent) {
            user_ok = 0;
            user_reason = "homeassistant_routes_inconsistent";
        } else {
            user_reason = "homeassistant_user_ok";
        }

        if (user_status.status_available) {
            routing_read_ok = c300x_device_routing_read_status(&routing_status);
        }
        if (user_status.status_available && user_status.supported
            && user_status.homeassistant_user_present) {
            device_routing_ok = routing_read_ok
                && routing_status.patched;
            if (!routing_read_ok) {
                device_routing_reason = "device_routing_status_failed";
            } else if (!routing_status.patched) {
                device_routing_reason = "device_routing_missing";
            } else {
                device_routing_reason = "device_routing_ok";
            }
        }
    }

    if (!agent_init_script_present) {
        startup_reason = "agent_init_script_missing";
    } else if (!agent_init_link_ok) {
        startup_reason = "startup_link_missing";
    }

    json_string(firmware_family(config), firmware_json, sizeof(firmware_json));
    json_string(user_status.error, user_error_json, sizeof(user_error_json));
    json_string(routing_status.state, routing_state_json, sizeof(routing_state_json));
    json_string(routing_status.error, routing_error_json, sizeof(routing_error_json));

    out[0] = '\0';
    return c300x_appendf(
        out,
        out_len,
        &used,
        "{\"api_version\":\"%s\",\"agent_version\":\"%s\",\"firmware_family\":%s,"
        "\"ok\":%s,\"checks\":{"
        "\"capabilities\":{\"ok\":%s,\"reason\":\"%s\",\"api_version\":\"%s\",\"agent_version\":\"%s\"},"
        "\"firewall\":{\"ok\":%s,\"reason\":\"%s\",\"ipv4_state\":\"%s\",\"ipv4_exists\":%s,"
        "\"ipv4_script_filter\":\"%s\",\"ipv4_filter\":\"%s\",\"ipv6_state\":\"%s\",\"ipv6_exists\":%s,"
        "\"ipv6_script_filter\":\"%s\",\"ipv6_filter\":\"%s\","
        "\"api_port\":%u,\"api_tcp_ok\":%s,\"rtsp_tcp_ok\":%s,\"talkback_udp_ok\":%s,"
        "\"ipv6_enabled\":%s,\"rtsp_port\":%u,\"talkback_rtp_port\":%u},"
        "\"rtsp\":{\"ok\":%s,\"reason\":\"%s\",\"enabled\":%s,\"running\":%s,\"bridge_running\":%s,"
        "\"clients\":%d,\"max_clients\":%d},"
        "\"talkback_rtp\":{\"ok\":%s,\"reason\":\"%s\",\"port\":%u},"
        "\"homeassistant_user\":{\"ok\":%s,\"reason\":\"%s\",\"supported\":%s,\"media_identity_available\":%s,"
        "\"device_user_present\":%s,"
        "\"homeassistant_user_present\":%s,\"routes_consistent\":%s,\"error\":%s},"
        "\"device_routing\":{\"ok\":%s,\"reason\":\"%s\",\"routing_supported\":%s,\"routing_applied\":%s,"
        "\"routing_state\":%s,\"routing_error\":%s},"
        "\"startup\":{\"ok\":%s,\"reason\":\"%s\",\"agent_init_script_present\":%s,\"agent_init_link_ok\":%s}"
        "}}\n",
        C300X_SELF_TEST_API_VERSION,
        C300X_NATIVE_AGENT_VERSION,
        firmware_json,
        bool_json(
            capabilities_ok
            && firewall_ok != 0
            && rtsp_ok
            && talkback_ok != 0
            && user_ok != 0
            && device_routing_ok != 0
            && startup_ok
        ),
        bool_json(capabilities_ok),
        capabilities_ok ? "ok" : "config_missing",
        C300X_SELF_TEST_API_VERSION,
        C300X_NATIVE_AGENT_VERSION,
        check_json(firewall_ok),
        firewall_reason,
        ipv4_state,
        bool_json(ipv4_exists),
        c300x_input_filter_name(ipv4_script),
        ipv4_filter,
        ipv6_state,
        bool_json(ipv6_exists),
        ipv6_script_read ? c300x_input_filter_name(ipv6_script) : "not_checked",
        ipv6_filter,
        config->api_port, check_json(ports.api_ok), check_json(ports.rtsp_ok), check_json(ports.udp_ok),
        bool_json(config->maintenance_ipv6_firewall_enabled),
        config->video_rtsp_port,
        C300X_TALKBACK_RTP_PORT,
        bool_json(rtsp_ok),
        rtsp_reason,
        bool_json(video_status != NULL && video_status->enabled),
        bool_json(video_status != NULL && video_status->running),
        bool_json(video_status != NULL && video_status->bridge_running),
        video_status != NULL ? video_status->clients : 0,
        video_status != NULL ? video_status->max_clients : 0,
        check_json(talkback_ok),
        talkback_reason,
        C300X_TALKBACK_RTP_PORT,
        check_json(user_ok),
        user_reason,
        bool_json(user_status.supported),
        bool_json(user_status.media_identity_available),
        bool_json(user_status.device_user_present),
        bool_json(user_status.homeassistant_user_present),
        bool_json(user_status.routes_consistent),
        user_error_json,
        check_json(device_routing_ok),
        device_routing_reason,
        bool_json(routing_status.supported),
        bool_json(routing_status.patched),
        routing_state_json,
        routing_error_json,
        bool_json(startup_ok),
        startup_reason,
        bool_json(agent_init_script_present),
        bool_json(agent_init_link_ok)
    );
}

static void send_json_response(int client_fd, int status, const char *reason, const char *body)
{
    char header[256];
    size_t body_len = strlen(body);
    int header_len = snprintf(
        header,
        sizeof(header),
        "HTTP/1.1 %d %s\r\n"
        "Content-Type: application/json\r\n"
        "Cache-Control: no-store\r\n"
        "Content-Length: %zu\r\n"
        "Connection: close\r\n"
        "\r\n",
        status,
        reason,
        body_len
    );

    if (header_len <= 0 || header_len >= (int)sizeof(header)
        || !c300x_http_write(client_fd, header, (size_t)header_len)) {
        return;
    }
    (void)c300x_http_write(client_fd, body, body_len);
}

void c300x_self_test_send_response(
    int client_fd,
    const struct c300x_config *config,
    struct c300x_video *video
)
{
    struct c300x_video_status video_status;
    struct c300x_video_status *video_status_ptr = NULL;
    char body[8192];

    memset(&video_status, 0, sizeof(video_status));
    if (video != NULL) {
        c300x_video_status(video, &video_status);
        video_status_ptr = &video_status;
    }
    if (!c300x_self_test_json(
        config,
        video_status_ptr,
        access(C300X_AGENT_INIT_SCRIPT, X_OK) == 0,
        agent_init_link_matches(),
        body,
        sizeof(body)
    )) {
        send_json_response(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"response_too_large\"}\n");
        return;
    }
    send_json_response(client_fd, 200, "OK", body);
}
