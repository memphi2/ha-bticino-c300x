#include "audio_level.h"

#include "audio_chip.h"
#include "audio_gain.h"
#include "audio_notch.h"
#include "hum_tap.h"
#include "media_audio.h"
#include "pthread_compat.h"
#include "time_util.h"

#include <stdio.h>
#include <string.h>

/* How often the packet path looks at the chip while sound flows: the HAL
 * changes the state, and with it the chip's gain, at its own time, mostly
 * around the start of the sound. For CHIP_START_MS after a start every packet
 * looks (bursts at most every CHIP_START_CHECK_MS), later every CHIP_CHECK_MS.
 * A start is a session boundary or the first packet after AUDIO_GAP_MS of
 * none. Before the hook has raised the gain the chip has no mark and a look
 * is one access(); with the mark it is one tmpfs read and one ALSA ioctl. */
#define CHIP_CHECK_MS 500
#define CHIP_START_MS 2000
#define CHIP_START_CHECK_MS 10
#define AUDIO_GAP_MS 100
/* The status counts a call as running until this long after its last packet
 * or until its session boundary. */
#define AUDIO_ACTIVE_MS 1000
/* The samples a packet is filtered in at a time. */
#define LEVEL_CHUNK 160

static pthread_mutex_t level_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t set_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_once_t level_once = PTHREAD_ONCE_INIT;

static struct {
    int door_db;
    int fine_db;
    int hum;
    int supported;
    int hook_ours;
    int chip_db;
    /* Counts every set() and session boundary: a chip read begun before
     * one is stale. */
    unsigned generation;
    long long chip_checked_ms;
    /* 0: no sound since the last session boundary. */
    long long audio_start_ms;
    long long last_audio_ms;
    const char *lever;
    struct c300x_audio_gain gain;
    struct c300x_notch_bank notch;
} level = {.lever = "unsupported"};

static void rebuild_locked(void)
{
    int db = c300x_audio_gain_clamp_db(level.fine_db + level.door_db - level.chip_db);
    if (db != level.gain.db) {
        c300x_audio_gain_init(&level.gain, db);
    }
}

static const char *lever_for(int door_db, int supported, int hook_ours)
{
    if (!supported) {
        return "unsupported";
    }
    if (door_db == 0) {
        return "off";
    }
    return hook_ours ? "ready" : "not_installed";
}

/* After a restart the hook still holds the door level and the filter that
 * were set; one of an older template is brought to this agent's first. */
static void level_init(void)
{
    int steps = 0;
    int hum = 0;
    int ours;
    int supported;

    (void)c300x_audio_chip_refresh(NULL, 0);
    ours = c300x_audio_chip_hook_state(&steps, &hum) == C300X_AUDIO_HOOK_OURS;
    supported = c300x_audio_chip_supported();

    pthread_mutex_lock(&level_lock);
    level.door_db = ours ? steps * C300X_AUDIO_CHIP_DB_PER_STEP : 0;
    level.hum = ours ? hum : C300X_HUM_FILTER_OFF;
    level.supported = supported;
    level.hook_ours = ours;
    level.lever = lever_for(level.door_db, supported, ours);
    c300x_audio_gain_init(&level.gain, level.door_db + level.fine_db);
    pthread_mutex_unlock(&level_lock);
}

static void ensure_init(void)
{
    pthread_once(&level_once, level_init);
}

void c300x_audio_level_start(void)
{
    ensure_init();
}

int c300x_audio_level_valid(int door_level_db, int fine_gain_db)
{
    return door_level_db >= 0 && door_level_db <= C300X_DOOR_LEVEL_MAX_DB
        && door_level_db % C300X_DOOR_LEVEL_STEP_DB == 0
        && fine_gain_db >= C300X_FINE_GAIN_MIN_DB && fine_gain_db <= C300X_FINE_GAIN_MAX_DB;
}

static const char *const hum_names[] = {"off", "mild", "strong"};

const char *c300x_hum_filter_name(int hum)
{
    return hum > C300X_HUM_FILTER_OFF && hum <= C300X_HUM_FILTER_STRONG ? hum_names[hum] : hum_names[0];
}

int c300x_hum_filter_parse(const char *name)
{
    for (int hum = C300X_HUM_FILTER_OFF; hum <= C300X_HUM_FILTER_STRONG; hum++) {
        if (name != NULL && strcmp(name, hum_names[hum]) == 0) {
            return hum;
        }
    }
    return -1;
}

static const char *lever_error(const char *error)
{
    static const char *const known[] = {"hook_foreign", "hook_missing"};
    for (size_t index = 0; index < sizeof(known) / sizeof(known[0]); index++) {
        if (strcmp(error, known[index]) == 0) {
            return known[index];
        }
    }
    return "write_failed";
}

int c300x_audio_level_set(int door_level_db, int fine_gain_db, int hum)
{
    char error[48] = "";
    int steps = door_level_db / C300X_DOOR_LEVEL_STEP_DB;
    int supported;
    int applied;
    int current = 0;
    int current_hum = C300X_HUM_FILTER_OFF;
    int ours;
    const char *lever;

    if (!c300x_audio_level_valid(door_level_db, fine_gain_db)
        || hum < C300X_HUM_FILTER_OFF || hum > C300X_HUM_FILTER_STRONG) {
        return 0;
    }
    ensure_init();
    pthread_mutex_lock(&set_lock);
    supported = c300x_audio_chip_supported();
    /* Stock without the filter, or no lever: our hook goes and the stub
     * comes back. Without the lever the filter is kept but not applied. */
    applied = c300x_audio_chip_apply(supported ? steps : 0, supported ? hum : C300X_HUM_FILTER_OFF,
        error, sizeof(error));
    ours = c300x_audio_chip_hook_state(&current, &current_hum) == C300X_AUDIO_HOOK_OURS;
    if (!ours) current_hum = C300X_HUM_FILTER_OFF;
    if (!supported) {
        lever = "unsupported";
    } else if (!applied) {
        lever = lever_error(error);
    } else {
        lever = lever_for(door_level_db, 1, ours && current == steps);
    }
    pthread_mutex_lock(&level_lock);
    level.door_db = door_level_db;
    level.fine_db = fine_gain_db;
    level.hum = supported ? current_hum : hum;
    level.supported = supported;
    level.hook_ours = ours;
    level.lever = lever;
    /* Without our hook the chip is at the profile's value again. */
    level.chip_db = ours ? level.chip_db : 0;
    level.chip_checked_ms = 0;
    level.generation++;
    rebuild_locked();
    pthread_mutex_unlock(&level_lock);
    pthread_mutex_unlock(&set_lock);
    return !supported || current_hum == hum;
}

int c300x_audio_level_set_notch(int step_mhz, int top_hz)
{
    if (step_mhz != 0 && !c300x_notch_bank_valid(step_mhz, top_hz)) {
        return 0;
    }
    ensure_init();
    pthread_mutex_lock(&level_lock);
    /* The same bank again keeps its state: no click when it is sent anew. */
    if (step_mhz != level.notch.step_mhz || (step_mhz != 0 && top_hz != level.notch.top_hz)) {
        c300x_notch_bank_init(&level.notch, step_mhz, top_hz);
    }
    pthread_mutex_unlock(&level_lock);
    return 1;
}

static int active_locked(void)
{
    return level.last_audio_ms != 0 && c300x_monotonic_ms() - level.last_audio_ms < AUDIO_ACTIVE_MS;
}

static const char *path_locked(void)
{
    if (level.door_db == 0 || !active_locked()) {
        return "none";
    }
    if (level.chip_db >= level.door_db) {
        return "chip";
    }
    return level.chip_db > 0 ? "chip_and_software" : "software";
}

size_t c300x_audio_level_json(char *out, size_t out_len)
{
    char notch[64] = "null";
    int written;
    int active;

    ensure_init();
    pthread_mutex_lock(&level_lock);
    /* Path and both gains describe the running call; without one nothing is
     * applied anywhere, so they agree on none and 0. */
    active = active_locked();
    if (level.notch.step_mhz != 0) {
        snprintf(notch, sizeof(notch), "{\"step_mhz\":%d,\"top_hz\":%d,\"notches\":%d}",
            level.notch.step_mhz, level.notch.top_hz, level.notch.count);
    }
    written = snprintf(out, out_len,
        "{\"door_level_db\":%d,\"fine_gain_db\":%d,\"door_level_path\":\"%s\","
        "\"chip_lever\":\"%s\",\"chip_gain_db\":%d,\"software_gain_db\":%d,"
        "\"hum_filter\":\"%s\",\"hum_filter_supported\":%s,\"hum_notch\":%s,\"hum_notch_supported\":true}",
        level.door_db, level.fine_db, path_locked(), level.lever,
        active ? level.chip_db : 0, active ? level.gain.db : 0,
        c300x_hum_filter_name(level.hum), level.supported ? "true" : "false", notch);
    pthread_mutex_unlock(&level_lock);
    return written > 0 && (size_t)written < out_len ? (size_t)written : 0;
}

void c300x_audio_level_session_boundary(void)
{
    ensure_init();
    pthread_mutex_lock(&level_lock);
    level.last_audio_ms = 0;
    level.chip_checked_ms = 0;
    level.chip_db = 0;
    level.generation++;
    rebuild_locked();
    c300x_notch_bank_reset(&level.notch);
    pthread_mutex_unlock(&level_lock);
}

/* Reads the chip outside the lock, as often as the start of the sound needs.
 * A set() or boundary meanwhile wins: the result was read with the old state
 * and is dropped; the next packet reads again. */
static void refresh_chip(void)
{
    long long now = c300x_monotonic_ms();
    long long interval;
    int check;
    int ours;
    int chip_db = 0;
    unsigned generation;

    pthread_mutex_lock(&level_lock);
    if (level.last_audio_ms == 0 || now - level.last_audio_ms >= AUDIO_GAP_MS) {
        level.audio_start_ms = now;
        level.chip_checked_ms = 0;
    }
    level.last_audio_ms = now;
    interval = now - level.audio_start_ms < CHIP_START_MS ? CHIP_START_CHECK_MS : CHIP_CHECK_MS;
    check = level.chip_checked_ms == 0 || now - level.chip_checked_ms >= interval;
    if (check) {
        level.chip_checked_ms = now;
    }
    ours = level.hook_ours;
    generation = level.generation;
    pthread_mutex_unlock(&level_lock);
    if (!check) {
        return;
    }
    if (ours && !c300x_audio_chip_current_db(&chip_db)) {
        chip_db = 0;
    }
    pthread_mutex_lock(&level_lock);
    if (generation == level.generation) {
        level.chip_db = chip_db;
        rebuild_locked();
    }
    pthread_mutex_unlock(&level_lock);
}

static size_t chunk_at(size_t at, size_t count)
{
    return count - at < LEVEL_CHUNK ? count - at : LEVEL_CHUNK;
}

/* Without notches PCMU stays PCMU: through the gain table, an exact copy at
 * 0 dB. With them it is decoded, cut, through the gain and encoded once. */
void c300x_audio_level_pcmu(unsigned char *data, size_t len, int apply)
{
    int16_t samples[LEVEL_CHUNK];

    if (!apply) {
        return;
    }
    ensure_init();
    refresh_chip();
    for (size_t at = 0; c300x_hum_tap_listening() && at < len; at += LEVEL_CHUNK) {
        size_t take = chunk_at(at, len);
        for (size_t index = 0; index < take; index++) {
            samples[index] = c300x_pcmu_decode(data[at + index]);
        }
        c300x_hum_tap_put(samples, take);
    }
    pthread_mutex_lock(&level_lock);
    if (level.notch.count == 0) {
        c300x_audio_gain_pcmu(&level.gain, data, len);
    }
    for (size_t at = 0; level.notch.count > 0 && at < len; at += LEVEL_CHUNK) {
        size_t take = chunk_at(at, len);
        for (size_t index = 0; index < take; index++) {
            samples[index] = c300x_pcmu_decode(data[at + index]);
        }
        c300x_notch_bank_run(&level.notch, samples, take);
        c300x_audio_gain_linear_to_pcmu(&level.gain, samples, data + at, take);
    }
    pthread_mutex_unlock(&level_lock);
}

void c300x_audio_level_to_pcmu(const int16_t *samples, unsigned char *out, size_t count, int apply)
{
    if (!apply) {
        for (size_t index = 0; index < count; index++) {
            out[index] = c300x_pcmu_encode(samples[index]);
        }
        return;
    }
    ensure_init();
    refresh_chip();
    c300x_hum_tap_put(samples, count);
    pthread_mutex_lock(&level_lock);
    if (level.notch.count == 0) {
        c300x_audio_gain_linear_to_pcmu(&level.gain, samples, out, count);
    }
    for (size_t at = 0; level.notch.count > 0 && at < count; at += LEVEL_CHUNK) {
        int16_t cut[LEVEL_CHUNK];
        size_t take = chunk_at(at, count);
        memcpy(cut, samples + at, take * sizeof(*cut));
        c300x_notch_bank_run(&level.notch, cut, take);
        c300x_audio_gain_linear_to_pcmu(&level.gain, cut, out + at, take);
    }
    pthread_mutex_unlock(&level_lock);
}
