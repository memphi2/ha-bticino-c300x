#ifndef C300X_OVERLAY_MOUNT_H
#define C300X_OVERLAY_MOUNT_H

#include "overlay_image.h"

/* The mounts below the overlay, all in one folder on a tmpfs:
 *   stock/        a plain bind mount of /, which shows the originals
 *   live/<key>    the patched file or folder that covers its original
 * With C300X_OVERLAY_EMULATE=1 (tests without mount rights) covering moves the
 * original into stock/<key> and puts the patched content in its place. */

const char *c300x_overlay_run_dir(void);
/* A short file name for a target: its last part and a hash of the whole. */
int c300x_overlay_key(const char *target, char *out, size_t out_len);
int c300x_overlay_mount_prepare(void);
int c300x_overlay_mount_stock(const char *target, char *out, size_t out_len);
/* Where the original lies while a patch lies over target. */
int c300x_overlay_mount_original(const char *target, char *out, size_t out_len);
int c300x_overlay_mount_covered(const char *target);
/* The originals are the ones the image was made for. */
int c300x_overlay_mount_matches(const struct c300x_overlay_image *image);
int c300x_overlay_mount_cover(const struct c300x_overlay_image *image);
int c300x_overlay_mount_uncover(const char *target);
/* What the patched content takes in memory, in bytes; -1 when it cannot be read. */
long long c300x_overlay_ram_bytes(void);

#endif
