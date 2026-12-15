#ifndef C300X_MEDIA_UNIT_H
#define C300X_MEDIA_UNIT_H

#include <stddef.h>

#define C300X_MEDIA_DEVADDR_LEN 24
#define C300X_MEDIA_TARGET_LEN (C300X_MEDIA_DEVADDR_LEN + 12)

/* A catalog key is never a bus address. Resolve only the two typed
 * namespaces; return 1 for TVCC, 0 for ordinary video, -1 if invalid. */
int c300x_media_target_decode(const char *key, char *where, size_t len);
int c300x_media_camera_selected(void);

/* The outdoor unit an on-demand view shows: the station's
 * bt_answering_machine reads the INVITE's a=DEVADDR and sends
 * *8*4#1<own>*<DEVADDR>## for it. The request stays until the next one; a
 * session takes it when it starts and keeps it until it stops. */

/* Pure: a DEVADDR the station sends a view for: a unit address 2N or
 * 2N#M whose number before '#' is below 96. */
int c300x_media_devaddr_valid(const char *devaddr);
/* The unit of the next session, copied to out: devaddr, else fallback (the
 * configured default unit's), else 20. */
int c300x_media_unit_request(const char *devaddr, const char *fallback, char *out, size_t out_len);
/* A session starts: it shows the requested unit, else fallback's (else 20). */
void c300x_media_unit_begin(const char *fallback, char *out, size_t out_len);
/* A fixed path's session starts for exact; what the station path asks for
 * stays as it was. */
int c300x_media_unit_claim(const char *exact);
void c300x_media_unit_end(void);
/* The target the running session shows, else the requested one. */
int c300x_media_unit_selected(char *out, size_t out_len);
/* The unit a station path view shows, as c300x_media_unit_begin picks it,
 * without starting a session: the requested unit, else the default. */
void c300x_media_unit_station(const char *fallback, char *out, size_t out_len);
void c300x_media_unit_forget(void);
/* A session runs or starts for another unit than devaddr. */
int c300x_media_unit_other(const char *devaddr);
/* The target of a station-path start that names no unit while a session
 * runs or a unit was requested: the requested one, else fallback, else 20.
 * 0 otherwise: the caller picks the unit as before. Whether that start keeps
 * the session is c300x_media_session_keeps' decision. */
int c300x_media_unit_station_target(const char *fallback, char *out, size_t out_len);

/* What a view shows: the address its SIP dialog dials, and whether as TVCC. */
struct c300x_media_view {
    char dial[C300X_MEDIA_DEVADDR_LEN];
    int tvcc;
};

#endif
