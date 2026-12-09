/* The self-test's firewall verdict for a given boot script and live filter
 * state. The live state comes from C300X_TEST_FILTER4/6 (off, on, unknown)
 * in place of the kernel; the media user and routing are set up. Usage:
 * self-test-firewall <ipv4 script> <ipv6 script> <ipv6 enabled 0|1> */
#include "../src/self_test.h"
#include "../src/device_user.h"
#include "../src/device_routing.h"
#include "../src/firewall_live.h"
#include "../src/string_util.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>

int c300x_device_user_read_status(struct c300x_device_user_status *status)
{
    memset(status, 0, sizeof(*status));
    status->status_available = 1;
    status->supported = 1;
    status->domain_present = 1;
    status->homeassistant_user_present = 1;
    status->media_identity_available = 1;
    status->routes_consistent = 1;
    return 1;
}

int c300x_device_routing_read_status(struct c300x_device_routing_status *status)
{
    memset(status, 0, sizeof(*status));
    status->supported = 1;
    status->patched = 1;
    c300x_copy_string(status->state, sizeof(status->state), "patched");
    return 1;
}

static int g_live_reads;

enum c300x_input_filter c300x_firewall_live_input(int family)
{
    const char *value = getenv(family == AF_INET6 ? "C300X_TEST_FILTER6" : "C300X_TEST_FILTER4");

    g_live_reads++;
    if (value != NULL && strcmp(value, "off") == 0) {
        return C300X_INPUT_FILTER_OFF;
    }
    if (value != NULL && strcmp(value, "on") == 0) {
        return C300X_INPUT_FILTER_ON;
    }
    return C300X_INPUT_FILTER_UNKNOWN;
}

const char *c300x_input_filter_name(enum c300x_input_filter filter)
{
    return filter == C300X_INPUT_FILTER_OFF ? "off" : filter == C300X_INPUT_FILTER_ON ? "on" : "unknown";
}

enum c300x_input_filter c300x_firewall_live_media(struct c300x_media_ports *ports)
{
    enum c300x_input_filter state = c300x_firewall_live_input(AF_INET);
    ports->api_ok = ports->rtsp_ok = ports->udp_ok = state == C300X_INPUT_FILTER_UNKNOWN ? -1 :
        state == C300X_INPUT_FILTER_OFF ? 1 : 0;
    return state;
}

int main(int argc, char **argv)
{
    struct c300x_config config;
    struct c300x_video_status video;
    char json[8192];
    const char *video_env = getenv("C300X_TEST_VIDEO");
    int video_on = video_env == NULL || strcmp(video_env, "0") != 0;

    if (argc != 4) {
        return 2;
    }
    memset(&config, 0, sizeof(config));
    memset(&video, 0, sizeof(video));
    config.video_enabled = video_on;
    config.api_port = 8091;
    config.video_rtsp_port = 6554;
    config.maintenance_ipv6_firewall_enabled = atoi(argv[3]);
    c300x_copy_string(config.video_rtsp_path, sizeof(config.video_rtsp_path), "/doorbell");
    c300x_copy_string(config.maintenance_firewall_path, sizeof(config.maintenance_firewall_path), argv[1]);
    c300x_copy_string(config.maintenance_ipv6_firewall_path, sizeof(config.maintenance_ipv6_firewall_path), argv[2]);
    video.enabled = video_on;
    video.running = 1;
    video.bridge_running = 1;
    if (!c300x_self_test_json(&config, &video, 1, 1, json, sizeof(json))) {
        return 3;
    }
    printf("{\"live_reads\":%d,\"self_test\":%s}\n", g_live_reads, json);
    return 0;
}
