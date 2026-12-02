#define _LARGEFILE64_SOURCE 1
#include "station_file_mark.h"

#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

/* The target's old glibc has no plain stat symbol. */
#ifdef __arm__
#include <sys/syscall.h>
typedef struct stat64 file_stat;
static int path_stat(const char *path, file_stat *st) { return (int)syscall(SYS_stat64, path, st); }
#else
typedef struct stat file_stat;
static int path_stat(const char *path, file_stat *st) { return stat(path, st); }
#endif

void c300x_station_file_mark(const char *path, struct c300x_station_file_mark *mark)
{
    file_stat st;

    memset(mark, 0, sizeof(*mark));
    if (path_stat(path, &st) != 0) return;
    mark->found = 1;
    mark->size = (long long)st.st_size;
    mark->seconds = (long long)st.st_mtim.tv_sec;
    mark->nanoseconds = (long long)st.st_mtim.tv_nsec;
    mark->inode = (unsigned long long)st.st_ino;
}
