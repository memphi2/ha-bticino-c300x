#ifndef C300X_MEDIA_DIAL_H
#define C300X_MEDIA_DIAL_H

struct c300x_config;
struct c300x_outdoor_units;

#define C300X_MEDIA_DIAL_LEN 128

/* The bus address remains the view identity. Only the outgoing SDP uses this value. */
int c300x_media_dial_address(const char *where, char out[C300X_MEDIA_DIAL_LEN]);

/* One bit per unit, from one snapshot of the station's directory. */
void c300x_media_dial_views(const struct c300x_config *config, const struct c300x_outdoor_units *units,
                            unsigned *station, unsigned *fixed);
#endif
