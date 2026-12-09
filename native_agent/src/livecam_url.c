#include "livecam_url.h"

#include <arpa/inet.h>
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* %41 to A; a wrong escape stays as it is. */
static void unescape(char *text)
{
    char *out = text;

    for (; *text != '\0'; text++) {
        if (text[0] == '%' && isxdigit((unsigned char)text[1]) && isxdigit((unsigned char)text[2])) {
            char digits[3] = {text[1], text[2], '\0'};
            *out++ = (char)strtol(digits, NULL, 16);
            text += 2;
        } else {
            *out++ = *text;
        }
    }
    *out = '\0';
}

int c300x_livecam_parse_url(const char *url, struct c300x_livecam_target *target)
{
    const char *slash, *at, *colon;
    struct in_addr address;
    size_t len = strlen(url);
    char authority[128];

    target->secure = strncmp(url, "rtsps://", 8) == 0;
    if ((!target->secure && strncmp(url, "rtsp://", 7) != 0) || len >= C300X_LIVECAM_URL_LEN) {
        return 0;
    }
    const char *rest = url + (target->secure ? 8 : 7);
    for (size_t i = 0; i < len; i++) {
        /* Nothing that would end a request line or a header. */
        if (url[i] <= ' ' || url[i] > '~' || url[i] == '"' || url[i] == '\\') {
            return 0;
        }
    }
    slash = strchr(rest, '/');
    if (slash == NULL || slash == rest || (size_t)(slash - rest) >= sizeof(authority)) {
        return 0;
    }
    memcpy(authority, rest, (size_t)(slash - rest));
    authority[slash - rest] = '\0';
    at = strrchr(authority, '@');
    target->user[0] = '\0';
    if (at != NULL) {
        if ((size_t)(at - authority) >= sizeof(target->user) || memchr(authority, ':', (size_t)(at - authority)) == NULL) {
            return 0;
        }
        memcpy(target->user, authority, (size_t)(at - authority));
        target->user[at - authority] = '\0';
        unescape(target->user);
    }
    at = at != NULL ? at + 1 : authority;
    colon = strchr(at, ':');
    target->port = target->secure ? 322 : 554;
    if (colon != NULL) {
        char *end;
        long port = strtol(colon + 1, &end, 10);
        if (end == colon + 1 || *end != '\0' || port < 1 || port > 65535) {
            return 0;
        }
        target->port = (int)port;
    }
    len = colon != NULL ? (size_t)(colon - at) : strlen(at);
    if (len == 0 || len >= sizeof(target->host)) {
        return 0;
    }
    memcpy(target->host, at, len);
    target->host[len] = '\0';
    snprintf(target->path, sizeof(target->path), "%s", slash);
    return inet_pton(AF_INET, target->host, &address) == 1;
}

int c300x_livecam_url_valid(const char *url)
{
    struct c300x_livecam_target target;
    return c300x_livecam_parse_url(url, &target);
}
