#ifndef C300X_FILE_STAT_H
#define C300X_FILE_STAT_H

/* stat, fstat and lstat for the station's C library.
 *
 * The station's glibc has no stat, fstat or lstat symbol; the agent is built
 * against a newer one, where they are functions, and would not start there.
 * On ARM the calls go to the kernel instead, which fills its stat64 layout:
 * that is glibc's struct stat64 only with 32-bit time, as the agent is built.
 * A source that includes this defines _LARGEFILE64_SOURCE first on ARM. */

#include <sys/stat.h>
#include <unistd.h>

#ifdef __arm__
#include <sys/syscall.h>

_Static_assert(sizeof(struct stat64) == 104, "struct stat64 must match the kernel's stat64");
typedef struct stat64 c300x_file_stat;

static inline int c300x_path_stat(const char *path, c300x_file_stat *status)
{
    return (int)syscall(SYS_stat64, path, status);
}

static inline int c300x_fd_stat(int fd, c300x_file_stat *status)
{
    return (int)syscall(SYS_fstat64, fd, status);
}

static inline int c300x_link_stat(const char *path, c300x_file_stat *status)
{
    return (int)syscall(SYS_lstat64, path, status);
}
#else
typedef struct stat c300x_file_stat;

static inline int c300x_path_stat(const char *path, c300x_file_stat *status)
{
    return stat(path, status);
}

static inline int c300x_fd_stat(int fd, c300x_file_stat *status)
{
    return fstat(fd, status);
}

static inline int c300x_link_stat(const char *path, c300x_file_stat *status)
{
    return lstat(path, status);
}
#endif

#endif
