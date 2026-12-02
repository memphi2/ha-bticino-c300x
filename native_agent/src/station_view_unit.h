#ifndef C300X_STATION_VIEW_UNIT_H
#define C300X_STATION_VIEW_UNIT_H

#include <stddef.h>

#include "media_unit.h"

struct c300x_config;
struct c300x_outdoor_units;

/* The outdoor unit a station-path view shows when no unit was named: the
 * DEVADDR the station's bt_answering_machine sends its view request to.
 *
 * It is the station's default unit, as the unit list defines it
 * (c300x_outdoor_units_default: conf.xml p_default, else the configured
 * video.sip.devaddr, else 20), dialed by the default address itself and
 * whether or not archive.xml lists a unit there: the archive only has the
 * units someone added to the display, so a missing entry does not say that
 * no unit is there.
 *
 * Only an unanswered view request says so, and only while nothing shows a
 * unit at the default address: archive.xml does not list it, it never rang
 * or reported its door, and no view of it ever started. Then the next start
 * dials another unit the station knows, the fallback: the first unit of
 * archive.xml, then of the heard ones, that the station can view, that is
 * at another address and that did not itself just fail to answer. With a
 * unit known at the default address an unanswered request means busy or
 * out of reach: the guard, no fallback. The fallback is stored
 * (station_view_store.h). It ends when it does not answer itself, when the
 * default unit rings or a view of it starts, and when archive.xml, conf.xml
 * or the configured address change. */

/* Pure: the default address of the loaded units. */
void c300x_station_view_standard(const struct c300x_outdoor_units *units, const char *configured, char *out,
                                 size_t out_len);
/* Pure: the fallback for standard among the loaded units, 0 without one.
 * silent: count addresses that did not answer and must not be taken. */
int c300x_station_view_candidate(const struct c300x_outdoor_units *units, const char *standard,
                                 char silent[][C300X_MEDIA_TARGET_LEN], int count, char *out, size_t out_len);

/* Pure: archive.xml's unit addresses, comma separated, "-" without one: what
 * a fallback was learned against besides the default address. */
void c300x_station_view_units_key(const struct c300x_outdoor_units *units, char *out, size_t out_len);

/* The default address, from the station's files, read again when they change. */
void c300x_station_view_default(const struct c300x_config *config, char *out, size_t out_len);
/* What an unnamed station-path start dials now: the fallback, else the default. */
void c300x_station_view_unit(const struct c300x_config *config, char *out, size_t out_len);
/* The fallback in use, 0 without one. */
int c300x_station_view_fallback(const struct c300x_config *config, char *out, size_t out_len);
/* The unit at address did not answer a view request. */
void c300x_station_view_no_answer(const struct c300x_config *config, const char *address,
                                  char silent[][C300X_MEDIA_TARGET_LEN], int count);
/* A view of the unit at address started. */
void c300x_station_view_answered(const char *address);
/* The unit at where rang or reported its door: a frame no view request causes. */
void c300x_station_view_heard(const struct c300x_config *config, const char *where);

/* The station's units with the heard ones, NULL without memory; free(). */
struct c300x_outdoor_units *c300x_station_view_units(const struct c300x_config *config);
/* Pure: the loaded units show a unit at the default address: archive.xml
 * lists it or a frame of its own gave it its full address. */
int c300x_station_view_evidence(const struct c300x_outdoor_units *units, const char *standard);
/* Pure: frame is a caller frame; where is the unit that rings. */
int c300x_station_view_caller(const char *frame, char *where, size_t len);
/* station-view-default-known: one line, the default address whose unit rang
 * or was viewed; written once, when that is new. */
int c300x_station_view_known_load(const char *path, const char *address);
void c300x_station_view_known_save(const char *path, const char *address);
/* The video status' members "station_dial", "station_default" and
 * "station_fallback", without braces; 0 when they do not fit. */
int c300x_station_view_json(const struct c300x_config *config, char *out, size_t out_len, size_t *used);

#endif
