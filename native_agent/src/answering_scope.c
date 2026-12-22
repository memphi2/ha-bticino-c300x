#include "answering_scope.h"
#include "device_profile.h"
#include "http_util.h"

#include <string.h>

static int starts_with(const char *text, const char *prefix)
{
    return strncmp(text, prefix, strlen(prefix)) == 0;
}

int c300x_answering_route_refused(int client_fd, const struct request *request)
{
    const char *path = request->path;
    if (strcmp(path, "/api/v1/answering-machine") && !starts_with(path, "/api/v1/answering-machine/")
        && strcmp(path, "/api/v1/memos") && !starts_with(path, "/api/v1/memos/voice/")
        && strcmp(path, "/api/v1/memos/actions/delete")
        && strcmp(path, "/api/v1/memos/text/actions/create"))
        return 0;
    if (!c300x_device_answering_machine()) {
        c300x_http_send_json(client_fd, 409, "Conflict",
            "{\"ok\":false,\"error\":\"" C300X_ANSWERING_UNSUPPORTED_MODEL "\"}\n");
    } else if (strcmp(request->method, "POST") == 0 && !c300x_device_identity_allows_writes()) {
        c300x_http_send_json(client_fd, 409, "Conflict", "{\"ok\":false,\"error\":\"device_model_incompatible\"}\n");
    } else {
        return 0;
    }
    return 1;
}
