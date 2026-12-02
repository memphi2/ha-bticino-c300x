#ifndef C300X_STATION_FILE_MARK_H
#define C300X_STATION_FILE_MARK_H

/* What tells that a file was replaced or rewritten, without reading it. */
struct c300x_station_file_mark {
    int found;
    long long size, seconds, nanoseconds;
    unsigned long long inode;
};

/* Every byte of mark is set: two marks compare with memcmp. */
void c300x_station_file_mark(const char *path, struct c300x_station_file_mark *mark);

#endif
