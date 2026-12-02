/* Prints whether the managed block in a boot script read from stdin (NUL
 * bytes included) is reached for the default ports 8091, 6554 and 40004:
 * 1, 0 or -1. Usage: firewall-block 4|6 */
#include <stdio.h>
#include <string.h>

#include "../src/firewall_block.h"

int main(int argc, char **argv)
{
    static char content[65536];
    static const unsigned ports[] = {8091, 6554, 40004};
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
        ipv6,
        ports,
        sizeof(ports) / sizeof(ports[0])
    ));
    return 0;
}
