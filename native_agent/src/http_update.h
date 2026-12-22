#ifndef C300X_HTTP_UPDATE_H
#define C300X_HTTP_UPDATE_H

#define C300X_UPDATE_FILE_PATH "/api/v1/maintenance/update/file"

struct agent_runtime;
struct c300x_config;
struct request;

void handle_agent_update_status(
    int client_fd,
    const struct c300x_config *config,
    const struct request *request
);
void handle_agent_update_prepare(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
);
void handle_agent_update_file(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
);
void handle_agent_update_apply(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
);
void handle_config_normalize(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
);

#endif
