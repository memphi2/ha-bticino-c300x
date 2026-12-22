/* Host smoke fixture: model the station, not the build host's firewall. */
#include "../src/device_detect.h"
#include "../src/firewall_live.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

void __wrap_c300x_device_declared_firmware(char *out, size_t out_len)
{
    snprintf(out, out_len, "1.7.19");
}

enum c300x_input_filter __wrap_c300x_firewall_live_media(struct c300x_media_ports *ports)
{
    const char *path = getenv("C300X_SMOKE_RULE_LOG");
    FILE *log = path ? fopen(path, "r") : NULL;
    char line[256], api[96], rtsp[96], udp[96];

    ports->api_ok = ports->rtsp_ok = ports->udp_ok = -1;
    if (!log) return C300X_INPUT_FILTER_UNKNOWN;
    snprintf(api, sizeof(api), "iptables -A INPUT -p tcp --dport %u -j ACCEPT\n", ports->api);
    snprintf(rtsp, sizeof(rtsp), "iptables -A INPUT -p tcp --dport %u -j ACCEPT\n", ports->rtsp);
    snprintf(udp, sizeof(udp), "iptables -A INPUT -p udp --dport %u -j ACCEPT\n", ports->rtp);
    ports->api_ok = ports->rtsp_ok = ports->udp_ok = 0;
    while (fgets(line, sizeof(line), log)) {
        if (!strcmp(line, api)) ports->api_ok = 1;
        if (!strcmp(line, rtsp)) ports->rtsp_ok = 1;
        if (!strcmp(line, udp)) ports->udp_ok = 1;
    }
    fclose(log);
    return C300X_INPUT_FILTER_ON;
}
