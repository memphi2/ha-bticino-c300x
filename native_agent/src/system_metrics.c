#include "system_metrics.h"

#include "overlay_mount.h"
#include "string_util.h"

#include <stdio.h>
#include <string.h>
#include <unistd.h>

long long c300x_system_metrics_monotonic_ms(void)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) {
        return 0;
    }
    return (long long)now.tv_sec * 1000LL + now.tv_nsec / 1000000LL;
}

int c300x_system_metrics_instance_id(char *output, size_t output_len)
{
    unsigned char bytes[16];
    FILE *file;
    if (output_len < sizeof(bytes) * 2 + 1) {
        return 0;
    }
    file = fopen("/dev/urandom", "rb");
    if (file == NULL) {
        return 0;
    }
    size_t count = fread(bytes, 1, sizeof(bytes), file);
    fclose(file);
    if (count != sizeof(bytes)) {
        return 0;
    }
    for (size_t index = 0; index < sizeof(bytes); index++) {
        snprintf(output + index * 2, 3, "%02x", bytes[index]);
    }
    return 1;
}

static double read_temperature_c(const char **source)
{
    const char *paths[] = {
        "/sys/class/thermal/thermal_zone0/temp",
        "/sys/devices/virtual/thermal/thermal_zone0/temp",
        NULL,
    };
    for (size_t index = 0; paths[index] != NULL; index++) {
        FILE *file = fopen(paths[index], "r");
        double value;
        if (file == NULL) {
            continue;
        }
        if (fscanf(file, "%lf", &value) == 1) {
            fclose(file);
            *source = paths[index];
            if (value > 1000.0 || value < -1000.0) {
                value /= 1000.0;
            }
            return value;
        }
        fclose(file);
    }
    *source = NULL;
    return -100000.0;
}

/* Every station keeps its root and data partition on this eMMC; field 7 of
 * the kernel's disk counters is the sectors written since the boot. */
static int read_flash_written(long long *bytes)
{
    FILE *file = fopen("/sys/block/mmcblk2/stat", "r");
    unsigned long long sectors;
    int fields;

    if (file == NULL) {
        return 0;
    }
    fields = fscanf(file, "%*u %*u %*u %*u %*u %*u %llu", &sectors);
    fclose(file);
    if (fields != 1) {
        return 0;
    }
    *bytes = (long long)(sectors * 512ULL);
    return 1;
}

/* The boot as wall-clock seconds; 0 when the kernel does not give it. */
static long long read_boot_time(void)
{
    FILE *file = fopen("/proc/stat", "r");
    char line[256];
    long long boot_time = 0;

    if (file == NULL) {
        return 0;
    }
    while (boot_time <= 0 && fgets(line, sizeof(line), file) != NULL) {
        if (sscanf(line, "btime %lld", &boot_time) != 1) {
            boot_time = 0;
        }
    }
    fclose(file);
    return boot_time > 0 ? boot_time : 0;
}

static long online_cpu_count(void)
{
    long count = sysconf(_SC_NPROCESSORS_ONLN);
    return count > 0 ? count : 1;
}

static double load_percent(double load_average, long cpu_count)
{
    if (cpu_count <= 0 || load_average < 0.0) {
        return 0.0;
    }
    return (load_average / (double)cpu_count) * 100.0;
}

static int read_cpu_idle_seconds(double *idle)
{
    FILE *file = fopen("/proc/uptime", "r");
    double uptime, idle_time;

    if (file == NULL) {
        return 0;
    }
    int fields = fscanf(file, "%lf %lf", &uptime, &idle_time);
    fclose(file);
    if (fields != 2 || !(uptime >= 0.0) || !(idle_time >= 0.0)) {
        return 0;
    }
    *idle = idle_time;
    return 1;
}

static void read_cpu_usage(struct system_metrics_sample *sample, const struct system_metrics_sample *previous)
{
    sample->cpu_count = online_cpu_count();
    sample->has_cpu_idle = read_cpu_idle_seconds(&sample->cpu_idle_seconds);
    if (!sample->has_cpu_idle || previous == NULL || !previous->has_cpu_idle
        || previous->sampled_monotonic_ms <= 0 || sample->sample_interval_ms <= 0
        || previous->cpu_count != sample->cpu_count || sample->cpu_idle_seconds < previous->cpu_idle_seconds) {
        return;
    }
    double budget = (double)sample->sample_interval_ms * sample->cpu_count / 1000.0;
    double idle = sample->cpu_idle_seconds - previous->cpu_idle_seconds;
    if (idle <= budget + 0.02 * sample->cpu_count) {
        sample->cpu_usage_percent = idle < budget ? 100.0 * (budget - idle) / budget : 0.0;
        sample->has_cpu_usage = 1;
    }
}

static int read_memory_metrics(
    long *total_kb,
    long *available_kb,
    long *used_kb,
    double *usage_percent
)
{
    FILE *file = fopen("/proc/meminfo", "r");
    char line[160];
    long total = -1;
    long available = -1;
    long free_kb = 0;
    long buffers = 0;
    long cached = 0;
    long reclaimable = 0;

    if (file == NULL) {
        return 0;
    }
    while (fgets(line, sizeof(line), file) != NULL) {
        char key[64];
        char unit[16];
        long value;

        if (sscanf(line, "%63s %ld %15s", key, &value, unit) < 2) {
            continue;
        }
        if (strcmp(key, "MemTotal:") == 0) {
            total = value;
        } else if (strcmp(key, "MemAvailable:") == 0) {
            available = value;
        } else if (strcmp(key, "MemFree:") == 0) {
            free_kb = value;
        } else if (strcmp(key, "Buffers:") == 0) {
            buffers = value;
        } else if (strcmp(key, "Cached:") == 0) {
            cached = value;
        } else if (strcmp(key, "SReclaimable:") == 0) {
            reclaimable = value;
        }
    }
    fclose(file);
    if (total <= 0) {
        return 0;
    }
    if (available < 0) {
        available = free_kb + buffers + cached + reclaimable;
    }
    if (available < 0) {
        available = 0;
    }
    if (available > total) {
        available = total;
    }
    *total_kb = total;
    *available_kb = available;
    *used_kb = total - available;
    *usage_percent = ((double)*used_kb / (double)total) * 100.0;
    return 1;
}

int c300x_system_metrics_read_sample(
    struct system_metrics_sample *sample,
    const struct system_metrics_sample *previous
)
{
    double loads[3] = {0.0, 0.0, 0.0};
    double temperature;
    const char *temperature_source = NULL;
    FILE *load_file;

    memset(sample, 0, sizeof(*sample));
    sample->sampled_monotonic_ms = c300x_system_metrics_monotonic_ms();
    sample->sample_sequence = previous != NULL ? previous->sample_sequence + 1 : 1;
    if (previous != NULL) {
        c300x_copy_string(sample->instance_id, sizeof(sample->instance_id), previous->instance_id);
        sample->sample_interval_ms = sample->sampled_monotonic_ms - previous->sampled_monotonic_ms;
        sample->sample_interval_seconds = previous->sample_interval_seconds;
        sample->heartbeat_seconds = previous->heartbeat_seconds;
    }
    read_cpu_usage(sample, previous);
    load_file = fopen("/proc/loadavg", "r");
    if (load_file != NULL) {
        if (fscanf(load_file, "%lf %lf %lf", &loads[0], &loads[1], &loads[2]) != 3) {
            loads[0] = 0.0;
            loads[1] = 0.0;
            loads[2] = 0.0;
        }
        fclose(load_file);
    }
    sample->load_1m = loads[0];
    sample->load_5m = loads[1];
    sample->load_15m = loads[2];
    sample->load_1m_percent = load_percent(loads[0], sample->cpu_count);
    sample->load_5m_percent = load_percent(loads[1], sample->cpu_count);
    sample->load_15m_percent = load_percent(loads[2], sample->cpu_count);
    if (read_memory_metrics(
        &sample->memory_total_kb,
        &sample->memory_available_kb,
        &sample->memory_used_kb,
        &sample->memory_usage_percent
    )) {
        sample->has_memory = 1;
    }
    temperature = read_temperature_c(&temperature_source);
    if (temperature_source != NULL) {
        sample->has_temperature = 1;
        sample->temperature_c = temperature;
        c300x_copy_string(
            sample->temperature_source,
            sizeof(sample->temperature_source),
            temperature_source
        );
    }
    if (read_flash_written(&sample->flash_written_bytes)) {
        sample->has_flash_written = 1;
        sample->flash_written_at_start = previous != NULL && previous->has_flash_written
            ? previous->flash_written_at_start : sample->flash_written_bytes;
    }
    sample->overlay_ram_bytes = c300x_overlay_ram_bytes();
    sample->boot_time = read_boot_time();
    /* The monitor fills in the Wi-Fi worker's last reading. */
    sample->wifi.power_save = -1;
    return 1;
}

int c300x_system_metrics_json(
    const struct system_metrics_sample *sample,
    int include_ok,
    char *body,
    size_t body_len
)
{
    const char *prefix = include_ok ? "{\"ok\":true," : "{";
    char cpu_usage_json[512];
    char memory_json[1024];
    char temperature_json[2048];
    char wifi_json[512];
    char flash_json[224];
    size_t used = 0;
    long long sample_age_ms = c300x_system_metrics_monotonic_ms() - sample->sampled_monotonic_ms;
    if (sample_age_ms < 0) {
        sample_age_ms = 0;
    }

    if (sample->has_cpu_usage) {
        snprintf(cpu_usage_json, sizeof(cpu_usage_json), "%.1f", sample->cpu_usage_percent);
    } else {
        snprintf(cpu_usage_json, sizeof(cpu_usage_json), "null");
    }
    if (sample->has_memory) {
        snprintf(
            memory_json,
            sizeof(memory_json),
            "\"memory_total_kb\":%ld,\"memory_available_kb\":%ld,\"memory_used_kb\":%ld,\"memory_usage_percent\":%.1f",
            sample->memory_total_kb,
            sample->memory_available_kb,
            sample->memory_used_kb,
            sample->memory_usage_percent
        );
    } else {
        snprintf(
            memory_json,
            sizeof(memory_json),
            "\"memory_total_kb\":null,\"memory_available_kb\":null,\"memory_used_kb\":null,\"memory_usage_percent\":null"
        );
    }
    if (sample->has_temperature) {
        snprintf(
            temperature_json,
            sizeof(temperature_json),
            "\"temperature_c\":%.1f,\"temperature_source\":\"%s\"",
            sample->temperature_c,
            sample->temperature_source
        );
    } else {
        snprintf(
            temperature_json,
            sizeof(temperature_json),
            "\"temperature_c\":null,\"temperature_source\":null"
        );
    }
    if (sample->has_flash_written) {
        snprintf(flash_json, sizeof(flash_json), "\"flash_written_bytes\":%lld,\"flash_written_since_agent_start_bytes\":%lld",
            sample->flash_written_bytes, sample->flash_written_bytes - sample->flash_written_at_start);
    } else {
        snprintf(flash_json, sizeof(flash_json), "\"flash_written_bytes\":null,\"flash_written_since_agent_start_bytes\":null");
    }
    if (sample->overlay_ram_bytes >= 0) {
        size_t length = strlen(flash_json);
        snprintf(flash_json + length, sizeof(flash_json) - length, ",\"overlay_ram_bytes\":%lld", sample->overlay_ram_bytes);
    } else {
        strncat(flash_json, ",\"overlay_ram_bytes\":null", sizeof(flash_json) - strlen(flash_json) - 1);
    }
    if (sample->boot_time > 0) {
        size_t length = strlen(flash_json);
        snprintf(flash_json + length, sizeof(flash_json) - length, ",\"boot_time\":%lld", sample->boot_time);
    } else {
        strncat(flash_json, ",\"boot_time\":null", sizeof(flash_json) - strlen(flash_json) - 1);
    }
    if (!c300x_wifi_link_json(&sample->wifi, "wifi_", wifi_json, sizeof(wifi_json))) {
        return 0;
    }
    return c300x_appendf(
        body,
        body_len,
        &used,
        "%s\"instance_id\":\"%s\",\"sample_sequence\":%llu,\"sample_age_ms\":%lld,\"sample_interval_ms\":%lld,\"sample_interval_seconds\":%d,\"heartbeat_seconds\":%d,\"cpu_count\":%ld,\"cpu_usage_percent\":%s,\"load_1m\":%.2f,\"load_5m\":%.2f,\"load_15m\":%.2f,\"load_1m_percent\":%.1f,\"load_5m_percent\":%.1f,\"load_15m_percent\":%.1f,%s,%s,%s,%s}",
        prefix,
        sample->instance_id,
        sample->sample_sequence,
        sample_age_ms,
        sample->sample_interval_ms,
        sample->sample_interval_seconds,
        sample->heartbeat_seconds,
        sample->cpu_count,
        cpu_usage_json,
        sample->load_1m,
        sample->load_5m,
        sample->load_15m,
        sample->load_1m_percent,
        sample->load_5m_percent,
        sample->load_15m_percent,
        memory_json,
        temperature_json,
        flash_json,
        wifi_json
    );
}
