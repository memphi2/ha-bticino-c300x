#ifndef C300X_OVERLAY_STORE_H
#define C300X_OVERLAY_STORE_H

#include "overlay_image.h"

#include <stddef.h>

/* The folder on the data partition that keeps the patches. */

#define C300X_OVERLAY_SUFFIX ".overlay"

int c300x_overlay_store_path(const char *name, char *out, size_t out_len);
int c300x_overlay_store_remove(const char *path);
/* The agent's own file of a name, in the folder the display script reads its
 * pages from: a patch adds no other file to a folder than these (overlay_image.h). */
int c300x_overlay_own_path(const char *name, char *out, size_t out_len);
/* A file of the agent's own folder, next to its program. */
int c300x_overlay_agent_path(const char *name, char *out, size_t out_len);
/* The file that keeps the patch of one target. */
int c300x_overlay_image_path(const char *target, char *out, size_t out_len);
/* Keeps the patch for the next boot step, without laying it over now. */
int c300x_overlay_store_save(const struct c300x_overlay_image *image);
/* One change at a time, across the agent and the scripts' calls; -1: none. */
int c300x_overlay_lock(void);

#endif
