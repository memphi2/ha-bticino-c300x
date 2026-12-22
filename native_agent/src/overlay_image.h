#ifndef C300X_OVERLAY_IMAGE_H
#define C300X_OVERLAY_IMAGE_H

#include <stddef.h>

/* What the overlay keeps of one patched file or folder: one file on the data
 * partition, written whole, so it is the old or the new patch, never a part.
 *
 * Each record names one file, the stock content it replaces and its new
 * content. Of a file the station has, only the changes to its original are
 * kept (overlay_delta.h); of the agent's soft tone over a station tone
 * (busy_tone_wav.h) nothing is kept. A file the station has not is the agent's
 * own file of that name (c300x_overlay_own_path), of which nothing is kept.
 * Loading builds the content from the original, the tone or the agent's file
 * again. Both hashes are checked before anything is laid over the station. */

#define C300X_OVERLAY_PATH 600
#define C300X_OVERLAY_NAME 256

struct c300x_overlay_record {
    char name[C300X_OVERLAY_NAME]; /* below the folder; "." for a single file */
    char stock[65];                /* "-": the station has no such file */
    char sha[65];                  /* "-": the patch removes the file */
    unsigned mode;
    const unsigned char *data;
    size_t len;
    unsigned char *owned;          /* data to free with the record, or NULL */
    /* Saving: the original when it is not the station's file (yet), else NULL. */
    const unsigned char *original;
    size_t original_len;
    unsigned char *original_owned; /* to free with the record, or NULL */
};

struct c300x_overlay_image {
    char target[C300X_OVERLAY_NAME];
    int tree;
    /* NULL: the originals lie on the station's root; else in this folder. */
    const char *originals;
    struct c300x_overlay_record *records;
    size_t count;
    unsigned char *buffer;
};

void c300x_overlay_image_init(struct c300x_overlay_image *image, const char *target, int tree);
/* Room for one more record, zeroed; NULL when memory is out. */
struct c300x_overlay_record *c300x_overlay_image_add(struct c300x_overlay_image *image);
/* 0 also when a file the station has not is no file of the agent, or the
 * changes to an original are too many to find. */
int c300x_overlay_image_save(const char *path, const struct c300x_overlay_image *image);
/* build 0: names and hashes only, data stays NULL. build 1: every record's
 * content, built from the station's original or the agent's own file and
 * checked against its hash; a record whose original or own file is another
 * than it was made for stays NULL (see c300x_overlay_image_built). 0 when the
 * file is damaged. */
int c300x_overlay_image_load(const char *path, struct c300x_overlay_image *image, int build);
/* The same with the originals in a folder (originals in the image). */
int c300x_overlay_image_load_from(const char *path, const char *originals, struct c300x_overlay_image *image,
    int build);
/* Every record has its content. */
int c300x_overlay_image_built(const struct c300x_overlay_image *image);
void c300x_overlay_image_free(struct c300x_overlay_image *image);

/* A whole file in memory the caller frees, an empty one included. */
int c300x_overlay_read(const char *path, unsigned char **data, size_t *len);

#endif
