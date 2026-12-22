#ifndef C300X_FIREWALL_FILE_H
#define C300X_FIREWALL_FILE_H

#include <stddef.h>

/* A vendor firewall script, whole. Nonzero on success, also without a file. */
int c300x_firewall_read_file(const char *path, char *buffer, size_t buffer_len, int *exists);

#endif
