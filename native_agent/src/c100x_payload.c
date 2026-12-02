#ifdef __arm__
#ifndef _LARGEFILE64_SOURCE
#define _LARGEFILE64_SOURCE 1
#endif
#endif

#include "c100x_payload.h"
#include "file_stat.h"

#include <sys/stat.h>
#include <unistd.h>

int c100x_payload_usable(const char *path)
{
    /* The device's glibc exports no lstat symbol. */
    c300x_file_stat info;
    int found = c300x_link_stat(path, &info) == 0;
    return found && S_ISREG(info.st_mode) && info.st_nlink == 1;
}
