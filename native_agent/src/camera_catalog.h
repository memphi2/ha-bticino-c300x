#ifndef C300X_CAMERA_CATALOG_H
#define C300X_CAMERA_CATALOG_H

#include "media_unit.h"
#include "station_archive.h"

struct c300x_camera_item {
    char id[C300X_MEDIA_TARGET_LEN], where[C300X_UNIT_WHERE_LEN], name[C300X_UNIT_NAME_LEN];
    const char *type;
};

struct c300x_camera_catalog {
    struct c300x_camera_item items[C300X_ARCHIVE_MAX_ENTRIES];
    unsigned count;
};

int c300x_camera_catalog_load(struct c300x_camera_catalog *catalog);
int c300x_camera_firmware_supported(void);
#endif
