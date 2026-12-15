#include "intercom_frame.h"

#include <stdlib.h>
#include <string.h>

#define FRAME_LEN 64
#define DIGITS "0123456789"

/* A run of digits that fits out, at least one; with level, also one
 * #<digits> behind it (the where of a unit on the public riser). */
static int take(const char **at, char *out, size_t out_len, int level)
{
    size_t length = strspn(*at, DIGITS), extra;

    if (level && length > 0 && (*at)[length] == '#' && (extra = strspn(*at + length + 1, DIGITS)) > 0) {
        length += 1 + extra;
    }
    if (length == 0 || length >= out_len) {
        return 0;
    }
    memcpy(out, *at, length);
    out[length] = '\0';
    *at += length;
    return 1;
}

static int take_number(const char **at, int *out)
{
    char text[4];

    if (!take(at, text, sizeof(text), 0)) {
        return 0;
    }
    *out = atoi(text);
    return 1;
}

int c300x_intercom_parse(const char *text, struct c300x_intercom_bus_frame *frame)
{
    const char *at = text;

    memset(frame, 0, sizeof(*frame));
    if (text == NULL || strlen(text) >= FRAME_LEN || strncmp(at, "*8*", 3) != 0) {
        return 0;
    }
    at += 3;
    if (!take_number(&at, &frame->what) || *at != '#') return 0;
    at++;
    if (!take_number(&at, &frame->kind) || *at != '#') return 0;
    at++;
    if (!take_number(&at, &frame->mode)) return 0;
    if (*at == '#') {
        at++;
        if (!take(&at, frame->head, sizeof(frame->head), 0)) return 0;
    }
    if (*at != '*') return 0;
    at++;
    if (!take(&at, frame->tail, sizeof(frame->tail), 1)) return 0;
    return strcmp(at, "##") == 0;
}

int c300x_intercom_bus_kind(int kind)
{
    return kind == 6 || kind == 7 || kind == 14;
}

int c300x_intercom_placeholder(const struct c300x_intercom_bus_frame *frame)
{
    return strcmp(frame->head, frame->kind == 6 || frame->kind == 7 ? "125" : "21") == 0;
}

int c300x_intercom_start_frame(const char *frame)
{
    return frame != NULL && (strncmp(frame, "*8*1#6#", 7) == 0 || strncmp(frame, "*8*1#7#", 7) == 0
        || strncmp(frame, "*8*1#14#", 8) == 0);
}
