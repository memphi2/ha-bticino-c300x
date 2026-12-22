#ifndef C300X_HTTP_MQTT_SETTINGS_H
#define C300X_HTTP_MQTT_SETTINGS_H

struct agent_runtime;
struct c300x_config;
struct request;

void handle_mqtt_status(
    int client_fd,
    const struct c300x_config *config,
    const struct agent_runtime *runtime
);
int flexisip_restart_marker_present(void);
int flexisip_backup_marker_present(void);
const char *flexisip_reference_state(void);
void handle_legacy_mqtt_status(
    int client_fd,
    const struct c300x_config *config
);
void handle_legacy_mqtt_post(
    int client_fd,
    struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
);
void handle_mqtt_migrate_legacy_post(
    int client_fd,
    struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
);
void handle_mqtt_post(
    int client_fd,
    struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
);

#endif
