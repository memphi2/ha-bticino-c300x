/* A config file written by 3.1.0 names keys this agent no longer has.
 * load <file>: it loads, and loading asks for no save.
 * save <file>: load, then save it as the next config change would. */
#include "../src/c300x_agent.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(int argc, char **argv)
{
    struct c300x_config *config = calloc(1, sizeof(*config));
    char error[C300X_MAX_ERROR_LEN] = "";
    int changed = 0;

    if (argc != 3 || config == NULL) {
        return 2;
    }
    if (!c300x_load_config(argv[2], config, error, sizeof(error))) {
        printf("load_failed %s\n", error);
        free(config);
        return 1;
    }
    if (config->config_migrated || config->station_id[0] == '\0') {
        printf("start_would_save\n");
        free(config);
        return 1;
    }
    if (strcmp(argv[1], "save") == 0
        && !c300x_save_config_if_changed(config, error, sizeof(error), &changed)) {
        printf("save_failed %s\n", error);
        free(config);
        return 1;
    }
    printf("ok changed=%d\n", changed);
    free(config);
    return 0;
}
