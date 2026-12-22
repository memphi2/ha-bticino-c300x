#ifndef C300X_HTTP_VIDEO_STATUS_H
#define C300X_HTTP_VIDEO_STATUS_H

struct agent_runtime;
struct c300x_config;
struct request;

void handle_doorbell_snapshot(int client_fd, const struct request *request);
void handle_doorbell_video_get(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime
);
void handle_home_call_get(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime
);

#endif
