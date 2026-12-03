#include "station_view_unit.h"

#include <stdlib.h>
#include <string.h>

#include "station_view_state.h"

/* The unit at the default address is there: it rang or a view of it
 * started. No fallback stands in for it. */
static void known(struct c300x_station_view_state *state)
{
    if (!state->known) c300x_station_view_known_save(state->known_path, state->standard);
    state->known = 1;
    c300x_station_view_set_fallback(state, "");
}

void c300x_station_view_no_answer(const struct c300x_config *config, const char *address,
                                  char silent[][C300X_MEDIA_TARGET_LEN], int count)
{
    struct c300x_station_view_state *state = c300x_station_view_lock(config);

    if (!state->valid) {
        /* The station's files were not read yet: nothing is learned. */
    } else if (state->fallback[0] != '\0' && strcmp(address, state->fallback) == 0) {
        c300x_station_view_set_fallback(state, "");
    } else if (state->fallback[0] == '\0' && !state->known && strcmp(address, state->standard) == 0) {
        /* A unit that is known to be there is busy or out of reach for now. */
        struct c300x_outdoor_units *units = c300x_station_view_units(config, &state->units);
        char fallback[C300X_MEDIA_DEVADDR_LEN];
        if (!c300x_station_view_evidence(units, state->standard)
            && c300x_station_view_candidate(units, state->standard, silent, count, fallback, sizeof(fallback))) {
            c300x_station_view_set_fallback(state, fallback);
        }
        free(units);
    }
    c300x_station_view_unlock();
}

void c300x_station_view_answered(const char *address)
{
    struct c300x_station_view_state *state = c300x_station_view_lock(NULL);

    if (state->valid && strcmp(address, state->standard) == 0) known(state);
    c300x_station_view_unlock();
}

void c300x_station_view_heard(const struct c300x_config *config, const char *where)
{
    struct c300x_station_view_state *state = c300x_station_view_lock(config);
    char plain[C300X_UNIT_WHERE_LEN], standard[C300X_UNIT_WHERE_LEN];

    c300x_unit_action_where(where, plain, sizeof(plain));
    c300x_unit_action_where(state->standard, standard, sizeof(standard));
    if (state->valid && strcmp(plain, standard) == 0) known(state);
    c300x_station_view_unlock();
}
