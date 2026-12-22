#include "overlay_delta.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static unsigned char *read_all(const char *path, size_t *len)
{
    FILE *file = fopen(path, "rb");
    unsigned char *data;
    long size;

    if (file == NULL || fseek(file, 0, SEEK_END) != 0 || (size = ftell(file)) < 0 || fseek(file, 0, SEEK_SET) != 0) {
        exit(2);
    }
    *len = (size_t)size;
    if ((data = malloc(*len + 1)) == NULL || fread(data, 1, *len, file) != *len) {
        exit(2);
    }
    fclose(file);
    return data;
}

/* Prints the size of the edit from argv[1] to argv[2], or "none"; writes the
 * edit to argv[3] when given. */
int main(int argc, char **argv)
{
    unsigned char *original, *patched, *edit, *built;
    size_t original_len, patched_len, edit_len;
    FILE *out;

    if (argc != 3 && argc != 4) {
        return 2;
    }
    original = read_all(argv[1], &original_len);
    patched = read_all(argv[2], &patched_len);
    if (!c300x_overlay_delta_make(original, original_len, patched, patched_len, &edit, &edit_len)) {
        puts("none");
        return 0;
    }
    if (!c300x_overlay_delta_apply(original, original_len, edit, edit_len, patched_len, &built)
        || memcmp(built, patched, patched_len) != 0) {
        puts("mismatch");
        return 1;
    }
    if (argc == 4 && ((out = fopen(argv[3], "wb")) == NULL || fwrite(edit, 1, edit_len, out) != edit_len
            || fclose(out) != 0)) {
        return 2;
    }
    printf("%zu\n", edit_len);
    return 0;
}
