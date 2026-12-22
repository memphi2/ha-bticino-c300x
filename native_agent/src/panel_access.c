#include "panel_access.h"
#include "http_auth.h"
#include "http_response.h"
#include "livecam.h"

#include <stdio.h>
#include <string.h>

/* The Makefile passes the lock's digest; a host test build may name its own. */
#ifndef C300X_PANEL_SHA256
#define C300X_PANEL_SHA256 ""
#endif

extern char **environ;

const char *c300x_panel_pinned_sha256(void)
{
    static const char pinned[] = C300X_PANEL_SHA256;

    return sizeof(pinned) == 65 && strspn(pinned, "0123456789abcdef") == 64 ? pinned : NULL;
}

int c300x_panel_pinned_binary(struct c300x_panel_upload *upload)
{
    const char *binary = c300x_panel_binary(upload), *pinned = c300x_panel_pinned_sha256();

    return binary != NULL && pinned != NULL && strcmp(binary, pinned) == 0;
}

/* Uploading, switching on, running the program and playing sound take the
 * API token, also where the agent otherwise runs without one. */
int c300x_panel_bearer(const struct c300x_livecam *livecam, int fd, const struct request *request)
{
    if (livecam->config != NULL && api_bearer_authorized(livecam->config, request)) return 1;
    send_response(fd, 401, "Unauthorized", "{\"ok\":false,\"error\":\"unauthorized\"}\n",
        "WWW-Authenticate: Bearer\r\n");
    return 0;
}

/* Not the agent's environment, which holds its token and settings: only the
 * few variables a program expects. Names, not patterns, so no secret comes
 * along under another name. */
void c300x_panel_session_env(char *env[C300X_PANEL_ENV_MAX], char *theme, size_t theme_size, const char *name)
{
    static const char *const keep[] = {"PATH=", "HOME=", "LANG=", "TZ="};
    size_t used = 0;

    for (size_t k = 0; k < sizeof(keep) / sizeof(keep[0]); k++) {
        for (char **entry = environ; *entry != NULL; entry++) {
            if (strncmp(*entry, keep[k], strlen(keep[k])) == 0) {
                env[used++] = *entry;
                break;
            }
        }
    }
    snprintf(theme, theme_size, "%s%s", C300X_PANEL_THEME_KEY, name);
    env[used++] = theme;
    env[used] = NULL;
}
