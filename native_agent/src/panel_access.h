#ifndef C300X_PANEL_ACCESS_H
#define C300X_PANEL_ACCESS_H

#include "http_request.h"
#include "panel_upload.h"

#include <stddef.h>

/* What the smart home panel may run, who may drive it and what it is given. */

/* PATH, HOME, LANG, TZ, the theme and the end of the list. */
#define C300X_PANEL_ENV_MAX 6
#define C300X_PANEL_THEME_KEY "C300X_PANEL_THEME="

struct c300x_livecam;

/* The one program this agent runs: the SHA-256 that panel/build-lock.json
 * names, compiled in. NULL when the build had no such lock: no panel then. */
const char *c300x_panel_pinned_sha256(void);
/* Nonzero if the program in place is that one. */
int c300x_panel_pinned_binary(struct c300x_panel_upload *upload);
/* Nonzero with the API token; otherwise answers 401, also in no-auth mode. */
int c300x_panel_bearer(const struct c300x_livecam *livecam, int fd, const struct request *request);
/* The program's whole environment, NULL-terminated: env points into the
 * agent's own and into theme, which gets C300X_PANEL_THEME=<name>. */
void c300x_panel_session_env(char *env[C300X_PANEL_ENV_MAX], char *theme, size_t theme_size, const char *name);

#endif
