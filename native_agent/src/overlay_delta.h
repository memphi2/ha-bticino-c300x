#ifndef C300X_OVERLAY_DELTA_H
#define C300X_OVERLAY_DELTA_H

#include <stddef.h>

/* A patch as the changes it makes to the station's original: the overlay
 * keeps only these, never a copy of the original.
 *
 * The edit is a list of steps over the original: 'C' n keeps the next n bytes
 * of it, 'S' n leaves them out, 'I' n inserts the n bytes that follow. Each
 * count is four bytes, high byte first. Files of the same length are compared
 * byte for byte, others line by line. */

/* 1 with the edit in *edit (to free); 0 when the changes are too many to find. */
int c300x_overlay_delta_make(const unsigned char *original, size_t original_len,
    const unsigned char *patched, size_t patched_len, unsigned char **edit, size_t *edit_len);

/* 1 with the file in *patched (to free, NUL after its end); 0 when the edit
 * does not fit the original or does not give patched_len bytes. */
int c300x_overlay_delta_apply(const unsigned char *original, size_t original_len,
    const unsigned char *edit, size_t edit_len, size_t patched_len, unsigned char **patched);

#endif
