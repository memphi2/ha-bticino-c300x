#include "station_state.h"

#include <stdio.h>
#include <string.h>

int c300x_station_state_parse(const char *frame, int *code)
{
    int x, y, consumed = 0;

    if (frame == NULL || sscanf(frame, "*#8**35*%d*%d*%d##%n", code, &x, &y, &consumed) != 3
        || consumed == 0 || frame[consumed] != '\0' || *code < 0 || *code > 99) {
        return 0;
    }
    return 1;
}

/* Keep unrecognised station states distinct from idle. */
const char *c300x_station_state_name(int code)
{
    static const char *const names[] = {
        "idle", "setup", "ringing", "viewing", "waiting", "calling", "conversation",
        "answering_machine", "greeting", "recording", NULL, NULL, "playback",
    };

    return code >= 0 && code < (int)(sizeof(names) / sizeof(names[0])) ? names[code] : NULL;
}
