/* A config differing only in wifi.powerSave is a different persisted config. */
#include "../src/c300x_agent.h"

#include <assert.h>
#include <stdio.h>

int main(void)
{
    static struct c300x_config left, right;
    c300x_default_config(&left);
    right = left;
    assert(c300x_config_persisted_equal(&left, &right));
    assert(left.wifi_power_save == 1);
    right.wifi_power_save = 0;
    assert(!c300x_config_persisted_equal(&left, &right));
    assert(!c300x_config_persisted_equal(&right, &left));
    puts("ok");
    return 0;
}
