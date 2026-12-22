#ifndef C300X_SUBSCRIPTION_EVENTS_H
#define C300X_SUBSCRIPTION_EVENTS_H

#include "c300x_agent.h"

#define C300X_MAX_SUBSCRIPTION_EVENTS 48
#define C300X_EVENT_NAME_SIZE 64
#define C300X_MAX_URL_LEN 512

struct subscription {
    char id[48];
    char callback_url[C300X_MAX_URL_LEN];
    char token[C300X_MAX_TOKEN_LEN];
    char names[2048];
    unsigned short offsets[C300X_MAX_SUBSCRIPTION_EVENTS]; /* into names */
    int event_count;
    char last_event_type[64];
    char last_delivered_at[40];
    int last_ok;
    long last_http_status;
    const char *last_error;
};

static inline const char *subscription_event(const struct subscription *sub, int index)
{
    return sub->names + sub->offsets[index];
}

int subscription_event_name_valid(const char *value);
/* event_count: 0 invalid/missing, -1 overflow. */
void subscription_parse_events(const char *start, const char *end, struct subscription *sub);
int subscription_matches_event(const struct subscription *sub, const char *type);
int subscription_equals(const struct subscription *a, const struct subscription *b);

#endif
