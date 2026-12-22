/* A subscription's event list is taken whole or refused, never cut. */
#include <assert.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../src/subscription_events.h"

/* Appends or stops the test: no length comes from an unchecked snprintf. */
__attribute__((format(printf, 4, 5)))
static void test_append(char *out, size_t size, size_t *used, const char *format, ...)
{
    va_list args;
    int written;

    if (*used >= size) {
        abort();
    }
    va_start(args, format);
    written = vsnprintf(out + *used, size - *used, format, args);
    va_end(args);
    if (written < 0 || (size_t)written >= size - *used) {
        abort();
    }
    *used += (size_t)written;
}

static int parse(int count, char *body, size_t len)
{
    static struct subscription subscription;
    size_t used = 0;
    test_append(body, len, &used, "{\"events\":[");
    for (int index = 0; index < count; index++) {
        test_append(body, len, &used, "%s\"event_%d\"", index ? ", " : "", index);
    }
    test_append(body, len, &used, " ]}");
    subscription_parse_events(body, body + strlen(body), &subscription);
    return subscription.event_count;
}

int main(void)
{
    static char body[8192];
    struct subscription first = {0}, renewed = {0};
    const char request[] = "{\"events\":[\"doorbell.pressed\", \"memos.changed\"]}";
    const char reordered[] = "{\"events\":[\"memos.changed\", \"doorbell.pressed\"]}";
    const char invalid[] = "{\"events\":[\"memos.changed\", \"bad name\"]}";
    subscription_parse_events(request, request + strlen(request), &first);
    assert(subscription_matches_event(&first, "doorbell.pressed"));
    assert(!subscription_matches_event(&first, "doorbell"));
    subscription_parse_events(reordered, reordered + strlen(reordered), &renewed);
    assert(subscription_equals(&first, &renewed));
    strcpy(renewed.token, "different");
    assert(!subscription_equals(&first, &renewed));
    subscription_parse_events(invalid, invalid + strlen(invalid), &renewed);
    assert(renewed.event_count == 0);
    assert(!subscription_matches_event(&renewed, "memos.changed"));

    assert(parse(23, body, sizeof(body)) == 23);
    assert(parse(C300X_MAX_SUBSCRIPTION_EVENTS, body, sizeof(body)) == C300X_MAX_SUBSCRIPTION_EVENTS);
    assert(parse(C300X_MAX_SUBSCRIPTION_EVENTS + 1, body, sizeof(body)) == -1);
    assert(parse(35, body, sizeof(body)) == 35);
    subscription_parse_events(body, body + strlen(body), &first);
    renewed = first;
    memset(&first, 0, sizeof(first));
    assert(subscription_matches_event(&renewed, "event_34"));
    assert(!subscription_matches_event(&renewed, "event_3_extra"));
    size_t used = 0;
    test_append(body, sizeof(body), &used, "{\"events\":[");
    for (int i = 0; i < 33; ++i)
        test_append(body, sizeof(body), &used, "%s\"%063d\"", i ? "," : "", i);
    test_append(body, sizeof(body), &used, "]}");
    subscription_parse_events(body, body + used, &first);
    assert(first.event_count == -1);
    return 0;
}
