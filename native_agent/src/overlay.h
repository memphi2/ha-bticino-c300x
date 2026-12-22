#ifndef C300X_OVERLAY_H
#define C300X_OVERLAY_H

#include <stddef.h>

/* Patches of the station's own files, without writing to its root file system.
 *
 * The patched content is kept on the data partition, in the agent's folder
 * (overlay_image.h). It is put on a tmpfs and bind-mounted over the original.
 * The originals stay untouched on the read-only root: a station without this
 * agent, or with its start script removed, starts exactly as delivered.
 *
 * The start script runs the boot step before the station's own programs
 * start, so they all open the patched files. A patch whose original is not the
 * one it was made for stays off.
 *
 * Boot guard: every boot with patches counts up, the agent clears the count
 * once the station runs (c300x_overlay_confirm). After three boots that never
 * got that far the station starts without patches and keeps them off until
 * c300x_overlay_release.
 *
 * All functions return nonzero on success; error gets a short code. */

#define C300X_OVERLAY_BOOT_LIMIT 3

/* Lays content over a file. The content of the original takes the patch off. */
int c300x_overlay_put(const char *target, const void *data, size_t len, char *error, size_t error_len);
/* Takes the patch of a file or folder off; nothing to do without one. */
int c300x_overlay_drop(const char *target, char *error, size_t error_len);
/* Where the original of target can be read, patched or not. */
int c300x_overlay_stock_path(const char *target, char *out, size_t out_len);
/* Where the original lies while a patch lies over target, also before one
 * does: a start script laid over a program starts the original from there. */
int c300x_overlay_original_path(const char *target, char *out, size_t out_len);
int c300x_overlay_covered(const char *target);
/* A patch is stored for it, laid over or held back. */
int c300x_overlay_kept(const char *target);

/* The patch of a folder is exactly the files below source: each of them is
 * laid over the original's or added to it, every other file is the original. */
int c300x_overlay_put_tree(const char *directory, const char *source, char *error, size_t error_len);

/* The boot step. Returns 0 when a patch that should be there is not. */
int c300x_overlay_boot(void);
void c300x_overlay_confirm(void);
/* The boot guard keeps the patches off. */
int c300x_overlay_held(void);
int c300x_overlay_release(void);
/* Patches kept, and how many of them are laid over right now. */
void c300x_overlay_count(int *kept, int *active);

int c300x_overlay_cli(int argc, char **argv);

#endif
