#ifndef C300X_FLOOR_BELL_H
#define C300X_FLOOR_BELL_H

struct c300x_floor_bell {
    int fd;
    unsigned key;
    int down;
    int dropped;
};

void c300x_floor_bell_open(struct c300x_floor_bell *bell);
void c300x_floor_bell_close(struct c300x_floor_bell *bell);
/* Returns only the number of physical up-to-down transitions in this batch. */
unsigned c300x_floor_bell_ready(struct c300x_floor_bell *bell, short revents);

#endif
