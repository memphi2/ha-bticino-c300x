#define _GNU_SOURCE
#include <dirent.h>
#include <dlfcn.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define NETWORK_ROOT "/sys/class/net"

DIR *opendir(const char *path)
{
    DIR *(*original)(const char *) = dlsym(RTLD_NEXT, "opendir");
    const char *root = getenv("TEST_STATION_INTERFACES");
    return original(root && strcmp(path, NETWORK_ROOT) == 0 ? root : path);
}

FILE *fopen(const char *path, const char *mode)
{
    FILE *(*original)(const char *, const char *) = dlsym(RTLD_NEXT, "fopen");
    const char *root = getenv("TEST_STATION_INTERFACES");
    char replacement[PATH_MAX];
    if (root && strncmp(path, NETWORK_ROOT "/", sizeof(NETWORK_ROOT)) == 0) {
        int size = snprintf(replacement, sizeof(replacement), "%s%s",
            root, path + sizeof(NETWORK_ROOT) - 1);
        if (size <= 0 || size >= (int)sizeof(replacement)) return NULL;
        path = replacement;
    }
    return original(path, mode);
}
