/* The station's C library is linked without its static part: provide the
 * small wrappers that the newer target headers expect to find there. */
#include <sys/stat.h>

/* The stat ABI version of 32-bit ARM. */
#define STAT_VERSION 3

int __fxstat(int version, int fd, struct stat *info);

int fstat(int fd, struct stat *info)
{
    return __fxstat(STAT_VERSION, fd, info);
}
