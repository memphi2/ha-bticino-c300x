#include "smartphone_route.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MARKER "# c300x smartphone + Home Assistant\n"
#define MAX_ALIASES 16

struct span { const char *p; size_t n; };

static int equal(struct span a, struct span b)
{
    return a.n == b.n && memcmp(a.p, b.p, a.n) == 0;
}

static int plain(struct span a)
{
    static const char chars[] = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-";
    return a.n && strspn(a.p, chars) >= a.n;
}

static void blanks(const char **at, const char *end)
{
    while (*at < end && (**at == ' ' || **at == '\t')) (*at)++;
}

static int uri(const char **at, const char *end, struct span *value)
{
    blanks(at, end);
    if (end - *at < 7 || memcmp(*at, "<sip:", 5) != 0) return 0;
    const char *start = *at + 5;
    const char *close = memchr(start, '>', (size_t)(end - start));
    if (!close || close == start) return 0;
    *value = (struct span){start, (size_t)(close - start)};
    *at = close + 1;
    blanks(at, end);
    return 1;
}

static int local(struct span a, const char *domain)
{
    const char *sep = memchr(a.p, '@', a.n);
    return sep && plain((struct span){a.p, (size_t)(sep - a.p)}) &&
        equal((struct span){sep + 1, a.n - (size_t)(sep + 1 - a.p)}, (struct span){domain, strlen(domain)});
}

static int ha_user(struct span a)
{
    return a.n > 13 && (!memcmp(a.p, "homeassistant@", 14) || !memcmp(a.p, "homeassistant-", 14));
}

static int upstream(struct span a)
{
    static const char tls[] = ";transport=tls";
    if (a.n <= sizeof(tls)-1 || memcmp(a.p + a.n - (sizeof(tls)-1), tls, sizeof(tls)-1)) return 0;
    a.n -= sizeof(tls)-1;
    const char *port = memchr(a.p, ':', a.n);
    if (port) {
        size_t digits = a.n - (size_t)(port + 1 - a.p);
        if (!digits || digits > 5 || strspn(port + 1, "0123456789") != digits ||
            strtoul(port + 1, NULL, 10) == 0 || strtoul(port + 1, NULL, 10) > 65535) return 0;
        a.n = (size_t)(port - a.p);
    }
    return plain(a);
}

int c300x_smartphone_route_marked(const char *text)
{
    for (const char *p = text; p && (p = strstr(p, MARKER)); p++) {
        if (p == text || p[-1] == '\n') return 1;
    }
    return 0;
}

/* Undo only the two spans we inserted. A changed phone upstream does not
 * prevent removal, and the current phone mapping (not a backup) survives. */
static int undo(const char *text, size_t size, const char *domain, const char *suffix, size_t suffix_n,
                char **replacement)
{
    const char *mark = strstr(text, MARKER);
    if (!mark || (mark != text && mark[-1] != '\n') || strstr(mark + sizeof(MARKER)-1, MARKER)) return -1;
    const char *row = mark + sizeof(MARKER)-1;
    const char *end = strchr(row, '\n');
    if (!end) end = text + size;
    while (end > row && (end[-1] == '\r' || end[-1] == ' ' || end[-1] == '\t')) end--;
    const char *p = row;
    struct span key;
    if (!uri(&p, end, &key) || !local(key, domain) || key.n < 8 || memcmp(key.p, "alluser@", 8) ||
        (size_t)(end - p) < suffix_n || memcmp(end - suffix_n, suffix, suffix_n)) return -1;
    if (replacement) {
        size_t before = (size_t)(mark - text), body = (size_t)(end - row) - suffix_n;
        char *out = malloc(size - (sizeof(MARKER)-1) - suffix_n + 1);
        if (!out) return -1;
        memcpy(out, text, before);
        memcpy(out + before, row, body);
        memcpy(out + before + body, end, (size_t)(text + size - end) + 1);
        *replacement = out;
    }
    return 1;
}

int c300x_smartphone_route(const char *text, size_t size, const char *domain,
                           const char *ha_aor, int desired, char **replacement)
{
    struct span targets[MAX_ALIASES], mapped[MAX_ALIASES];
    size_t nt = 0, nm = 0;
    const char *row = NULL, *tail = NULL, *marker = NULL;
    char suffix[280];
    int suffix_n = snprintf(suffix, sizeof(suffix), ", <sip:%s>", ha_aor);
    struct span ha = {ha_aor, strlen(ha_aor)};
    if (replacement) *replacement = NULL;
    if (!text || strlen(text) != size || !plain((struct span){domain, strlen(domain)}) ||
        !local(ha, domain) || suffix_n < 0 || (size_t)suffix_n >= sizeof(suffix)) return -1;
    if (desired == 0 && c300x_smartphone_route_marked(text)) {
        return undo(text, size, domain, suffix, (size_t)suffix_n, replacement);
    }

    for (const char *line = text; *line;) {
        const char *next = strchr(line, '\n');
        next = next ? next + 1 : text + size;
        const char *p = line, *end = next;
        while (end > line && (end[-1] == '\n' || end[-1] == '\r')) end--;
        blanks(&p, end);
        if (p != end && *p == '#') {
            if (equal((struct span){line, (size_t)(next-line)}, (struct span){MARKER, sizeof(MARKER)-1})) {
                if (marker) return -1;
                marker = line;
            }
        } else if (p != end) {
            struct span key, target;
            if (!uri(&p, end, &key) || !local(key, domain) || ha_user(key)) return -1;
            if (key.n > 8 && !memcmp(key.p, "alluser@", 8)) {
                if (row) return -1;
                row = line;
                for (;;) {
                    if (!uri(&p, end, &target) || !local(target, domain)) return -1;
                    if (equal(target, ha)) {
                        if (p != end || !marker || marker + sizeof(MARKER)-1 != row) return -1;
                    } else {
                        if (nt == MAX_ALIASES || equal(target, key) || ha_user(target)) return -1;
                        for (size_t i = 0; i < nt; i++) if (equal(targets[i], target)) return -1;
                        targets[nt++] = target;
                    }
                    if (p == end) break;
                    if (*p++ != ',') return -1;
                }
                tail = end;
                while (tail > row && (tail[-1] == ' ' || tail[-1] == '\t')) tail--;
            } else {
                if (nm == MAX_ALIASES || !uri(&p, end, &target) || p != end || !upstream(target)) return -1;
                mapped[nm++] = key;
            }
        }
        line = next;
    }
    if (!nt || !row || !tail || (marker && (marker + sizeof(MARKER)-1 != row ||
        tail - row < suffix_n || memcmp(tail - suffix_n, suffix, (size_t)suffix_n)))) return -1;
    /* Each phone destination must have its own, unambiguous TLS mapping.
     * The HA destination must have none: only its local REGISTER can resolve it. */
    for (size_t i = 0; i < nt; i++) {
        size_t matches = 0;
        for (size_t j = 0; j < nm; j++) matches += equal(targets[i], mapped[j]);
        if (matches != 1) return -1;
    }
    int enabled = marker != NULL;
    if (replacement && desired == 1 && !enabled) {
        size_t added = sizeof(MARKER)-1 + (size_t)suffix_n;
        if (size + added > 8192) return -1;
        char *out = malloc(size + added + 1);
        if (!out) return -1;
        size_t before = (size_t)(row - text);
        size_t body = (size_t)(tail - row);
        char *q = out;
        memcpy(q, text, before); q += before;
        memcpy(q, MARKER, sizeof(MARKER)-1); q += sizeof(MARKER)-1;
        memcpy(q, row, body); q += body;
        memcpy(q, suffix, (size_t)suffix_n); q += suffix_n;
        memcpy(q, tail, (size_t)(text + size - tail) + 1);
        *replacement = out;
    }
    return enabled;
}
