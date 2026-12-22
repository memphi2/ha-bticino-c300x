#include "firewall_routes.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int port_value(const char *text, uint16_t *port)
{
    char *end;
    long value = strtol(text, &end, 10);

    if (text[0] < '0' || text[0] > '9' || *end != '\0' || value < 1 || value > 65535) {
        return 0;
    }
    *port = (uint16_t)value;
    return 1;
}

int c300x_firewall_cli(int argc, char **argv)
{
    static struct c300x_config config;
    char state[32] = "";
    int exists = 0, changed = 0;

    if (argc != 4 || strlen(argv[0]) >= sizeof(config.maintenance_firewall_path)
        || !port_value(argv[1], &config.api_port) || !port_value(argv[2], &config.video_rtsp_port)
        || (strcmp(argv[3], "0") != 0 && strcmp(argv[3], "1") != 0)) {
        fprintf(stderr, "usage: --firewall-bootstrap <boot script> <api port> <rtsp port> <media 0|1>\n");
        return 2;
    }
    snprintf(config.maintenance_firewall_path, sizeof(config.maintenance_firewall_path), "%s", argv[0]);
    config.video_enabled = argv[3][0] == '1';
    /* Every supported firmware has the boot script; the installer runs this
     * only where it is. */
    if (c300x_firewall_apply(&c300x_firewall_ipv4, &config, &exists, &changed, state, sizeof(state))) {
        printf("changed_files=%d\n", changed);
        return 0;
    }
    fprintf(stderr, "firewall: %s\n", state[0] != '\0' ? state : "failed");
    return 1;
}
