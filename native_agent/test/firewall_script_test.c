/* Prints whether a firewall boot script read from stdin (NUL bytes
 * included) may filter input traffic: off, on or unknown. */
#include <stdio.h>
#include <stdlib.h>

#include "../src/firewall_script.h"

int main(void)
{
    static char content[65536];
    size_t len = fread(content, 1, sizeof(content) - 1, stdin);

    if (ferror(stdin)) {
        return 2;
    }
    content[len] = '\0';
    printf("%s\n", c300x_input_filter_name(c300x_firewall_script_input(content, len)));
    return 0;
}
