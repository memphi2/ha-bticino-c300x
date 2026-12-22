#include "firewall_file.h"

#include <errno.h>
#include <stdio.h>

int c300x_firewall_read_file(const char *path, char *buffer, size_t buffer_len, int *exists)
{
    FILE *file;
    size_t read_len;
    int ok;

    if (exists != NULL) {
        *exists = 0;
    }
    if (buffer_len == 0) {
        return 0;
    }
    buffer[0] = '\0';
    file = fopen(path, "rb");
    if (file == NULL) {
        return errno == ENOENT;
    }
    if (exists != NULL) {
        *exists = 1;
    }
    read_len = fread(buffer, 1, buffer_len - 1, file);
    buffer[read_len] = '\0';
    ok = !ferror(file) && (read_len < buffer_len - 1 || fgetc(file) == EOF);
    fclose(file);
    return ok;
}
