#include "overlay_takeover.h"

#include "file_io.h"
#include "overlay_store.h"

#include <dirent.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define REBOOT_MARK "takeover-reboot"

static const char *setting(const char *name, const char *fallback)
{
    const char *value = getenv(name);
    return value != NULL && value[0] != '\0' ? value : fallback;
}

int c300x_overlay_station_running(void)
{
    const char *programs = setting("C300X_STATION_PROGRAMS_DIR", "/home/bticino/bin/");
    DIR *proc = opendir("/proc");
    struct dirent *entry;
    int found = 0;

    while (proc != NULL && !found && (entry = readdir(proc)) != NULL) {
        char link[64], exe[512];
        ssize_t len;

        if (entry->d_name[0] < '1' || entry->d_name[0] > '9'
            || snprintf(link, sizeof(link), "/proc/%s/exe", entry->d_name) >= (int)sizeof(link)
            || (len = readlink(link, exe, sizeof(exe) - 1)) <= 0) {
            continue;
        }
        exe[len] = '\0';
        found = strncmp(exe, programs, strlen(programs)) == 0;
    }
    if (proc != NULL) {
        closedir(proc);
    }
    return found;
}

int c300x_overlay_takeover_pending(void)
{
    const char *root = setting("C300X_BACKUP_ROOT", "/home/bticino/cfg/extra/c300x-device-file-backups");
    char originals[512], pages[512];

    return snprintf(originals, sizeof(originals), "%s/original", root) < (int)sizeof(originals)
        && snprintf(pages, sizeof(pages), "%s/c100x-display", root) < (int)sizeof(pages)
        && (access(originals, F_OK) == 0 || access(pages, F_OK) == 0);
}

void c300x_overlay_takeover_done(void)
{
    char mark[512];

    if (c300x_overlay_store_path(REBOOT_MARK, mark, sizeof(mark))) {
        (void)unlink(mark);
    }
}

int c300x_overlay_takeover_reboot_claim(void)
{
    char store[512], mark[512];
    int fd;

    if (!c300x_overlay_takeover_pending() || !c300x_overlay_store_path("", store, sizeof(store))
        || !mkdir_p(store, 0755) || !c300x_overlay_store_path(REBOOT_MARK, mark, sizeof(mark))
        || (fd = open(mark, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600)) < 0) {
        return 0;
    }
    (void)close(fd);
    sync();
    return 1;
}
