#ifndef C300X_HTTP_UPLOAD_DEADLINE_H
#define C300X_HTTP_UPLOAD_DEADLINE_H

#include <stddef.h>

struct c300x_config;

/* Whether a partly received API request is an update file chunk that may
 * read on past the normal deadline: 0 while its header block is incomplete,
 * 1 once it is complete and passes both gates of the route (API and
 * maintenance), -1 for anything else. buffer ends with a NUL at used. */
int c300x_http_upload_deadline_allowed(const struct c300x_config *config, const char *buffer, size_t used);

#endif
