#include "subscription_events.h"
#include "json_parse.h"

#include <ctype.h>
#include <string.h>

int subscription_event_name_valid(const char *value)
{
    size_t len = strlen(value);

    if (len == 0 || len >= 64) {
        return 0;
    }
    for (size_t index = 0; index < len; index++) {
        unsigned char ch = (unsigned char)value[index];
        if (
            (ch >= 'a' && ch <= 'z')
            || (ch >= 'A' && ch <= 'Z')
            || (ch >= '0' && ch <= '9')
            || ch == '_' || ch == '.' || ch == '-'
        ) {
            continue;
        }
        return 0;
    }
    return 1;
}

void subscription_parse_events(
    const char *start,
    const char *end,
    struct subscription *subscription
)
{
    const char *ptr;
    size_t used = 0;

    subscription->event_count = 0;
    if (!c300x_json_find_member(start, end, "events", &ptr) || ptr >= end || *ptr != '[') {
        return;
    }
    ptr++;
    while (ptr < end && subscription->event_count < C300X_MAX_SUBSCRIPTION_EVENTS) {
        while (ptr < end && isspace((unsigned char)*ptr)) {
            ptr++;
        }
        if (ptr >= end || *ptr == ']') {
            return;
        }
        char name[C300X_EVENT_NAME_SIZE];
        if (!c300x_json_decode_string(ptr, end, name, sizeof(name), &ptr)
            || !subscription_event_name_valid(name)) {
            subscription->event_count = 0;
            return;
        }
        size_t size = strlen(name) + 1;
        if (size > sizeof(subscription->names) - used) {
            subscription->event_count = -1;
            return;
        }
        subscription->offsets[subscription->event_count++] = (unsigned short)used;
        memcpy(subscription->names + used, name, size);
        used += size;
        while (ptr < end && isspace((unsigned char)*ptr)) {
            ptr++;
        }
        if (ptr < end && *ptr == ',') {
            ptr++;
        } else if (ptr >= end || *ptr != ']') {
            subscription->event_count = 0;
            return;
        }
    }
    while (ptr < end && isspace((unsigned char)*ptr)) {
        ptr++;
    }
    if (ptr < end && *ptr != ']') {
        subscription->event_count = -1; /* More than fit: never drop some silently. */
    }
}

int subscription_matches_event(const struct subscription *subscription, const char *event_type)
{
    for (int index = 0; index < subscription->event_count; index++) {
        if (strcmp(subscription_event(subscription, index), event_type) == 0) {
            return 1;
        }
    }
    return 0;
}

static int subscription_events_equal(const struct subscription *left, const struct subscription *right)
{
    unsigned char matched[C300X_MAX_SUBSCRIPTION_EVENTS] = {0};
    if (left->event_count != right->event_count) {
        return 0;
    }
    for (int i = 0; i < left->event_count; i++) {
        const char *name = subscription_event(left, i);
        int j;
        for (j = 0; j < right->event_count; j++) {
            if (!matched[j] && strcmp(name, subscription_event(right, j)) == 0) {
                break;
            }
        }
        if (j == right->event_count) {
            return 0;
        }
        matched[j] = 1;
    }
    return 1;
}

int subscription_equals(const struct subscription *left, const struct subscription *right)
{
    return strcmp(left->callback_url, right->callback_url) == 0
        && strcmp(left->token, right->token) == 0
        && subscription_events_equal(left, right);
}
