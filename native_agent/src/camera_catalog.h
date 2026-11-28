#ifndef C300X_CAMERA_CATALOG_H
#define C300X_CAMERA_CATALOG_H

#include <stdint.h>
#include <time.h>

#include "media_unit.h"
#include "station_archive.h"

struct c300x_camera_item {
    char id[C300X_MEDIA_TARGET_LEN], where[C300X_UNIT_WHERE_LEN], name[C300X_UNIT_NAME_LEN];
    const char *type;
};

struct c300x_camera_archive_file {
    uint64_t device, inode;
    size_t size;
    struct timespec modified, changed;
};

struct c300x_camera_catalog {
    struct c300x_camera_item items[C300X_ARCHIVE_MAX_ENTRIES];
    unsigned count;
    struct c300x_camera_archive_file archive;
};

/* Failed reads leave the last known addresses for view classification only. */
int c300x_camera_catalog_refresh(struct c300x_camera_catalog *catalog, int force);
int c300x_camera_firmware_supported(void);
#endif
