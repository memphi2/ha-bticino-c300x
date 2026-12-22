#ifndef C300X_TEST_STATION_ARCHIVE_FILES_H
#define C300X_TEST_STATION_ARCHIVE_FILES_H

#include "../src/station_archive.h"

#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static void station_archive_file(const char *path, const char *text)
{
    FILE *file;

    if (text == NULL) {
        return;
    }
    file = fopen(path, "w");
    assert(file != NULL);
    assert(fputs(text, file) >= 0 || text[0] == '\0');
    assert(fclose(file) == 0);
}

/* The station's two files with this text (NULL: the file is missing), read
 * the way the agent reads them. */
static void station_archive_from_text(struct c300x_station_archive *archive, const char *archive_xml,
                                      const char *conf_xml)
{
    const char *base = getenv("TMPDIR");
    char folder[256], archive_path[300], conf_path[300];
    const char *state = "missing";

    snprintf(folder, sizeof(folder), "%s/c300x-archive-XXXXXX", base != NULL && base[0] != '\0' ? base : "/tmp");
    assert(mkdtemp(folder) != NULL);
    snprintf(archive_path, sizeof(archive_path), "%s/archive.xml", folder);
    snprintf(conf_path, sizeof(conf_path), "%s/conf.xml", folder);
    station_archive_file(archive_path, archive_xml);
    station_archive_file(conf_path, conf_xml);
    c300x_station_archive_load(archive, archive_path, conf_path, &state);
    (void)unlink(archive_path);
    (void)unlink(conf_path);
    assert(rmdir(folder) == 0);
}

#endif
