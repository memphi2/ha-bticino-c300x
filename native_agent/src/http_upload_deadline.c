#include "http_upload_deadline.h"
#include "http_auth.h"
#include "http_update.h"
#include <stdlib.h>
#include <string.h>

int c300x_http_upload_deadline_allowed(const struct c300x_config *config, const char *buffer, size_t used)
{
    static const char method[] = "POST ";
    struct parsed {
        struct request request;
        char copy[REQUEST_BUFFER_SIZE];
    } *parsed;

    if (config == NULL || used >= REQUEST_BUFFER_SIZE
        || (used >= sizeof(method) - 1 && memcmp(buffer, method, sizeof(method) - 1) != 0)) {
        return -1;
    }
    if (strstr(buffer, "\r\n\r\n") == NULL) {
        return 0;
    }
    /* Parsed as the route sees it, from a copy (parsing may leave NULs in
     * what it reads) on the heap (too big for the stack). */
    parsed = malloc(sizeof(*parsed));
    if (parsed == NULL) {
        return -1;
    }
    memcpy(parsed->copy, buffer, used + 1);
    int allowed = parse_request(parsed->copy, &parsed->request)
        && strcmp(parsed->request.method, "POST") == 0
        && strcmp(parsed->request.path, C300X_UPDATE_FILE_PATH) == 0
        && api_request_authorized(config, &parsed->request)
        && maintenance_authorized(config, &parsed->request);
    free(parsed);
    return allowed ? 1 : -1;
}
