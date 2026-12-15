#include "http_wifi.h"

#include "device_detect.h"
#include "http_util.h"
#include "json_util.h"
#include "wifi_worker.h"

#include <stdio.h>
#include <string.h>

static void send_status(int fd, const struct c300x_config *config, const struct c300x_wifi_link *link)
{
    char facts[512], body[640];
    if (!c300x_wifi_link_json(link, "", facts, sizeof(facts))) {
        c300x_http_send_json(fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"wifi_status_failed\"}\n");
        return;
    }
    snprintf(body, sizeof(body), "{\"ok\":true,\"power_save_setting\":%s,%s}\n",
        config->wifi_power_save ? "true" : "false", facts);
    c300x_http_send_json(fd, 200, "OK", body);
}

int c300x_http_wifi_route(struct c300x_config *config, int fd, const struct request *request)
{
    struct c300x_wifi_link link;
    char error[C300X_MAX_ERROR_LEN];
    int enabled, changed;

    if (strcmp(request->path, "/api/v1/wifi") != 0) return 0;
    if (strcmp(request->method, "GET") == 0) {
        c300x_wifi_snapshot(&link);
        c300x_wifi_request_read();
        send_status(fd, config, &link);
    } else if (strcmp(request->method, "POST") != 0) {
        c300x_http_send_json(fd, 405, "Method Not Allowed", "{\"ok\":false,\"error\":\"method_not_allowed\"}\n");
    } else if (!c300x_device_identity_allows_writes()) {
        c300x_http_send_json(fd, 409, "Conflict", "{\"ok\":false,\"error\":\"device_model_incompatible\"}\n");
    } else if (!c300x_json_bool_field(request->body, "power_save", &enabled)) {
        c300x_http_send_json(fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_power_save\"}\n");
    } else if (!c300x_save_wifi_power_save(config, enabled, error, sizeof(error), &changed)) {
        c300x_http_send_json(fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"config_save_failed\"}\n");
    } else if (!c300x_wifi_request_power_save(enabled)) {
        /* Saved and queued all the same: the next request that starts the
         * worker, such as the regular check under false, applies it. */
        c300x_http_send_json(fd, 503, "Service Unavailable", "{\"ok\":false,\"error\":\"wifi_worker_unavailable\"}\n");
    } else {
        /* The worker writes it; a failed write stays saved and the regular
         * check retries the off setting. */
        c300x_wifi_snapshot(&link);
        send_status(fd, config, &link);
    }
    return 1;
}
