/* Prints whether the managed block in a boot script read from stdin (NUL
 * bytes included) is reached for the ports 8091 (API), 6554 (RTSP) and
 * 40004 (talkback), as the agent writes their rules: 1, 0 or -1.
 * Usage: firewall-block 4|6 */
#include <stdio.h>
#include <string.h>

#include "../src/firewall_block.h"

int main(int argc, char **argv)
{
    static char content[65536];
    static const unsigned ports[] = {8091, 6554, 40004};
    static const char *const rules4[] = {
        "iptables -A INPUT -p tcp --dport 8091 -j ACCEPT",
        "iptables -A INPUT -p tcp --dport 6554 -j ACCEPT",
        "iptables -A INPUT -p udp --dport 40004 -j ACCEPT",
    };
    static const char *const rules6[] = {
        "ip6tables -I INPUT 1 -p tcp --dport 8091 -j ACCEPT",
        "ip6tables -I INPUT 1 -p tcp --dport 6554 -j ACCEPT",
        "ip6tables -I INPUT 1 -p udp --dport 40004 -j ACCEPT",
    };
    size_t len;
    int ipv6;

    if (argc != 2) {
        return 2;
    }
    ipv6 = strcmp(argv[1], "6") == 0;
    len = fread(content, 1, sizeof(content) - 1, stdin);
    if (ferror(stdin)) {
        return 2;
    }
    printf("%d\n", c300x_firewall_block_reached(
        content,
        len,
        ipv6 ? "# c300x-native-agent ipv6 firewall begin" : "# c300x-native-agent firewall begin",
        ipv6 ? "# c300x-native-agent ipv6 firewall end" : "# c300x-native-agent firewall end",
        ipv6 ? "ip6tables" : "iptables",
        ports,
        sizeof(ports) / sizeof(ports[0]),
        ipv6 ? rules6 : rules4,
        3
    ));
    return 0;
}
