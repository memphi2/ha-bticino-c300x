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
 * Only an unanswered view request says so. After one to the default address
 * the next start dials another unit the station knows, the fallback: the
 * first unit of archive.xml, then of the units the station heard from
 * (their ring, their answer to a view, their door contact), that the
 * station can view, that is at another address and that did not itself
 * just fail to answer. The fallback is kept in memory: a restart costs one
 * unanswered request of about 2 s. It ends when it does not answer itself,
 * when a start at the default address succeeds, and when archive.xml,
 * conf.xml or the configured address change. */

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
/* The video status' members "station_dial", "station_default" and
 * "station_fallback", without braces; 0 when they do not fit. */
int c300x_station_view_json(const struct c300x_config *config, char *out, size_t out_len, size_t *used);

#endif
