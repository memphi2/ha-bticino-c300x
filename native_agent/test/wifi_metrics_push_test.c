/* A Wi-Fi connection or power save change pushes the metrics sample at
 * once; signal and rate changes wait for the next push. Runs the real
 * monitor and change detection with a controlled clock and readings. */
#include "../src/system_metrics_monitor.h"
#include "../src/video_rtsp.h"
#include "../src/wifi_worker.h"

#include <assert.h>
#include <stdio.h>
#include <string.h>

static long long clock_ms = 1000;
static struct c300x_wifi_link link;

long long c300x_system_metrics_monotonic_ms(void) { return clock_ms; }
int c300x_system_metrics_instance_id(char *output, size_t output_len)
{
    snprintf(output, output_len, "%032d", 0);
    return 1;
}
int c300x_system_metrics_read_sample(struct system_metrics_sample *sample, const struct system_metrics_sample *previous)
{
    memset(sample, 0, sizeof(*sample));
    sample->sampled_monotonic_ms = clock_ms;
    sample->sample_sequence = previous ? previous->sample_sequence + 1 : 1;
    sample->wifi.power_save = -1;
    return 1;
}
void c300x_wifi_snapshot(struct c300x_wifi_link *out) { *out = link; }
void c300x_wifi_request_read(void) {}
void c300x_video_stop(struct c300x_video *video) { (void)video; }
void c300x_video_doorbell_call_hangup(struct c300x_video *video) { (void)video; }
void c300x_video_home_call_stop(struct c300x_video *video) { (void)video; }
void c300x_video_status(struct c300x_video *video, struct c300x_video_status *status)
{
    (void)video;
    memset(status, 0, sizeof(*status));
}

static int tick(const struct c300x_config *config, struct c300x_system_metrics_monitor *monitor)
{
    clock_ms += 30000;
    int push = c300x_system_metrics_monitor_tick(config, monitor, NULL, 0);
    if (push) c300x_system_metrics_monitor_delivered_sample(monitor, &monitor->last, 0);
    return push;
}

int main(void)
{
    struct c300x_config config;
    struct c300x_system_metrics_monitor monitor;
    memset(&config, 0, sizeof(config));
    config.system_metrics_enabled = config.system_metrics_watch = 1;
    config.system_metrics_sample_interval_seconds = 30;
    config.system_metrics_heartbeat_seconds = 3600;
    config.system_metrics_change_percent = 5;
    link = (struct c300x_wifi_link){.present = 1, .connected = 1, .has_signal = 1, .signal_dbm = -60,
                                    .has_tx_bitrate = 1, .tx_bitrate_100kbps = 650, .power_save = 1};
    assert(c300x_system_metrics_monitor_init(&config, &monitor));
    assert(tick(&config, &monitor) == 1);
    assert(tick(&config, &monitor) == 0);

    link.signal_dbm = -71;
    link.tx_bitrate_100kbps = 240;
    assert(tick(&config, &monitor) == 0);

    link.power_save = 0;
    assert(tick(&config, &monitor) == 1);
    assert(monitor.last_delivered.wifi.power_save == 0);
    assert(monitor.last_delivered.wifi.signal_dbm == -71);
    assert(tick(&config, &monitor) == 0);

    link.connected = 0;
    link.has_signal = 0;
    assert(tick(&config, &monitor) == 1);
    link.connected = 1;
    assert(tick(&config, &monitor) == 1);

    link = (struct c300x_wifi_link){.power_save = -1};
    assert(tick(&config, &monitor) == 1);
    assert(tick(&config, &monitor) == 0);
    puts("ok");
    return 0;
}
