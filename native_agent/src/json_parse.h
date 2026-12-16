#ifndef C300X_JSON_PARSE_H
#define C300X_JSON_PARSE_H

#include <stddef.h>

int c300x_json_decode_string(const char *value, const char *end,
    char *out, size_t capacity, const char **after);
const char *c300x_json_skip_value(const char *value, const char *end);
int c300x_json_find_member(const char *start, const char *end,
    const char *key, const char **value);
/* For a validated document: 1 once, 0 missing, -1 duplicate. */
int c300x_json_unique_member(const char *start, const char *end,
    const char *key, const char **value);
int c300x_json_object_valid(const char *body);

#endif
