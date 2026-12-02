#ifndef C300X_STATION_VIEW_UNIT_H
#define C300X_STATION_VIEW_UNIT_H

#include <stddef.h>

struct c300x_config;
struct c300x_outdoor_units;

/* The outdoor unit a station-path view shows when no unit was named: the
 * DEVADDR the station's bt_answering_machine sends its view request to. A
 * unit that is not on the bus never answers it (SIP 481), so the address
 * comes from the station's own files, in this order:
 * 1. the station's default entrance (conf.xml p_default, as
 *    c300x_outdoor_units_default resolves it: without one, the configured
 *    video.sip.devaddr) when archive.xml lists a unit there, dialed by the
 *    default address itself (20 for a listed 20#2);
 * 2. the only listed unit, when the default names an address without one;
 * 3. with several and no listed default: the configured address when a
 *    unit is listed there, else the first in the archive's order;
 * 4. without a listed unit (no readable archive): the configured address,
 *    else 20. */

/* Pure: the rule over the loaded units. */
void c300x_station_view_pick(const struct c300x_outdoor_units *units, const char *configured, char *out,
                             size_t out_len);
/* The rule over the station's files, read again only when they changed. */
void c300x_station_view_unit(const struct c300x_config *config, char *out, size_t out_len);

#endif
