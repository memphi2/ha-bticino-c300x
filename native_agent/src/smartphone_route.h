#ifndef C300X_SMARTPHONE_ROUTE_H
#define C300X_SMARTPHONE_ROUTE_H

#include <stddef.h>

/* -1: not a recognized phone route, 0: phone only, 1: our extra local
 * target. With desired >= 0, allocate replacement only if a change is needed.
 * The return value describes the original text. */
int c300x_smartphone_route(const char *text, size_t size, const char *domain,
                           const char *ha_aor, int desired, char **replacement);
int c300x_smartphone_route_marked(const char *text);

#endif
