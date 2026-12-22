/* Preloaded into the agent in tests: a regular file stands in for the GUI's
 * framebuffer, and the global alpha request on it is written to
 * $LAB/plane.log instead of reaching a driver. It fails while
 * $LAB/alpha-fails exists. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

int ioctl(int fd, unsigned long request, ...)
{
    int (*original)(int, unsigned long, ...) = dlsym(RTLD_NEXT, "ioctl");
    const char *lab = getenv("LAB");
    char path[512];
    va_list arguments;
    void *argument;

    va_start(arguments, request);
    argument = va_arg(arguments, void *);
    va_end(arguments);
    if ((request != 0x40084621UL && request != 0xc0104626UL) || lab == NULL) {
        return original(fd, request, argument);
    }
    snprintf(path, sizeof(path), "%s/alpha-fails", lab);
    if (access(path, F_OK) == 0 || (getenv("TEST_SHOW_FAILS") && ((int *)argument)[1] == 255)) {
        errno = EIO;
        return -1;
    }
    snprintf(path, sizeof(path), "%s/plane.log", lab);
    FILE *log = fopen(path, "a");
    if (log != NULL) {
        fprintf(log, "%s %d %d\n", request == 0xc0104626UL ? "local" : "alpha", ((int *)argument)[0], ((int *)argument)[1]);
        fclose(log);
    }
    return 0;
}
