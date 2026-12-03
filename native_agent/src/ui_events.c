#include "ui_events.h"

#include "http_util.h"
#include "json_util.h"
#include "time_util.h"

#include <errno.h>
#include <stdio.h>
#include <string.h>

static int timeout_until_ms(time_t now, time_t due)
{
    if (due <= now) {
        return 0;
    }
    if (due - now > 3600) {
        return 3600 * 1000;
    }
    return (int)((due - now) * 1000);
}

static int min_timeout_ms(int current, int candidate)
{
    if (candidate < 0) {
        return current;
    }
    if (current < 0 || candidate < current) {
        return candidate;
    }
    return current;
}

static int filter_wants(const char *filter, const char *topic)
{
    char needle[C300X_UI_EVENT_TOPIC_LEN + 2];

    if (filter[0] == '\0') {
        return 1;
    }
    snprintf(needle, sizeof(needle), ",%s,", topic);
    return strstr(filter, needle) != NULL;
}

/* The topics of the filter that had an event after `since`, as the inside of
 * a JSON array. A waiter that cannot be told exactly gets `reset`: its number
 * is from another agent run, or an event had no slot in the topic table. */
static int changed_topics(
    const struct c300x_ui_events *events,
    const char *filter,
    unsigned long since,
    char *list,
    size_t list_len,
    int *reset
)
{
    size_t used = 0;
    size_t index;
    int count = 0;

    list[0] = '\0';
    *reset = since > events->revision || events->unlisted_revision > since;
    for (index = 0; index < C300X_UI_EVENT_MAX_TOPICS; index++) {
        const struct c300x_ui_event_topic *topic = &events->topics[index];
        int written;

        if (topic->name[0] == '\0' || topic->revision <= since || since > events->revision
            || !filter_wants(filter, topic->name)) {
            continue;
        }
        /* Topic names are validated event names: nothing to escape. */
        written = snprintf(list + used, list_len - used, "%s\"%s\"", count > 0 ? "," : "", topic->name);
        if (written < 0 || (size_t)written >= list_len - used) {
            list[used] = '\0';
            *reset = 1;
            break;
        }
        used += (size_t)written;
        count++;
    }
    return count > 0 || *reset;
}

static void ui_event_send(
    const struct c300x_ui_events *events,
    int client_fd,
    const char *filter,
    unsigned long since,
    int report,
    c300x_ui_event_send_json_fn send_json_fn,
    void *ctx
)
{
    char body[C300X_UI_EVENT_MAX_TOPICS * (C300X_UI_EVENT_TOPIC_LEN + 3) + 160];
    char list[C300X_UI_EVENT_MAX_TOPICS * (C300X_UI_EVENT_TOPIC_LEN + 3)];
    int reset = 0;
    int changed = report && changed_topics(events, filter, since, list, sizeof(list), &reset);

    if (!changed) {
        list[0] = '\0';
        reset = 0;
    }
    snprintf(
        body,
        sizeof(body),
        "{\"ok\":true,\"changed\":%s,\"revision\":%lu,\"topics\":[%s],\"reset\":%s}\n",
        changed ? "true" : "false",
        events->revision,
        list,
        reset ? "true" : "false"
    );
    send_json_fn(client_fd, 200, "OK", body, ctx);
}

static void close_waiter(
    struct c300x_ui_events *events,
    size_t index,
    int changed,
    c300x_ui_event_send_json_fn send_json_fn,
    void *ctx
)
{
    struct c300x_ui_event_waiter *waiter;
    int fd;

    if (index >= C300X_UI_EVENT_MAX_WAITERS) {
        return;
    }
    waiter = &events->waiters[index];
    fd = waiter->fd;
    if (fd < 0) {
        return;
    }
    waiter->fd = -1;
    if (changed) {
        events->waiters_woken++;
    }
    ui_event_send(events, fd, waiter->topics, waiter->since, changed, send_json_fn, ctx);
    waiter->since = 0;
    waiter->deadline = 0;
    waiter->topics[0] = '\0';
    close_agent_socket(fd);
}

void c300x_ui_events_init(struct c300x_ui_events *events)
{
    size_t index;

    memset(events, 0, sizeof(*events));
    for (index = 0; index < C300X_UI_EVENT_MAX_WAITERS; index++) {
        events->waiters[index].fd = -1;
    }
}

int c300x_ui_events_waiter_count(const struct c300x_ui_events *events)
{
    int count = 0;
    size_t index;

    for (index = 0; index < C300X_UI_EVENT_MAX_WAITERS; index++) {
        if (events->waiters[index].fd >= 0) {
            count++;
        }
    }
    return count;
}

int c300x_ui_events_timeout_ms(const struct c300x_ui_events *events, time_t now)
{
    int timeout_ms = -1;
    size_t index;

    for (index = 0; index < C300X_UI_EVENT_MAX_WAITERS; index++) {
        if (events->waiters[index].fd >= 0) {
            timeout_ms = min_timeout_ms(
                timeout_ms,
                timeout_until_ms(now, events->waiters[index].deadline)
            );
        }
    }
    return timeout_ms;
}

static void record_topic(struct c300x_ui_events *events, const char *topic)
{
    size_t index;
    size_t free_index = C300X_UI_EVENT_MAX_TOPICS;

    if (strlen(topic) < C300X_UI_EVENT_TOPIC_LEN) {
        for (index = 0; index < C300X_UI_EVENT_MAX_TOPICS; index++) {
            if (strcmp(events->topics[index].name, topic) == 0) {
                free_index = index;
                break;
            }
            if (events->topics[index].name[0] == '\0' && free_index == C300X_UI_EVENT_MAX_TOPICS) {
                free_index = index;
            }
        }
    }
    if (free_index == C300X_UI_EVENT_MAX_TOPICS || topic[0] == '\0') {
        events->unlisted_revision = events->revision;
        return;
    }
    snprintf(events->topics[free_index].name, sizeof(events->topics[free_index].name), "%s", topic);
    events->topics[free_index].revision = events->revision;
}

int c300x_ui_events_notify(
    struct c300x_ui_events *events,
    const char *topic,
    c300x_ui_event_send_json_fn send_json_fn,
    void *ctx
)
{
    size_t index;
    int listening = 0;

    if (topic == NULL) {
        topic = "";
    }
    events->revision++;
    record_topic(events, topic);
    for (index = 0; index < C300X_UI_EVENT_MAX_WAITERS; index++) {
        const struct c300x_ui_event_waiter *waiter = &events->waiters[index];
        /* A waiter sleeps through the topics it did not ask for. */
        if (waiter->fd >= 0 && (events->unlisted_revision == events->revision
                || filter_wants(waiter->topics, topic))) {
            listening++;
            close_waiter(events, index, 1, send_json_fn, ctx);
        }
    }
    return listening;
}

void c300x_ui_events_expire_waiters(
    struct c300x_ui_events *events,
    time_t now,
    c300x_ui_event_send_json_fn send_json_fn,
    void *ctx
)
{
    size_t index;

    for (index = 0; index < C300X_UI_EVENT_MAX_WAITERS; index++) {
        if (events->waiters[index].fd >= 0 && events->waiters[index].deadline <= now) {
            close_waiter(events, index, 0, send_json_fn, ctx);
        }
    }
}

void c300x_ui_events_close_all(
    struct c300x_ui_events *events,
    c300x_ui_event_send_json_fn send_json_fn,
    void *ctx
)
{
    size_t index;

    for (index = 0; index < C300X_UI_EVENT_MAX_WAITERS; index++) {
        close_waiter(events, index, 0, send_json_fn, ctx);
    }
}

static void store_waiter(
    struct c300x_ui_events *events,
    size_t index,
    int client_fd,
    unsigned long since,
    const char *filter
)
{
    events->waiters[index].fd = client_fd;
    events->waiters[index].since = since;
    events->waiters[index].deadline = c300x_monotonic_seconds() + C300X_UI_EVENT_WAIT_SECONDS;
    snprintf(events->waiters[index].topics, sizeof(events->waiters[index].topics), "%s", filter);
}

int c300x_ui_events_filter(const char *topics, char *filter, size_t filter_len)
{
    const char *ptr;

    filter[0] = '\0';
    if (topics == NULL || topics[0] == '\0') {
        return 1;
    }
    for (ptr = topics; *ptr != '\0'; ptr++) {
        if (!((*ptr >= 'a' && *ptr <= 'z') || (*ptr >= '0' && *ptr <= '9')
                || *ptr == '_' || *ptr == '.' || *ptr == '-' || *ptr == ',')) {
            return 0;
        }
    }
    return snprintf(filter, filter_len, ",%s,", topics) < (int)filter_len;
}

int c300x_ui_events_next(
    struct c300x_ui_events *events,
    int client_fd,
    unsigned long since,
    const char *filter,
    c300x_ui_event_send_json_fn send_json_fn,
    void *ctx,
    int *overflowed
)
{
    char list[C300X_UI_EVENT_MAX_TOPICS * (C300X_UI_EVENT_TOPIC_LEN + 3)];
    int reset;
    size_t index;
    size_t oldest_index = 0;

    if (overflowed != NULL) {
        *overflowed = 0;
    }
    if (changed_topics(events, filter, since, list, sizeof(list), &reset)) {
        ui_event_send(events, client_fd, filter, since, 1, send_json_fn, ctx);
        return 1;
    }
    for (index = 0; index < C300X_UI_EVENT_MAX_WAITERS; index++) {
        if (events->waiters[index].fd < 0) {
            store_waiter(events, index, client_fd, since, filter);
            return 0;
        }
        if (events->waiters[index].deadline < events->waiters[oldest_index].deadline) {
            oldest_index = index;
        }
    }
    events->waiter_overflows++;
    if (overflowed != NULL) {
        *overflowed = 1;
    }
    close_waiter(events, oldest_index, 0, send_json_fn, ctx);
    store_waiter(events, oldest_index, client_fd, since, filter);
    return 0;
}

int c300x_ui_events_pollfds(
    const struct c300x_ui_events *events,
    struct pollfd *poll_fds,
    int *poll_slots,
    int max_fds
)
{
    int count = 0;
    size_t index;

    if (max_fds <= 0) {
        return 0;
    }
    for (index = 0; index < C300X_UI_EVENT_MAX_WAITERS; index++) {
        if (events->waiters[index].fd >= 0 && count < max_fds) {
            poll_slots[count] = (int)index;
            poll_fds[count].fd = events->waiters[index].fd;
            poll_fds[count].events = POLLIN | POLLRDHUP;
            poll_fds[count].revents = 0;
            count++;
        }
    }
    return count;
}

void c300x_ui_events_handle_pollfds(
    struct c300x_ui_events *events,
    const struct pollfd *poll_fds,
    const int *poll_slots,
    int poll_count,
    c300x_ui_event_send_json_fn send_json_fn,
    void *ctx
)
{
    int index;

    for (index = 0; index < poll_count; index++) {
        int slot = poll_slots[index];
        /* Earlier request handling can replace a waiter after poll(). */
        if (slot < 0 || slot >= C300X_UI_EVENT_MAX_WAITERS
            || events->waiters[slot].fd != poll_fds[index].fd) {
            continue;
        }
        if ((poll_fds[index].revents & (POLLIN | C300X_SOCKET_CLOSED_REVENTS)) != 0) {
            close_waiter(events, (size_t)slot, 0, send_json_fn, ctx);
        }
    }
}

void c300x_ui_events_status_json(
    const struct c300x_ui_events *events,
    char *out,
    size_t out_len
)
{
    snprintf(
        out,
        out_len,
        "{\"ok\":true,\"revision\":%lu,\"waiters\":%d,\"max_waiters\":%d,\"waiter_overflows\":%lu,"
        "\"waiters_woken\":%lu}\n",
        events->revision,
        c300x_ui_events_waiter_count(events),
        C300X_UI_EVENT_MAX_WAITERS,
        events->waiter_overflows,
        events->waiters_woken
    );
}
