/* A waiter names its topics: it sleeps through the others and is told
 * exactly which of its own changed. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>
#include "../src/http_util.h"
#include "../src/time_util.h"
#include "../src/ui_events.h"

static char answer[1024];

static void respond(int fd, int status, const char *reason, const char *body, void *context)
{
    (void)fd;
    (void)reason;
    (void)context;
    assert(status == 200);
    snprintf(answer, sizeof(answer), "%s", body);
}

static struct c300x_ui_events events;
static int pairs[16][2];
static int pair_count;

/* Returns 1 when answered at once (the body is in `answer`), 0 when kept. */
static int ask(unsigned long since, const char *topics)
{
    char filter[C300X_UI_EVENT_FILTER_LEN];
    int overflowed = 0;

    assert(c300x_ui_events_filter(topics, filter, sizeof(filter)));
    assert(pair_count < 16);
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, pairs[pair_count]) == 0);
    answer[0] = '\0';
    int answered = c300x_ui_events_next(&events, pairs[pair_count][0], since, filter, respond, NULL, &overflowed);
    if (answered) close(pairs[pair_count][0]);
    pair_count++;
    return answered;
}

static int notify(const char *topic)
{
    answer[0] = '\0';
    return c300x_ui_events_notify(&events, topic, respond, NULL);
}

#define ANSWER(text) assert(strcmp(answer, text "\n") == 0)

int main(void)
{
    char filter[C300X_UI_EVENT_FILTER_LEN];
    char long_list[C300X_UI_EVENT_FILTER_LEN + 8];
    char status[224];
    char name[32];

    c300x_ui_events_init(&events);

    /* The filter is a list of event names. */
    assert(c300x_ui_events_filter("", filter, sizeof(filter)) && filter[0] == '\0');
    assert(c300x_ui_events_filter(NULL, filter, sizeof(filter)) && filter[0] == '\0');
    assert(c300x_ui_events_filter("memos,display_bridge.state", filter, sizeof(filter)));
    assert(strcmp(filter, ",memos,display_bridge.state,") == 0);
    assert(!c300x_ui_events_filter("memos\"", filter, sizeof(filter)));
    assert(!c300x_ui_events_filter("Memos", filter, sizeof(filter)));
    memset(long_list, 'a', sizeof(long_list) - 1);
    long_list[sizeof(long_list) - 1] = '\0';
    assert(!c300x_ui_events_filter(long_list, filter, sizeof(filter)));

    /* The home page sleeps through a hundred dashboard events. */
    assert(ask(0, "memos,notifications") == 0);
    for (int i = 0; i < 100; i++) {
        assert(notify("alarm") == 0);
        assert(answer[0] == '\0');
    }
    assert(events.revision == 100 && c300x_ui_events_waiter_count(&events) == 1);
    assert(events.waiters_woken == 0);
    /* A topic that only starts like one of its own is not its own. */
    assert(notify("memo") == 0 && notify("memos.changed") == 0);
    /* Its own topic wakes it, and the answer names that topic only. */
    assert(notify("memos") == 1);
    ANSWER("{\"ok\":true,\"changed\":true,\"revision\":103,\"topics\":[\"memos\"],\"reset\":false}");
    assert(c300x_ui_events_waiter_count(&events) == 0 && events.waiters_woken == 1);
    /* Nobody listens now: the caller is told. */
    assert(notify("memos") == 0);

    /* Asking again with the revision of the answer: the event that came in
     * between is reported at once, the foreign ones are not. */
    notify("alarm");
    notify("notifications");
    assert(ask(103, "memos,notifications") == 1);
    ANSWER("{\"ok\":true,\"changed\":true,\"revision\":106,\"topics\":[\"memos\",\"notifications\"],\"reset\":false}");
    assert(ask(106, "memos,notifications") == 0);
    /* A page with other topics and an old revision is answered for its own. */
    assert(ask(50, "alarm") == 1);
    ANSWER("{\"ok\":true,\"changed\":true,\"revision\":106,\"topics\":[\"alarm\"],\"reset\":false}");
    /* An old revision alone is no reason: none of its topics changed since. */
    assert(ask(104, "alarm") == 1);
    assert(ask(105, "alarm") == 0);
    /* No topics named: every event counts, as for a script that watches. */
    assert(ask(105, "") == 1);
    ANSWER("{\"ok\":true,\"changed\":true,\"revision\":106,\"topics\":[\"notifications\"],\"reset\":false}");
    assert(ask(106, "") == 0);
    assert(notify("alarm") == 2);
    assert(c300x_ui_events_waiter_count(&events) == 1);

    /* A waiter that sleeps to its deadline learns the current revision. */
    c300x_ui_events_expire_waiters(&events, c300x_monotonic_seconds() + C300X_UI_EVENT_WAIT_SECONDS + 1, respond, NULL);
    ANSWER("{\"ok\":true,\"changed\":false,\"revision\":107,\"topics\":[],\"reset\":false}");
    assert(c300x_ui_events_waiter_count(&events) == 0 && events.waiters_woken == 3);

    /* A number from another agent run cannot be compared: everything may have changed. */
    assert(ask(5000, "memos") == 1);
    ANSWER("{\"ok\":true,\"changed\":true,\"revision\":107,\"topics\":[],\"reset\":true}");

    /* More topics than the table holds: the event wakes everybody, and who
     * asks with an older revision is told that it cannot be answered exactly. */
    assert(ask(107, "memos") == 0);
    for (int i = 0; i < C300X_UI_EVENT_MAX_TOPICS; i++) {
        snprintf(name, sizeof(name), "extra.topic%d", i);
        if (notify(name) > 0) snprintf(status, sizeof(status), "%s", answer);
    }
    assert(strstr(status, "\"reset\":true") != NULL && strstr(status, "\"changed\":true") != NULL);
    assert(c300x_ui_events_waiter_count(&events) == 0);
    unsigned long unlisted = events.unlisted_revision;
    assert(unlisted > 107 && unlisted == events.revision);
    assert(ask(unlisted - 1, "memos") == 1);
    assert(strstr(answer, "\"reset\":true") != NULL);
    assert(ask(unlisted, "memos") == 0);
    /* The known topics keep working after that. */
    assert(notify("memos") == 1);
    assert(strstr(answer, "\"topics\":[\"memos\"],\"reset\":false") != NULL);

    c300x_ui_events_status_json(&events, status, sizeof(status));
    assert(strstr(status, "\"waiters\":0,") != NULL && strstr(status, "\"waiters_woken\":5}") != NULL);
    assert(status[strlen(status) - 1] == '\n');

    c300x_ui_events_close_all(&events, respond, NULL);
    for (int i = 0; i < pair_count; i++) close(pairs[i][1]);
    c300x_http_outputs_close();
    return 0;
}
