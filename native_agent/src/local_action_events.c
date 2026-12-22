#include "local_action_events.h"

#include "call_table.h"
#include "string_util.h"

#include <string.h>

static unsigned int field(const unsigned char *p)
{
    return ((unsigned int)p[0] << 24) | ((unsigned int)p[1] << 16) | ((unsigned int)p[2] << 8) | p[3];
}

enum route { UNRECOGNIZED, MONITOR, STATION_COMMAND, SERVICE_COMMAND };

static enum route action_route(const unsigned char *packet, size_t length, size_t size, int command_channel)
{
    static const unsigned char v1[] = {0x04, 0x74, 0x36, 0xdd, 0x7c, 0x41, 0x67, 0xaf};
    static const unsigned char v2[] = {0x17, 0xab, 0x6b, 0x3e, 0x55, 0xad, 0xdc, 0xed};
    const size_t start = 25 + size + 8;
    if (length < start || memcmp(packet, "LC02", 4) || field(packet + 21) != size) return UNRECOGNIZED;
    const unsigned char *words = packet + start;
    if (length == start + 60 && !memcmp(packet + 13, v2, sizeof(v2))) {
        words += 4;
    } else if (length != start + 52 || memcmp(packet + 13, v1, sizeof(v1))) {
        return UNRECOGNIZED;
    }
    unsigned int publisher = field(words + 20);
    if (!publisher || field(words + 12) != publisher) return UNRECOGNIZED;
    unsigned int from = field(words + 24), to = field(words + 32);
    unsigned int kind = command_channel ? 1 : 2;
    if (field(words + 28) != kind || field(words + 36) != kind) return UNRECOGNIZED;
    if (!command_channel) return from == 4 && to == 4 ? MONITOR : UNRECOGNIZED;
    if (from == 3 && (to == 4 || to == 2)) return STATION_COMMAND;
    if (from == 4 && to == 2) return SERVICE_COMMAND;
    return UNRECOGNIZED;
}

static int addressed(const char *msg, const char *prefix, const char *own)
{
    size_t n = strlen(prefix), m = strlen(own);
    return !strncmp(msg, prefix, n) && !strncmp(msg + n, own, m) && !strcmp(msg + n + m, "##");
}

static int volume_frame(const char *msg, const char *prefix)
{
    size_t n = strlen(prefix);
    if (strncmp(msg, prefix, n)) return 0;
    size_t digits = strspn(msg + n, "0123456789");
    return digits && digits <= 3 && !strcmp(msg + n + digits, "##");
}

void c300x_pickup_note(struct c300x_calls *calls, const char *own, const unsigned char *packet,
                       size_t length, const char *frame, int smartphone, long long now)
{
    if (!own[0]) return;
    struct c300x_call *call = NULL;
    for (int i = 0; i < C300X_MAX_CALLS; ++i) {
        if (calls->items[i].state == C300X_CALL_RINGING) call = &calls->items[i];
    }
    if (!call || call->press_seq != 1 || call->pickup == PICKUP_CONFLICT) return;
    size_t size = strlen(frame) + 1;
    enum route route = action_route(packet, length, size, 1);
    if (route != STATION_COMMAND && route != SERVICE_COMMAND) return;
    const unsigned char *words = packet + 33 + size + (length == 33 + size + 60 ? 4 : 0);
    unsigned int to = field(words + 32);
    if (route == STATION_COMMAND && to == 4 && addressed(frame, "*8*84*", own)) {
        if (call->pickup != PICKUP_NONE) goto conflict;
        call->pickup = PICKUP_DOWN;
        call->pickup_started_ms = now;
    } else if (route == STATION_COMMAND && to == 4 && addressed(frame, "*8*85*", own)) {
        if (call->pickup != PICKUP_DOWN) goto conflict;
        call->pickup = PICKUP_UP;
    } else if (to == 2 && !strncmp(frame, "*8*2#1#", 7)) {
        if (!addressed(frame, "*8*2#1#4*", own)) goto conflict;
        if (route == STATION_COMMAND && call->pickup == PICKUP_UP) {
            call->pickup = PICKUP_LOCAL;
        } else if (route == SERVICE_COMMAND && smartphone && call->pickup == PICKUP_NONE) {
            call->pickup = PICKUP_REMOTE;
            call->pickup_started_ms = now;
        } else goto conflict;
    } else if (route == SERVICE_COMMAND && volume_frame(frame, "*#7**#31#0*")) {
        if (call->pickup != PICKUP_LOCAL) goto conflict;
        call->pickup = PICKUP_DISPLAY;
    } else if (route == SERVICE_COMMAND && volume_frame(frame, "*#7**#31#5*")) {
        if (!smartphone || call->pickup != PICKUP_REMOTE) goto conflict;
        call->pickup = PICKUP_AUDIO;
    } else if (route == SERVICE_COMMAND && !strcmp(frame, "*7*300#127#0#0#1#5000#2*##")) {
        if (!smartphone || call->pickup != PICKUP_AUDIO) goto conflict;
        call->pickup = PICKUP_APP;
    }
    return;
conflict:
    call->pickup = PICKUP_CONFLICT;
}

/* A release command can arrive before the press echo. Consume each exact
 * frame once, including echoes subsequently suppressed by deduplication. */
const char *c300x_action_origin(struct c300x_local_action_events *events, int command_channel,
                               const unsigned char *packet, size_t length, const char *frame, long long now)
{
    if (strncmp(frame, "*8*19*", 6) && strncmp(frame, "*8*20*", 6)
        && strncmp(frame, "*8*21*", 6) && strncmp(frame, "*8*22*", 6)) return NULL;
    size_t size = strlen(frame) + 1;
    if (size > sizeof(events->pending[0].frame)) return NULL;
    enum route route = action_route(packet, length, size, command_channel);
    if (command_channel && route == UNRECOGNIZED) return NULL;
    struct c300x_action_request *match = NULL, *slot = &events->pending[0];
    for (int i = 0; i < C300X_LOCAL_ACTION_EVENT_HISTORY; ++i) {
        struct c300x_action_request *item = &events->pending[i];
        if (now < item->at_ms || now - item->at_ms > 200) item->frame[0] = '\0';
        if (!strcmp(item->frame, frame)) match = item;
        if (!item->frame[0] || (slot->frame[0] && item->at_ms < slot->at_ms)) slot = item;
    }
    if (!command_channel) {
        if (match) match->frame[0] = '\0';
        if (route != MONITOR) return NULL;
        return match ? match->source : "bus";
    }
    const char *origin = route == STATION_COMMAND ? "station" : "service";
    if (match) {
        if (strcmp(match->source, origin)) match->source = "unknown";
    } else {
        memcpy(slot->frame, frame, size);
        slot->at_ms = now;
        slot->source = origin;
    }
    return NULL;
}

static int is_local_action_event(const char *type)
{
    return type != NULL
        && (
            strcmp(type, "door_unlock.started") == 0
            || strcmp(type, "door_unlock.ended") == 0
            || strcmp(type, "stair_light.activated") == 0
            || strcmp(type, "stair_light.released") == 0
        );
}

int c300x_local_action_event_is_duplicate(
    struct c300x_local_action_events *events,
    const char *type,
    const char *address,
    long long now_ms
)
{
    if (events == NULL || !is_local_action_event(type) || address == NULL) {
        return 0;
    }
    for (int index = 0; index < C300X_LOCAL_ACTION_EVENT_HISTORY; index++) {
        const struct c300x_local_action_event_marker *marker = &events->items[index];
        if (
            marker->occurred_ms > 0
            && now_ms >= marker->occurred_ms
            && now_ms - marker->occurred_ms < C300X_LOCAL_ACTION_EVENT_DEDUPE_MS
            && strcmp(marker->type, type) == 0
            && strcmp(marker->address, address) == 0
        ) {
            return 1;
        }
    }
    c300x_local_action_event_remember(events, type, address, now_ms);
    return 0;
}

void c300x_local_action_event_remember(
    struct c300x_local_action_events *events,
    const char *type,
    const char *address,
    long long occurred_ms
)
{
    struct c300x_local_action_event_marker *marker;
    int index;

    if (events == NULL || !is_local_action_event(type) || address == NULL) {
        return;
    }
    index = events->next_index;
    if (index < 0 || index >= C300X_LOCAL_ACTION_EVENT_HISTORY) {
        index = 0;
    }
    marker = &events->items[index];
    marker->occurred_ms = occurred_ms;
    c300x_copy_string(marker->type, sizeof(marker->type), type);
    c300x_copy_string(marker->address, sizeof(marker->address), address);
    events->next_index = (index + 1) % C300X_LOCAL_ACTION_EVENT_HISTORY;
}
