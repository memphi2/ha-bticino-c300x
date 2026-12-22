#ifndef C300X_UI_EVENTS_H
#define C300X_UI_EVENTS_H

#include <poll.h>
#include <stddef.h>
#include <time.h>

#define C300X_UI_EVENT_MAX_WAITERS 4
#define C300X_UI_EVENT_WAIT_SECONDS 60
#define C300X_UI_EVENT_MAX_TOPICS 12
#define C300X_UI_EVENT_TOPIC_LEN 64
#define C300X_UI_EVENT_FILTER_LEN 192

struct c300x_ui_event_waiter {
    int fd;
    unsigned long since;
    time_t deadline;
    /* ",a,b," or empty for every topic. */
    char topics[C300X_UI_EVENT_FILTER_LEN];
};

struct c300x_ui_event_topic {
    char name[C300X_UI_EVENT_TOPIC_LEN];
    unsigned long revision;
};

struct c300x_ui_events {
    unsigned long revision;
    struct c300x_ui_event_waiter waiters[C300X_UI_EVENT_MAX_WAITERS];
    unsigned long waiter_overflows;
    unsigned long waiters_woken;
    /* The revision of the last event of each topic seen in this run. */
    struct c300x_ui_event_topic topics[C300X_UI_EVENT_MAX_TOPICS];
    /* The last event whose topic has no slot: it wakes and resets everyone. */
    unsigned long unlisted_revision;
};

typedef void (*c300x_ui_event_send_json_fn)(
    int client_fd,
    int status,
    const char *reason,
    const char *body,
    void *ctx
);

void c300x_ui_events_init(struct c300x_ui_events *events);
int c300x_ui_events_waiter_count(const struct c300x_ui_events *events);
int c300x_ui_events_timeout_ms(const struct c300x_ui_events *events, time_t now);
/* Returns how many sleeping waiters asked for the topic. */
int c300x_ui_events_notify(
    struct c300x_ui_events *events,
    const char *topic,
    c300x_ui_event_send_json_fn send_json_fn,
    void *ctx
);
void c300x_ui_events_expire_waiters(
    struct c300x_ui_events *events,
    time_t now,
    c300x_ui_event_send_json_fn send_json_fn,
    void *ctx
);
void c300x_ui_events_close_all(
    struct c300x_ui_events *events,
    c300x_ui_event_send_json_fn send_json_fn,
    void *ctx
);
/* Turns the `topics` query value into a waiter filter; 0 when it is not a
 * comma separated list of event names or too long. */
int c300x_ui_events_filter(const char *topics, char *filter, size_t filter_len);
/* Answers at once (returns 1) when a topic of the filter changed after
 * `since`, else keeps the client as a waiter (returns 0). */
int c300x_ui_events_next(
    struct c300x_ui_events *events,
    int client_fd,
    unsigned long since,
    const char *filter,
    c300x_ui_event_send_json_fn send_json_fn,
    void *ctx,
    int *overflowed
);
int c300x_ui_events_pollfds(
    const struct c300x_ui_events *events,
    struct pollfd *poll_fds,
    int *poll_slots,
    int max_fds
);
void c300x_ui_events_handle_pollfds(
    struct c300x_ui_events *events,
    const struct pollfd *poll_fds,
    const int *poll_slots,
    int poll_count,
    c300x_ui_event_send_json_fn send_json_fn,
    void *ctx
);
void c300x_ui_events_status_json(
    const struct c300x_ui_events *events,
    char *out,
    size_t out_len
);
#endif
