#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static unsigned long long test_busy = 1000;
static unsigned long long test_idle = 99000;
static long long test_now_ms = 100000;
static unsigned test_proc_reads;
static unsigned test_temperature_reads;
static unsigned test_flash_reads;
static unsigned test_boot_reads;
static long long test_boot_time = 1797606177;
static unsigned long long test_sectors_written = 2048;
static unsigned test_random_reads;
static int test_random_unavailable;

static long metrics_sysconf(int key)
{
    if (key == _SC_NPROCESSORS_ONLN) {
        return 1;
    }
    assert(key == _SC_CLK_TCK);
    return 100;
}

static int metrics_clock_gettime(clockid_t clock_id, struct timespec *now)
{
    (void)clock_id;
    now->tv_sec = test_now_ms / 1000;
    now->tv_nsec = (test_now_ms % 1000) * 1000000;
    return 0;
}

static FILE *metrics_fopen(const char *path, const char *mode)
{
    assert(strcmp(mode, "r") == 0 || strcmp(mode, "rb") == 0);
    static char cpu[256];
    static char load[] = "0.01 0.01 0.01 1/100 100\n";
    static char memory[] = "MemTotal: 100000 kB\nMemAvailable: 80000 kB\n";
    if (strcmp(path, "/proc/uptime") == 0) {
        test_proc_reads++;
        snprintf(cpu, sizeof(cpu), "100000.00 %llu.%02llu\n", test_idle / 100, test_idle % 100);
        return fmemopen(cpu, strlen(cpu), "r");
    }
    if (strcmp(path, "/proc/loadavg") == 0) {
        test_proc_reads++;
        return fmemopen(load, strlen(load), "r");
    }
    if (strcmp(path, "/proc/meminfo") == 0) {
        test_proc_reads++;
        return fmemopen(memory, strlen(memory), "r");
    }
    if (strcmp(path, "/proc/stat") == 0) {
        static char stat[512];
        test_boot_reads++;
        snprintf(stat, sizeof(stat), "cpu  100 0 50 9000 0 0 0 0 0 0\nintr 12345 0 0 1797606177 0\nctxt 99\nbtime %lld\nprocesses 42\n",
            test_boot_time);
        return fmemopen(stat, strlen(stat), "r");
    }
    if (strcmp(path, "/sys/block/mmcblk2/stat") == 0) {
        static char disk[160];
        test_flash_reads++;
        snprintf(disk, sizeof(disk), "    10499    13078   473810    18270     2331     5891 %8llu     6940        0    19020    25200\n",
            test_sectors_written);
        return fmemopen(disk, strlen(disk), "r");
    }
    if (strncmp(path, "/sys/", 5) == 0) {
        test_temperature_reads++;
        return NULL;
    }
    assert(strcmp(path, "/dev/urandom") == 0);
    test_random_reads++;
    if (test_random_unavailable) {
        return NULL;
    }
    return fopen(path, mode);
}

#define fopen metrics_fopen
#define clock_gettime metrics_clock_gettime
#define sysconf metrics_sysconf
#include "../src/system_metrics.c"
#undef sysconf
#undef clock_gettime
#undef fopen
#include "../src/http.c"
#include "http_request_reader.h"
#include "../src/file_stat.h"

static void baseline(struct c300x_config *config, struct agent_runtime *runtime, time_t now, double percent)
{
    memset(runtime, 0, sizeof(*runtime));
    runtime->config = config;
    runtime->subscription_count = 1;
    runtime->subscriptions[0].event_count = 1;
    strcpy(runtime->subscriptions[0].names, "system.metrics_changed");
    runtime->network_online = 1;
    runtime->network_checked_at = time(NULL);
    test_busy = 1000;
    test_idle = 99000;
    c300x_system_metrics_monitor_init(config, &runtime->metrics);
    runtime->metrics.last.has_cpu_usage = 1;
    runtime->metrics.last.cpu_usage_percent = percent;
    runtime->metrics.next_sample_ms = test_now_ms + 30000;
    c300x_system_metrics_monitor_delivered_sample(&runtime->metrics, &runtime->metrics.last, now);
}

static void check_http_snapshot(struct c300x_config *config, struct agent_runtime *runtime, time_t now)
{
    int pair[2];
    char response[8192];
    baseline(config, runtime, now, 1.0);
    test_busy += 2;
    test_idle += 8;
    unsigned reads_before = test_proc_reads + test_temperature_reads + test_random_reads;
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, pair) == 0);
    handle_system_metrics(pair[0], runtime);
    close(pair[0]);
    ssize_t received = recv(pair[1], response, sizeof(response) - 1, 0);
    assert(received > 0);
    response[received] = '\0';
    close(pair[1]);
    assert(strstr(response, "\"cpu_usage_percent\":1.0") != NULL);
    assert(runtime->metrics.last_delivered.cpu_usage_percent == 1.0);
    assert(test_proc_reads + test_temperature_reads + test_random_reads == reads_before);
}

static void check_failed_push(struct c300x_config *config, struct agent_runtime *runtime, time_t now)
{
    baseline(config, runtime, now, 15.0);
    /* No queue is available: a local failure must not retain an old HTTP 200. */
    runtime->subscriptions[0].last_ok = 1;
    runtime->subscriptions[0].last_http_status = 200;
    test_busy += 30;
    test_idle += 2970;
    test_now_ms += 30000;
    system_metrics_dispatch_if_due(config, runtime, now + 30);
    assert(runtime->subscriptions[0].last_ok == 0);
    assert(runtime->subscriptions[0].last_http_status == 0);
    assert(strcmp(runtime->subscriptions[0].last_error, "callback_queue_full") == 0);
    assert(runtime->metrics.last_delivered.cpu_usage_percent == 15.0);
    assert(runtime->metrics.last_delivered_at == now);
    assert(c300x_recent_events_count(&runtime->recent_events) == 1);
    /* Returning to the delivered baseline must not erase the pending state. */
    test_busy += 450;
    test_idle += 2550;
    test_now_ms += 30000;
    system_metrics_dispatch_if_due(config, runtime, now + 60);
    assert(c300x_recent_events_count(&runtime->recent_events) == 2);
    c300x_recent_events_clear(&runtime->recent_events);
}

static pid_t start_callback(struct agent_runtime *runtime, const char *status)
{
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    struct sockaddr_in address = {.sin_family = AF_INET, .sin_addr.s_addr = htonl(INADDR_LOOPBACK)};
    socklen_t address_size = sizeof(address);
    assert(fd >= 0);
    assert(bind(fd, (struct sockaddr *)&address, sizeof(address)) == 0);
    assert(getsockname(fd, (struct sockaddr *)&address, &address_size) == 0);
    assert(listen(fd, 1) == 0);
    snprintf(runtime->subscriptions[0].callback_url,
        sizeof(runtime->subscriptions[0].callback_url), "http://127.0.0.1:%u/callback", ntohs(address.sin_port));
    pid_t child = fork();
    assert(child >= 0);
    if (child == 0) {
        alarm(5);
        int client = accept(fd, NULL, NULL);
        char request[8192];
        int too_large = 0;
        assert(client >= 0);
        assert(receive_http_request(client, request, sizeof(request), &too_large));
        assert(strstr(request, "system.metrics_changed") != NULL);
        assert(send_all_bytes(client, "HTTP/1.", 7));
        usleep(1000);
        assert(send_all_bytes(client, status, strlen(status)));
        close(client);
        close(fd);
        _exit(0);
    }
    close(fd);
    return child;
}

static void finish_callback(pid_t child, struct agent_runtime *runtime, time_t now)
{
    int status = 0;
    assert(waitpid(child, &status, 0) == child);
    assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
    struct pollfd completed = {.fd = c300x_callback_queue_fd(runtime->callbacks), .events = POLLIN};
    assert(poll(&completed, 1, 2000) == 1);
    apply_callback_results(runtime, now);
}

static void check_success_and_http_error(struct c300x_config *config, struct agent_runtime *runtime, time_t now)
{
    baseline(config, runtime, now, 15.0);
    pid_t child = start_callback(runtime, "1 503 Unavailable\r\nContent-Length: 0\r\n\r\n");
    runtime->callbacks = c300x_callback_queue_create();
    assert(runtime->callbacks != NULL);
    test_busy += 30;
    test_idle += 2970;
    test_now_ms += 30000;
    system_metrics_dispatch_if_due(config, runtime, now + 30);
    finish_callback(child, runtime, now + 30);
    assert(runtime->metrics.last_delivered.cpu_usage_percent == 15.0);
    assert(runtime->subscriptions[0].last_delivered_at[0] == '\0');

    child = start_callback(runtime, "1 200 OK\r\nContent-Length: 2\r\n\r\n{}");
    test_busy += 60;
    test_idle += 2940;
    test_now_ms += 30000;
    system_metrics_dispatch_if_due(config, runtime, now + 60);
    assert(runtime->metrics.last_delivered.cpu_usage_percent == 15.0);
    finish_callback(child, runtime, now + 60);
    assert(fabs(runtime->metrics.last_delivered.cpu_usage_percent - 2.0) < 0.001);
    assert(runtime->metrics.last_delivered_at == now + 60);
    assert(runtime->metrics.delivery_pending == 0);
    assert(runtime->subscriptions[0].last_ok == 1);
    assert(runtime->subscriptions[0].last_delivered_at[0] != '\0');

    int count = c300x_recent_events_count(&runtime->recent_events);
    test_busy += 60;
    test_idle += 2940;
    test_now_ms += 30000;
    system_metrics_dispatch_if_due(config, runtime, now + 90);
    assert(c300x_recent_events_count(&runtime->recent_events) == count);

    child = start_callback(runtime, "1 200 OK\r\nContent-Length: 2\r\n\r\n{}");
    test_busy += 900;
    test_idle += 2100;
    test_now_ms += 30000;
    system_metrics_dispatch_if_due(config, runtime, now + 120);
    runtime->callback_generation++;
    finish_callback(child, runtime, now + 120);
    assert(runtime->metrics.last_delivered_at == now + 60);
    assert(fabs(runtime->metrics.last_delivered.cpu_usage_percent - 2.0) < 0.001);
    assert(runtime->metrics.delivery_pending);
    c300x_callback_queue_close(runtime->callbacks);
    runtime->callbacks = NULL;
    c300x_recent_events_clear(&runtime->recent_events);
}

static void check_sampling_and_clock(struct c300x_config *config, struct agent_runtime *runtime, time_t now)
{
    baseline(config, runtime, now, 1.0);
    long long due = runtime->metrics.next_sample_ms;
    unsigned long long sequence = runtime->metrics.last.sample_sequence;
    strcpy(runtime->subscriptions[0].callback_url, "invalid");
    test_busy += 2;
    test_idle += 8;
    system_metrics_dispatch_now(config, runtime, now);
    assert(runtime->metrics.next_sample_ms == due);
    assert(runtime->metrics.last.sample_sequence == sequence);
    system_metrics_dispatch_if_due(config, runtime, now + 36000);
    assert(runtime->metrics.last.sample_sequence == sequence);
    test_busy += 28;
    test_idle += 2962;
    test_now_ms += 30000;
    system_metrics_dispatch_if_due(config, runtime, now - 36000);
    assert(runtime->metrics.last.sample_sequence == sequence + 1);
    assert(runtime->metrics.last.sample_interval_ms == 30000);
    assert(fabs(runtime->metrics.last.cpu_usage_percent - 1.0) < 0.001);
    char json[2048];
    test_now_ms += 125;
    assert(c300x_system_metrics_json(&runtime->metrics.last, 1, json, sizeof(json)));
    assert(strstr(json, "\"sample_age_ms\":125") != NULL);
    assert(strstr(json, "\"sample_sequence\":2") != NULL);
    c300x_recent_events_clear(&runtime->recent_events);
}

static void check_initial_and_precision(struct c300x_config *config, struct agent_runtime *runtime)
{
    memset(runtime, 0, sizeof(*runtime));
    assert(c300x_system_metrics_monitor_init(config, &runtime->metrics));
    assert(runtime->subscription_count == 0);
    assert(runtime->metrics.initialized);
    char first_instance[33];
    strcpy(first_instance, runtime->metrics.last.instance_id);
    assert(strlen(first_instance) == 32);
    assert(!runtime->metrics.last.has_cpu_usage);
    assert(runtime->metrics.last.sample_sequence == 1);
    assert(c300x_system_metrics_monitor_init(config, &runtime->metrics));
    assert(strcmp(first_instance, runtime->metrics.last.instance_id) != 0);

    struct system_metrics_sample previous = runtime->metrics.last;
    previous.has_cpu_usage = 1;
    previous.cpu_usage_percent = 1.0;
    struct system_metrics_sample current = previous;
    /* CPU counts like load and memory: by the configured points against the
     * last delivered value, not by the displayed tenth. */
    assert(config->system_metrics_change_percent == 5);
    current.cpu_usage_percent = 1.06;
    assert(!c300x_system_metrics_changed(config, &previous, &current));
    current.cpu_usage_percent = 5.9;
    assert(!c300x_system_metrics_changed(config, &previous, &current));
    current.cpu_usage_percent = 6.0;
    assert(c300x_system_metrics_changed(config, &previous, &current));
    previous.cpu_usage_percent = 40.0;
    current.cpu_usage_percent = 35.1;
    assert(!c300x_system_metrics_changed(config, &previous, &current));
    current.cpu_usage_percent = 35.0;
    assert(c300x_system_metrics_changed(config, &previous, &current));
    config->system_metrics_change_percent = 2;
    current.cpu_usage_percent = 38.1;
    assert(!c300x_system_metrics_changed(config, &previous, &current));
    current.cpu_usage_percent = 38.0;
    assert(c300x_system_metrics_changed(config, &previous, &current));
    config->system_metrics_change_percent = 5;
    /* Leaving the range in which every sample is pushed is a change, so the
     * last high value does not stand until the heartbeat. */
    previous.cpu_usage_percent = 91.0;
    current.cpu_usage_percent = 89.0;
    assert(c300x_system_metrics_changed(config, &previous, &current));
    previous.cpu_usage_percent = 89.0;
    current.cpu_usage_percent = 88.0;
    assert(!c300x_system_metrics_changed(config, &previous, &current));
    current.cpu_usage_percent = 90.0;
    assert(c300x_system_metrics_changed(config, &previous, &current));
    previous.cpu_usage_percent = 1.0;
    current = previous;
    current.has_cpu_usage = 0;
    assert(c300x_system_metrics_changed(config, &previous, &current));
}

static void check_heartbeat_and_watchdog(struct c300x_config *config, struct agent_runtime *runtime, time_t now)
{
    baseline(config, runtime, now, 1.0);
    strcpy(runtime->subscriptions[0].callback_url, "invalid");
    for (int index = 1; index <= 20; index++) {
        test_now_ms += 30000;
        test_busy += 30;
        test_idle += 2970;
        system_metrics_dispatch_if_due(config, runtime, now + index * 30);
        assert(c300x_recent_events_count(&runtime->recent_events) == (index == 20 ? 1 : 0));
    }
    c300x_recent_events_clear(&runtime->recent_events);
    baseline(config, runtime, now, 95.0);
    strcpy(runtime->subscriptions[0].callback_url, "invalid");
    test_now_ms += 30000;
    test_busy += 2850;
    test_idle += 150;
    system_metrics_dispatch_if_due(config, runtime, now + 30);
    assert(c300x_recent_events_count(&runtime->recent_events) == 1);
    time_t high_since = (time_t)(test_now_ms / 1000) + 1;
    assert(runtime->metrics.high_cpu_since == high_since);
    c300x_recent_events_clear(&runtime->recent_events);
    /* The wall clock jumps an hour ahead 30 s later: still no trip. */
    test_now_ms += 30000;
    test_busy += 2850;
    test_idle += 150;
    system_metrics_dispatch_if_due(config, runtime, now + 60 + 3600);
    assert(runtime->metrics.high_cpu_since == high_since);
    assert(runtime->metrics.watchdog_tripped_at == 0);
    c300x_recent_events_clear(&runtime->recent_events);
}

static void check_hourly_budget(struct c300x_config *config, struct agent_runtime *runtime, time_t now)
{
    for (int scenario = 0; scenario < 4; scenario++) {
        baseline(config, runtime, now, 1.0);
        runtime->subscription_count = scenario == 3 ? 0 : 1;
        unsigned proc_before = test_proc_reads;
        unsigned temperature_before = test_temperature_reads;
        unsigned random_before = test_random_reads;
        unsigned flash_before = test_flash_reads;
        unsigned boot_before = test_boot_reads;
        unsigned dispatches = 0;
        size_t payload_bytes = 0;
        for (int second = 1; second <= 3600; second++) {
            test_now_ms += 1000;
            if (second % 30 == 0) {
                unsigned busy = scenario == 1 && second % 60 == 0 ? 33 : 30;
                test_busy += busy;
                test_idle += 3000 - busy;
            }
            if (scenario == 3) {
                system_metrics_dispatch_if_due(config, runtime, now + second);
            } else if (c300x_system_metrics_monitor_tick(config, &runtime->metrics, NULL, now + second)) {
                assert(second % 30 == 0);
                char json[2048];
                assert(c300x_system_metrics_json(&runtime->metrics.last, 0, json, sizeof(json)));
                payload_bytes += strlen(json);
                dispatches++;
                if (scenario == 2) {
                    runtime->metrics.delivery_pending = 1;
                } else {
                    c300x_system_metrics_monitor_delivered_sample(&runtime->metrics, &runtime->metrics.last, now + second);
                }
            }
            assert(c300x_system_metrics_monitor_timeout_ms(&runtime->metrics) > 0);
        }
        assert(runtime->metrics.last.sample_sequence == 121);
        assert(test_proc_reads - proc_before == 360);
        assert(test_temperature_reads - temperature_before == 240);
        assert(test_flash_reads - flash_before == 120);
        assert(test_boot_reads - boot_before == 120);
        assert(test_random_reads == random_before);
        assert(c300x_recent_events_count(&runtime->recent_events) == 0);
        /* Failed heartbeats recur only on regular samples, not every loop tick. */
        assert(dispatches == (scenario == 0 ? 6u : scenario == 1 ? 6u : scenario == 2 ? 101u : 0u));
        printf("metrics audit scenario=%d samples=120 dispatches=%u metric_json_bytes=%zu\n",
            scenario, dispatches, payload_bytes);
    }
}

static void check_acknowledged_snapshot_is_not_replaced_by_newer_measurement(void)
{
    struct c300x_system_metrics_monitor monitor = {0};
    monitor.last.sample_sequence = 5;
    monitor.last.cpu_usage_percent = 50;
    struct system_metrics_sample sent = monitor.last;
    sent.sample_sequence = 3;
    sent.cpu_usage_percent = 10;
    c300x_system_metrics_monitor_delivered_sample(&monitor, &sent, 100);
    assert(monitor.last_delivered.sample_sequence == 3);
    assert(monitor.last_delivered.cpu_usage_percent == 10);
    assert(monitor.delivery_pending);
    c300x_system_metrics_monitor_delivered_sample(&monitor, &monitor.last, 101);
    assert(monitor.last_delivered.sample_sequence == 5);
    assert(!monitor.delivery_pending);
    c300x_system_metrics_monitor_delivered_sample(&monitor, &sent, 102);
    assert(monitor.last_delivered.sample_sequence == 5);
    assert(monitor.last_delivered_at == 101);
}

static void check_event_ids_do_not_depend_on_recent_buffer_fill(struct c300x_config *config, struct agent_runtime *runtime, time_t now)
{
    baseline(config, runtime, now, 1.0);
    strcpy(runtime->subscriptions[0].names, "test.event");
    char previous_id[128] = "";
    for (int i = 0; i < C300X_RECENT_EVENTS_CAPACITY * 3; i++) {
        dispatch_event(config, runtime, "test.event", "{}", 0);
        int count = c300x_recent_events_count(&runtime->recent_events);
        const char *event = c300x_recent_events_at(&runtime->recent_events, count - 1);
        char id[128];
        c300x_json_string_field(event, "event_id", id, sizeof(id));
        assert(id[0] != '\0');
        assert(strcmp(id, previous_id) != 0);
        assert(strstr(id, runtime->metrics.last.instance_id) != NULL);
        snprintf(previous_id, sizeof(previous_id), "%s", id);
    }
    c300x_recent_events_clear(&runtime->recent_events);
    dispatch_event(config, runtime, "test.event", "{}", 0);
    char id[128];
    c300x_json_string_field(c300x_recent_events_at(&runtime->recent_events, 0), "event_id", id, sizeof(id));
    assert(id[0] != '\0');
    assert(strcmp(id, previous_id) != 0);
    c300x_recent_events_clear(&runtime->recent_events);
}

static void check_identity_without_metrics(struct c300x_config *config, struct agent_runtime *runtime)
{
    struct c300x_config disabled = *config;
    unsigned reads_before = test_proc_reads + test_temperature_reads;
    char previous_id[128] = "";
    for (int enabled = 0; enabled <= 1; enabled++) {
        disabled.system_metrics_enabled = enabled;
        disabled.system_metrics_watch = !enabled;
        memset(runtime, 0, sizeof(*runtime));
        runtime->config = &disabled;
        runtime->subscription_count = 1;
        runtime->subscriptions[0].event_count = 1;
        strcpy(runtime->subscriptions[0].names, "test.event");
        runtime->network_online = 1;
        runtime->network_checked_at = time(NULL);
        assert(c300x_system_metrics_monitor_init(&disabled, &runtime->metrics));
        assert(!runtime->metrics.initialized);
        assert(strlen(runtime->metrics.last.instance_id) == 32);
        assert(c300x_system_metrics_monitor_timeout_ms(&runtime->metrics) == -1);
        dispatch_event(&disabled, runtime, "test.event", "{}", 0);
        char id[128];
        c300x_json_string_field(c300x_recent_events_at(&runtime->recent_events, 0), "event_id", id, sizeof(id));
        assert(id[0] != '\0');
        assert(strcmp(id, previous_id) != 0);
        snprintf(previous_id, sizeof(previous_id), "%s", id);
        c300x_recent_events_clear(&runtime->recent_events);
    }
    assert(test_proc_reads + test_temperature_reads == reads_before);
    test_random_unavailable = 1;
    assert(!c300x_system_metrics_monitor_init(&disabled, &runtime->metrics));
    test_random_unavailable = 0;
}

/* The disk counters of the station's eMMC give the bytes written since the
 * boot and, from the first sample on, since the agent started; the patched
 * content's size is what the overlay keeps in memory. */
static void check_flash_writes_and_overlay_memory(struct c300x_config *config, struct agent_runtime *runtime, time_t now)
{
    char run[] = "/tmp/metrics-overlay-XXXXXX";
    char path[256];
    char json[2048];
    FILE *file;
    long long blocks;
    c300x_file_stat status;

    assert(mkdtemp(run) != NULL);
    assert(setenv("C300X_OVERLAY_RUN", run, 1) == 0);
    snprintf(path, sizeof(path), "%s/live", run);
    assert(mkdir(path, 0755) == 0);
    snprintf(path, sizeof(path), "%s/live/pages", run);
    assert(mkdir(path, 0755) == 0);
    snprintf(path, sizeof(path), "%s/live/pages/Home.qml", run);
    assert((file = fopen(path, "w")) != NULL);
    for (int index = 0; index < 10000; index++) {
        fputc('x', file);
    }
    fclose(file);
    assert(c300x_path_stat(path, &status) == 0);
    blocks = (long long)status.st_blocks * 512;
    assert(blocks >= 10000);

    test_sectors_written = 2048;
    baseline(config, runtime, now, 1.0);
    test_sectors_written = 2048 + 6;
    test_now_ms += 30000;
    (void)c300x_system_metrics_monitor_tick(config, &runtime->metrics, NULL, now + 30);
    assert(c300x_system_metrics_json(&runtime->metrics.last, 0, json, sizeof(json)));
    assert(strstr(json, "\"flash_written_bytes\":1051648,") != NULL);
    assert(strstr(json, "\"flash_written_since_agent_start_bytes\":3072,") != NULL);
    snprintf(path, sizeof(path), "\"overlay_ram_bytes\":%lld,", blocks);
    assert(strstr(json, path) != NULL);

    snprintf(path, sizeof(path), "%s/live/pages/Home.qml", run);
    assert(unlink(path) == 0);
    snprintf(path, sizeof(path), "%s/live/pages", run);
    assert(rmdir(path) == 0);
    snprintf(path, sizeof(path), "%s/live", run);
    assert(rmdir(path) == 0);
    assert(rmdir(run) == 0);
    test_now_ms += 30000;
    (void)c300x_system_metrics_monitor_tick(config, &runtime->metrics, NULL, now + 60);
    assert(c300x_system_metrics_json(&runtime->metrics.last, 0, json, sizeof(json)));
    assert(strstr(json, "\"overlay_ram_bytes\":null,") != NULL);
    assert(unsetenv("C300X_OVERLAY_RUN") == 0);
}

/* The boot as the kernel gives it in /proc/stat, not the 'intr' line's numbers. */
static void check_boot_time(struct c300x_config *config, struct agent_runtime *runtime, time_t now)
{
    char json[2048];

    test_boot_time = 1797606177;
    baseline(config, runtime, now, 1.0);
    assert(c300x_system_metrics_json(&runtime->metrics.last, 0, json, sizeof(json)));
    assert(strstr(json, "\"boot_time\":1797606177,") != NULL);
    test_boot_time = 0;
    test_now_ms += 30000;
    (void)c300x_system_metrics_monitor_tick(config, &runtime->metrics, NULL, now + 30);
    assert(c300x_system_metrics_json(&runtime->metrics.last, 0, json, sizeof(json)));
    assert(strstr(json, "\"boot_time\":null,") != NULL);
    test_boot_time = 1797606177;
}

int main(void)
{
    struct c300x_config config;
    struct agent_runtime *runtime = calloc(1, sizeof(*runtime));
    time_t now = time(NULL);
    c300x_default_config(&config);
    config.mqtt_enabled = 0;
    assert(runtime != NULL);
    check_acknowledged_snapshot_is_not_replaced_by_newer_measurement();
    check_http_snapshot(&config, runtime, now);
    check_failed_push(&config, runtime, now);
    check_success_and_http_error(&config, runtime, now);
    check_sampling_and_clock(&config, runtime, now);
    check_initial_and_precision(&config, runtime);
    check_heartbeat_and_watchdog(&config, runtime, now);
    check_hourly_budget(&config, runtime, now);
    check_event_ids_do_not_depend_on_recent_buffer_fill(&config, runtime, now);
    check_identity_without_metrics(&config, runtime);
    check_flash_writes_and_overlay_memory(&config, runtime, now);
    check_boot_time(&config, runtime, now);
    free(runtime);
    return 0;
}
