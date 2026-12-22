#ifndef C300X_HTTP_SETTINGS_H
#define C300X_HTTP_SETTINGS_H

#include <stdint.h>

struct agent_runtime;
struct c300x_config;
struct request;

void handle_auth_config_get(
    int client_fd,
    const struct c300x_config *config,
    const struct request *request
);
int json_optional_port(const char *body, const char *field, uint16_t *out);
void handle_auth_config_post(
    int client_fd,
    struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
);

#endif
