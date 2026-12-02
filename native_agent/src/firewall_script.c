#include "firewall_script.h"

#include <string.h>

/* Bytes of one line, without its newline and trailing blanks. A \r is no
 * blank to the shell: it is part of a word. */
static size_t trimmed_len(const char *line, size_t len)
{
    while (len > 0 && (line[len - 1] == ' ' || line[len - 1] == '\t')) {
        len--;
    }
    return len;
}

static int line_is(const char *line, size_t len, const char *literal)
{
    return trimmed_len(line, len) == strlen(literal) && memcmp(line, literal, strlen(literal)) == 0;
}

enum c300x_input_filter c300x_firewall_script_input(const char *content, size_t len)
{
    size_t start = 0;

    if (content == NULL) {
        return C300X_INPUT_FILTER_UNKNOWN;
    }
    /* The shells drop or stop at NUL bytes in different ways. */
    if (memchr(content, '\0', len) != NULL) {
        return C300X_INPUT_FILTER_ON;
    }
    while (start < len) {
        const char *line = content + start;
        const char *newline = memchr(line, '\n', len - start);
        size_t line_len = newline != NULL ? (size_t)(newline - line) : len - start;
        size_t lead = 0;

        if (start == 0 && line_len >= 2 && line[0] == '#' && line[1] == '!') {
            /* Another interpreter could run anything with this file. */
            if (!line_is(line, line_len, "#!/bin/sh") && !line_is(line, line_len, "#!/bin/bash")) {
                return C300X_INPUT_FILTER_ON;
            }
        } else {
            while (lead < line_len && (line[lead] == ' ' || line[lead] == '\t')) {
                lead++;
            }
            /* Only blank lines and comments: no command, no open quote. */
            if (lead < line_len && line[lead] != '#') {
                return C300X_INPUT_FILTER_ON;
            }
        }
        start += line_len + 1;
    }
    return C300X_INPUT_FILTER_OFF;
}
