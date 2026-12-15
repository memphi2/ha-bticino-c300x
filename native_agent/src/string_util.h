#ifndef C300X_STRING_UTIL_H
#define C300X_STRING_UTIL_H

#include <stddef.h>

int constant_time_equal(const char *left, size_t left_len, const char *right);

void c300x_copy_string(char *dest, size_t dest_len, const char *value);
int c300x_join_path(char *dest, size_t dest_len, const char *path, const char *name);
int c300x_join_suffix(char *dest, size_t dest_len, const char *base, const char *suffix);
int c300x_appendf(char *dest, size_t dest_len, size_t *used, const char *format, ...);
/* Cuts white space off both ends in place; returns the first kept character. */
const char *c300x_trim_ascii(char *value);
/* Overwrites secrets in a way the compiler may not drop. */
void secure_zero(void *ptr, size_t len);

#endif
