/* Door level and fine adjustment: the gain curve, the chip hook and the
 * software share. Built with -DSTOCK_HOOK_SHA256/-DIP_PROFILE_SHA256 of the
 * synthetic stand-ins the runner writes; argv[1] is a scratch directory. */
#include <assert.h>

#include "../src/audio_gain.c"
#include "../src/audio_chip.c"
#include "../src/overlay.h"
#include "../src/audio_math.h"
#include "../src/video_audio_settings.h"
/* The chip read of audio_level.c, with a set() that can come in while it
 * runs outside the lock. */
int chip_read_racing(int *db);
long long test_clock(void);
#define c300x_audio_chip_current_db chip_read_racing
#define c300x_monotonic_ms test_clock
#include "../src/audio_level.c"
#undef c300x_monotonic_ms
#undef c300x_audio_chip_current_db

static long long clock_ms = 1000000;
long long test_clock(void) { return clock_ms; }

#include <sys/stat.h>
#include <sys/wait.h>

static int race_door_db = -1;

int chip_read_racing(int *db)
{
    int ok = c300x_audio_chip_current_db(db);
    if (race_door_db >= 0) {
        int door = race_door_db;
        race_door_db = -1;
        assert(c300x_audio_level_set(door, 0, 0));
    }
    return ok;
}

static int model = C300X_DEVICE_MODEL_C300X;
enum c300x_device_model c300x_device_model(void) { return (enum c300x_device_model)model; }
int c300x_device_identity_allows_writes(void) { return 1; }

static char dir[512];

static void path_of(char *out, size_t len, const char *name)
{
    assert((size_t)snprintf(out, len, "%s/%s", dir, name) < len);
}

static void put(const char *name, const char *text, mode_t mode)
{
    char path[640];
    FILE *fp;
    path_of(path, sizeof(path), name);
    fp = fopen(path, "w");
    assert(fp != NULL && fputs(text, fp) >= 0);
    assert(fchmod(fileno(fp), mode) == 0);
    assert(fclose(fp) == 0);
}

static char *get(const char *name)
{
    static char data[4096];
    char path[640];
    size_t got;
    FILE *fp;
    path_of(path, sizeof(path), name);
    fp = fopen(path, "r");
    if (fp == NULL) {
        return NULL;
    }
    got = fread(data, 1, sizeof(data) - 1, fp);
    data[got] = '\0';
    fclose(fp);
    return data;
}

static int exists(const char *name)
{
    char path[640];
    path_of(path, sizeof(path), name);
    return access(path, F_OK) == 0;
}

static void drop(const char *name)
{
    char path[640];
    path_of(path, sizeof(path), name);
    (void)unlink(path);
}

static void env(const char *key, const char *name)
{
    char path[640];
    path_of(path, sizeof(path), name);
    assert(setenv(key, path, 1) == 0);
}

static void test_gain_curve(void)
{
    struct c300x_audio_gain gain;

    c300x_audio_gain_init(&gain, 0);
    for (int code = 0; code < 256; code++) {
        unsigned char value = (unsigned char)code;
        c300x_audio_gain_pcmu(&gain, &value, 1);
        assert(value == code);
    }
    for (int sample = INT16_MIN; sample <= INT16_MAX; sample += 7) {
        unsigned char out;
        int16_t in = (int16_t)sample;
        c300x_audio_gain_linear_to_pcmu(&gain, &in, &out, 1);
        assert(out == c300x_pcmu_encode(in));
    }

    c300x_audio_gain_init(&gain, 6);
    assert(c300x_audio_gain_sample(&gain, 1000) == 1995);
    assert(c300x_audio_gain_sample(&gain, -1000) == -1995);
    assert(c300x_audio_gain_sample(&gain, 8000) == 15962);
    c300x_audio_gain_init(&gain, -6);
    assert(c300x_audio_gain_sample(&gain, 32767) == 16422);
    assert(c300x_audio_gain_sample(&gain, INT16_MIN) == -16423);
    c300x_audio_gain_init(&gain, 99);
    assert(gain.db == C300X_AUDIO_GAIN_MAX_DB);
    c300x_audio_gain_init(&gain, -99);
    assert(gain.db == C300X_AUDIO_GAIN_MIN_DB);

    /* The limiter: linear to -6 dBFS, monotonic, never past the ceiling,
     * symmetric; the PCMU table is the same curve. */
    for (int db = 1; db <= C300X_AUDIO_GAIN_MAX_DB; db++) {
        c300x_audio_gain_init(&gain, db);
        for (int sample = INT16_MIN; sample <= INT16_MAX; sample++) {
            int out = c300x_audio_gain_sample(&gain, (int16_t)sample);
            long long linear = ((long long)sample * gain.q16 + (sample >= 0 ? 32768 : -32768)) / 65536;
            if (linear <= LIMIT_KNEE && linear >= -LIMIT_KNEE) {
                assert(out == linear);
            }
            if (sample > INT16_MIN) {
                assert(c300x_audio_gain_sample(&gain, (int16_t)-sample) == -out);
            }
        }
        for (int code = 0; code < 256; code++) {
            assert(gain.pcmu[code] == c300x_pcmu_encode(c300x_audio_gain_sample(&gain, c300x_pcmu_decode((unsigned char)code))));
        }
    }
}

/* Every gain, every sample: monotonic, a gain above 0 dB never makes a sample
 * quieter and one below never louder, louder gains never give less, nothing
 * past the ceiling that was not there already, and 0 dB passes unchanged. */
static void test_gain_bounds(void)
{
    static int16_t below[65536];
    struct c300x_audio_gain gain;

    for (int db = C300X_AUDIO_GAIN_MIN_DB; db <= C300X_AUDIO_GAIN_MAX_DB; db++) {
        int previous = INT16_MIN;
        c300x_audio_gain_init(&gain, db);
        for (int sample = INT16_MIN; sample <= INT16_MAX; sample++) {
            int out = c300x_audio_gain_sample(&gain, (int16_t)sample);
            int in_mag = abs(sample);
            int out_mag = abs(out);
            int16_t *last = &below[sample - INT16_MIN];
            assert(out >= previous);
            assert(out == 0 || sample == 0 || (out < 0) == (sample < 0));
            if (db == 0) {
                assert(out == sample);
            } else if (db > 0) {
                assert(out_mag >= in_mag);
                assert(out_mag <= (in_mag > LIMIT_CEILING ? in_mag : LIMIT_CEILING));
                assert(out_mag >= abs(*last));
            } else {
                assert(out_mag <= in_mag);
            }
            if (db >= 0) {
                *last = (int16_t)out;
            }
            previous = out;
        }
    }
    /* The loud peaks the old knee bent below their input. */
    c300x_audio_gain_init(&gain, 3);
    assert(c300x_audio_gain_sample(&gain, 27004) >= 27004);
    c300x_audio_gain_init(&gain, 1);
    assert(c300x_audio_gain_sample(&gain, INT16_MAX) == INT16_MAX);
}

static const char stub[] = "#!/bin/bash\ncase \"$1\" in\n*) ;;\nesac\nexit 1\n";

/* The original, patched or not. */
static const char *original(void)
{
    static char data[4096];
    char target[640], path[700];
    FILE *fp;
    path_of(target, sizeof(target), "Audio_State.sh");
    assert(c300x_overlay_stock_path(target, path, sizeof(path)) && (fp = fopen(path, "r")) != NULL);
    data[fread(data, 1, sizeof(data) - 1, fp)] = '\0';
    fclose(fp);
    return data;
}

static void reset_device(void)
{
    char target[640];
    path_of(target, sizeof(target), "Audio_State.sh");
    assert(c300x_overlay_drop(target, NULL, 0));
    put("Audio_State.sh", stub, 0775);
    drop("mark");
    put("sout", "11\n", 0644);
}

static void test_chip(void)
{
    char error[64] = "";
    char hook[HOOK_MAX];
    int steps = -1;
    int db = -1;
    struct stat st;
    char path[640];

    reset_device();
    assert(c300x_audio_chip_supported());
    assert(c300x_audio_chip_hook_state(&steps, NULL) == C300X_AUDIO_HOOK_STOCK && steps == 0);

    /* +6 dB: the hook covers the stub and carries 13. */
    assert(c300x_audio_chip_apply(2, 0, error, sizeof(error)));
    assert(c300x_audio_chip_hook_state(&steps, NULL) == C300X_AUDIO_HOOK_OURS && steps == 2);
    assert(strstr(get("Audio_State.sh"), "\nV=13\n") != NULL);
    assert(strcmp(original(), stub) == 0);
    path_of(path, sizeof(path), "Audio_State.sh");
    assert(stat(path, &st) == 0 && (st.st_mode & 0777) == 0775);
    assert(c300x_audio_chip_apply(4, 0, error, sizeof(error)));
    assert(strstr(get("Audio_State.sh"), "\nV=15\n") != NULL);
    assert(strcmp(original(), stub) == 0);
    assert(c300x_audio_chip_render_hook(4, 0, hook, sizeof(hook)) == strlen(get("Audio_State.sh")));

    /* What the chip adds: only with the hook's mark, from the live value. */
    assert(c300x_audio_chip_current_db(&db) && db == 0);
    put("mark", "15\n", 0644);
    put("sout", "15\n", 0644);
    assert(c300x_audio_chip_current_db(&db) && db == 12);
    put("sout", "13\n", 0644);
    assert(c300x_audio_chip_current_db(&db) && db == 6);
    put("sout", "x\n", 0644);
    assert(c300x_audio_chip_current_db(&db) && db == 12);
    put("mark", "junk\n", 0644);
    assert(!c300x_audio_chip_current_db(&db) && db == 0);
    /* A mark that exists but does not parse (empty, half written): the live
     * value tells what the chip adds. */
    put("sout", "13\n", 0644);
    put("mark", "", 0644);
    assert(c300x_audio_chip_current_db(&db) && db == 6);
    put("mark", "junk\n", 0644);
    assert(c300x_audio_chip_current_db(&db) && db == 6);
    put("sout", "11\n", 0644);
    assert(c300x_audio_chip_current_db(&db) && db == 0);

    /* Stock: the stub comes back and a raised call is lowered now. */
    put("mark", "15\n", 0644);
    put("sout", "15\n", 0644);
    assert(c300x_audio_chip_apply(0, 0, error, sizeof(error)));
    assert(strcmp(get("Audio_State.sh"), stub) == 0);
    assert(atoi(get("sout")) == 11 && !exists("mark"));
    assert(c300x_audio_chip_apply(0, 0, error, sizeof(error)));

    /* Somebody else's hook is never touched. */
    put("Audio_State.sh", "#!/bin/sh\necho mine\n", 0755);
    assert(!c300x_audio_chip_apply(2, 0, error, sizeof(error)) && strcmp(error, "hook_foreign") == 0);
    assert(strcmp(get("Audio_State.sh"), "#!/bin/sh\necho mine\n") == 0);
    assert(c300x_audio_chip_apply(0, 0, error, sizeof(error)));
    assert(strcmp(get("Audio_State.sh"), "#!/bin/sh\necho mine\n") == 0);

    assert(!c300x_audio_chip_apply(5, 0, error, sizeof(error)));

    /* A hook of ours from another agent version: known by its marker line,
     * its level read from V=, rewritten to this version's template and put
     * back to the stub like any of ours. */
    reset_device();
    assert(c300x_audio_chip_apply(2, 0, error, sizeof(error)));
    put("Audio_State.sh", "#!/bin/sh\n# c300x-agent audio hook v0\nV=13\nexit 1\n", 0775);
    assert(c300x_audio_chip_hook_state(&steps, NULL) == C300X_AUDIO_HOOK_OURS && steps == 2);
    assert(c300x_audio_chip_apply(2, 0, error, sizeof(error)));
    assert(c300x_audio_chip_render_hook(2, 0, hook, sizeof(hook)) > 0 && strcmp(get("Audio_State.sh"), hook) == 0);
    put("Audio_State.sh", "#!/bin/sh\n# c300x-agent audio hook v9\nV=x\nexit 1\n", 0775);
    assert(c300x_audio_chip_hook_state(&steps, NULL) == C300X_AUDIO_HOOK_OURS && steps == 0);
    assert(c300x_audio_chip_apply(0, 0, error, sizeof(error)));
    assert(strcmp(get("Audio_State.sh"), stub) == 0);
    /* The marker alone in a file that is not a script is not ours. */
    put("Audio_State.sh", "echo\n# c300x-agent audio hook v1\nV=13\n", 0775);
    assert(c300x_audio_chip_hook_state(&steps, NULL) == C300X_AUDIO_HOOK_FOREIGN);
    put("Audio_State.sh", stub, 0775);

    /* No lever on another model, another profile or without amixer. */
    model = C300X_DEVICE_MODEL_C100X;
    assert(!c300x_audio_chip_supported());
    model = C300X_DEVICE_MODEL_C300X;
    put("IP_PE.cr", "other\n", 0644);
    assert(!c300x_audio_chip_supported());
    put("IP_PE.cr", "profile\n", 0644);
    put("amixer", "#!/bin/sh\n", 0644);
    assert(!c300x_audio_chip_supported());
    put("amixer", "#!/bin/sh\n", 0755);
    drop("sout");
    assert(!c300x_audio_chip_supported());
    put("sout", "11\n", 0644);
    assert(c300x_audio_chip_supported());
}

static int level_json_int(const char *json, const char *field)
{
    char key[64];
    const char *at;
    snprintf(key, sizeof(key), "\"%s\":", field);
    at = strstr(json, key);
    assert(at != NULL);
    return atoi(at + strlen(key));
}

static void level_json_has(const char *json, const char *text)
{
    if (strstr(json, text) == NULL) {
        fprintf(stderr, "%s lacks %s\n", json, text);
        assert(0);
    }
}

static int16_t pass(int16_t sample)
{
    unsigned char out;
    c300x_audio_level_to_pcmu(&sample, &out, 1, 1);
    return c300x_pcmu_decode(out);
}

static void test_level(void)
{
    char json[C300X_AUDIO_LEVEL_JSON_MAX];
    unsigned char pcmu[160];

    reset_device();
    assert(c300x_audio_level_json(json, sizeof(json)) > 0);
    level_json_has(json, "\"door_level_db\":0,\"fine_gain_db\":0,\"door_level_path\":\"none\",\"chip_lever\":\"off\"");

    assert(!c300x_audio_level_set(5, 0, 0) && !c300x_audio_level_set(15, 0, 0) && !c300x_audio_level_set(-3, 0, 0));
    assert(!c300x_audio_level_set(6, 11, 0) && !c300x_audio_level_set(6, -11, 0));

    /* The chip carries +6 during a raised call; the software stage adds only
     * the fine adjustment then. */
    assert(c300x_audio_level_set(6, -2, 0));
    assert(strstr(get("Audio_State.sh"), "\nV=13\n") != NULL);
    /* No call yet: path and both gains say nothing is applied, and agree. */
    assert(c300x_audio_level_json(json, sizeof(json)) > 0);
    level_json_has(json, "\"door_level_path\":\"none\",\"chip_lever\":\"ready\",\"chip_gain_db\":0,\"software_gain_db\":0");
    put("mark", "13\n", 0644);
    put("sout", "13\n", 0644);
    assert(pass(1000) == c300x_pcmu_decode(c300x_pcmu_encode(794)));
    assert(c300x_audio_level_json(json, sizeof(json)) > 0);
    assert(level_json_int(json, "chip_gain_db") == 6 && level_json_int(json, "software_gain_db") == -2);
    level_json_has(json, "\"door_level_path\":\"chip\"");

    /* Outside the raised state the door level goes to software. */
    drop("mark");
    level.chip_checked_ms = 0;
    assert(pass(1000) == c300x_pcmu_decode(c300x_pcmu_encode(1585)));
    assert(c300x_audio_level_json(json, sizeof(json)) > 0);
    assert(level_json_int(json, "chip_gain_db") == 0 && level_json_int(json, "software_gain_db") == 4);
    level_json_has(json, "\"door_level_path\":\"software\"");

    /* The call ends (session boundary, or a second without packets): idle
     * again, whatever the chip did last. */
    put("mark", "13\n", 0644);
    level.chip_checked_ms = 0;
    assert(pass(1000) == c300x_pcmu_decode(c300x_pcmu_encode(794)));
    c300x_audio_level_session_boundary();
    assert(c300x_audio_level_json(json, sizeof(json)) > 0);
    level_json_has(json, "\"door_level_path\":\"none\",\"chip_lever\":\"ready\",\"chip_gain_db\":0,\"software_gain_db\":0");
    assert(pass(1000) == c300x_pcmu_decode(c300x_pcmu_encode(794)));
    assert(c300x_audio_level_json(json, sizeof(json)) > 0);
    level_json_has(json, "\"door_level_path\":\"chip\",\"chip_lever\":\"ready\",\"chip_gain_db\":6,\"software_gain_db\":-2");
    clock_ms += 999;
    assert(c300x_audio_level_json(json, sizeof(json)) > 0);
    level_json_has(json, "\"door_level_path\":\"chip\"");
    clock_ms += 1;
    assert(c300x_audio_level_json(json, sizeof(json)) > 0);
    level_json_has(json, "\"door_level_path\":\"none\",\"chip_lever\":\"ready\",\"chip_gain_db\":0,\"software_gain_db\":0");
    drop("mark");
    put("sout", "11\n", 0644);

    /* A level lowered during a raised call: the software stage takes the
     * difference back until the next state change. */
    put("mark", "15\n", 0644);
    put("sout", "15\n", 0644);
    assert(c300x_audio_level_set(6, 0, 0));
    assert(pass(2000) == c300x_pcmu_decode(c300x_pcmu_encode(1002)));
    assert(level.gain.db == -6);

    /* Within the check interval the chip is not read again. */
    put("sout", "11\n", 0644);
    assert(pass(2000) == c300x_pcmu_decode(c300x_pcmu_encode(1002)));

    /* PCMU through the table, and an untouched copy for calls with the home. */
    level.chip_checked_ms = 0;
    for (size_t index = 0; index < sizeof(pcmu); index++) {
        pcmu[index] = (unsigned char)index;
    }
    c300x_audio_level_pcmu(pcmu, sizeof(pcmu), 0);
    for (size_t index = 0; index < sizeof(pcmu); index++) {
        assert(pcmu[index] == index);
    }
    c300x_audio_level_pcmu(pcmu, sizeof(pcmu), 1);
    for (size_t index = 0; index < sizeof(pcmu); index++) {
        assert(pcmu[index] == level.gain.pcmu[index]);
    }

    /* A set() while a chip read runs: the read was made with the old hook
     * and never lands; the packet gets the new level at once. */
    put("mark", "15\n", 0644);
    put("sout", "15\n", 0644);
    assert(c300x_audio_level_set(12, 0, 0));
    assert(pass(1000) == c300x_pcmu_decode(c300x_pcmu_encode(1000)) && level.chip_db == 12);
    level.chip_checked_ms = 0;
    race_door_db = 0;
    assert(pass(1000) == c300x_pcmu_decode(c300x_pcmu_encode(1000)));
    assert(race_door_db == -1 && level.chip_db == 0 && level.gain.db == 0);
    assert(atoi(get("sout")) == 11 && !exists("mark"));

    /* Stock puts the stub back; no lever means the full level in software. */
    assert(c300x_audio_level_set(0, 0, 0));
    assert(strcmp(get("Audio_State.sh"), stub) == 0);
    put("IP_PE.cr", "other\n", 0644);
    assert(c300x_audio_level_set(12, 10, 0));
    assert(strcmp(get("Audio_State.sh"), stub) == 0);
    level.chip_checked_ms = 0;
    assert(pass(100) == c300x_pcmu_decode(c300x_pcmu_encode(1259)));
    assert(c300x_audio_level_json(json, sizeof(json)) > 0);
    level_json_has(json, "\"door_level_path\":\"software\",\"chip_lever\":\"unsupported\"");
    assert(level_json_int(json, "software_gain_db") == 22);
    put("IP_PE.cr", "profile\n", 0644);

    /* A foreign hook: the level still applies, in software. */
    put("Audio_State.sh", "#!/bin/sh\necho mine\n", 0755);
    assert(c300x_audio_level_set(9, 0, 0));
    assert(c300x_audio_level_json(json, sizeof(json)) > 0);
    level_json_has(json, "\"chip_lever\":\"hook_foreign\"");
    /* Gain has a software fallback, the chip filter does not. */
    assert(!c300x_audio_level_set(9, 0, C300X_HUM_FILTER_STRONG));
    assert(c300x_audio_level_json(json, sizeof(json)) > 0);
    level_json_has(json, "\"hum_filter\":\"off\",\"hum_filter_supported\":true");
    assert(strcmp(get("Audio_State.sh"), "#!/bin/sh\necho mine\n") == 0);
    level.chip_checked_ms = 0;
    put("mark", "15\n", 0644);
    assert(pass(1000) == c300x_pcmu_decode(c300x_pcmu_encode(2818)));
}

/* One door call at +6 dB with the chip lever: packets every step ms from
 * the start, the hook marks and raises the chip at raise_at ms (the gain lag
 * ms after the mark) and, with lower_at >= 0, lowers it again then (OFF).
 * Returns how many packets after a change still carried the old software
 * share; *window gets the longest time from a change to the first packet
 * with the right share. */
static int call_late_packets(int step, int raise_at, int lag, int lower_at, int boundary, long long *window)
{
    const int16_t full = c300x_pcmu_decode(c300x_pcmu_encode(1995));
    const int16_t chip = c300x_pcmu_decode(c300x_pcmu_encode(1000));
    long long changed = -1;
    long long start;
    int raised = 0;
    int marked = 0;
    int late = 0;

    *window = 0;
    if (boundary) {
        c300x_audio_level_session_boundary();
    }
    start = clock_ms;
    for (int at = 0; at <= 3000; at += step) {
        clock_ms = start + at;
        if (!marked && at >= raise_at) {
            put("mark", "13\n", 0644);
            marked = 1;
        }
        if (!raised && marked && at >= raise_at + lag && (lower_at < 0 || at < lower_at)) {
            put("sout", "13\n", 0644);
            raised = 1;
            changed = start + raise_at + lag;
        }
        if (raised && lower_at >= 0 && at >= lower_at) {
            put("sout", "11\n", 0644);
            drop("mark");
            raised = 0;
            marked = 2;
            changed = start + lower_at;
        }
        if (pass(1000) == (raised ? chip : full)) {
            if (changed >= 0 && clock_ms - changed > *window) {
                *window = clock_ms - changed;
            }
            changed = -1;
        } else {
            late++;
        }
    }
    clock_ms += 1000;
    return late;
}

/* When the HAL runs the hook against the packets: no packet gets the door
 * level twice or not at all at the start of a call, back to back or not. */
static void test_timing(void)
{
    long long window;
    long long worst = 0;
    int late;

    reset_device();
    assert(c300x_audio_level_set(6, 0, 0));
    clock_ms += 1000;
    /* Packets 20 ms apart: the first packet after the raise, at any moment
     * in the first 2 s, has the chip's share. */
    for (int raise_at = 0; raise_at <= 1980; raise_at += 3) {
        assert(call_late_packets(20, raise_at, 0, -1, raise_at % 2, &window) == 0);
        worst = window > worst ? window : worst;
        drop("mark");
        put("sout", "11\n", 0644);
    }
    assert(worst <= 20);
    fprintf(stderr, "start window, 20 ms packets: %lld ms\n", worst);
    /* Bursts 5 ms apart: at most one look per 10 ms, so one packet late. */
    worst = 0;
    for (int raise_at = 0; raise_at <= 1980; raise_at += 7) {
        assert(call_late_packets(5, raise_at, 3, -1, 0, &window) <= 1);
        worst = window > worst ? window : worst;
        drop("mark");
        put("sout", "11\n", 0644);
    }
    assert(worst <= 10);
    fprintf(stderr, "start window, 5 ms packets: %lld ms\n", worst);
    /* The mark comes before the raise: in between nothing is counted twice. */
    assert(call_late_packets(20, 100, 60, -1, 1, &window) == 0);
    drop("mark");
    put("sout", "11\n", 0644);

    /* A lowering during the first 2 s (the HAL leaves the state). */
    assert(call_late_packets(20, 0, 0, 1500, 1, &window) == 0 && window <= 20);

    /* Back to back: a call raised to its end, the HAL lowers the chip (OFF)
     * and the next call starts 30 ms later with a session boundary: its first
     * packet has the full share, nothing of the last call's chip is left. */
    assert(call_late_packets(20, 0, 0, -1, 1, &window) == 0);
    clock_ms -= 1000 - 30;
    drop("mark");
    put("sout", "11\n", 0644);
    assert(call_late_packets(20, 400, 0, -1, 1, &window) == 0 && window <= 20);
    /* Without a boundary, a pause of AUDIO_GAP_MS (100 ms) does the same. */
    clock_ms -= 1000 - 100;
    drop("mark");
    put("sout", "11\n", 0644);
    assert(call_late_packets(20, 300, 0, -1, 0, &window) == 0 && window <= 20);
    drop("mark");
    put("sout", "11\n", 0644);
    /* Later in a call the reads are every 500 ms: the window there. */
    late = call_late_packets(20, 2500, 0, -1, 0, &window);
    assert(late <= 25 && window <= 500);
    fprintf(stderr, "after 2 s: %d packets, %lld ms\n", late, window);
    drop("mark");
    put("sout", "11\n", 0644);
}

static ino_t hook_inode(void)
{
    char path[640];
    struct stat st;
    path_of(path, sizeof(path), "Audio_State.sh");
    assert(stat(path, &st) == 0);
    return st.st_ino;
}

/* An agent start in its own process: the level as the status reads it. */
static int start_level(void)
{
    int status = 0;
    pid_t pid = fork();
    assert(pid >= 0);
    if (pid == 0) {
        char json[C300X_AUDIO_LEVEL_JSON_MAX];
        _exit(c300x_audio_level_json(json, sizeof(json)) > 0 ? level_json_int(json, "door_level_db") : 99);
    }
    assert(waitpid(pid, &status, 0) == pid && WIFEXITED(status));
    return WEXITSTATUS(status);
}

/* A hook of ours from an older template is this agent's again after a start,
 * at its level and once; nothing else is written. */
static void test_refresh(void)
{
    static const char old_hook[] = "#!/bin/sh\n# c300x-agent audio hook v0\nV=14\nexit 1\n";
    char error[64] = "";
    char hook[HOOK_MAX];
    struct stat st;
    char path[640];
    ino_t inode;

    reset_device();
    assert(c300x_audio_chip_apply(3, 0, error, sizeof(error)));
    put("Audio_State.sh", old_hook, 0775);
    assert(start_level() == 9);
    assert(c300x_audio_chip_render_hook(3, 0, hook, sizeof(hook)) > 0 && strcmp(get("Audio_State.sh"), hook) == 0);
    path_of(path, sizeof(path), "Audio_State.sh");
    assert(stat(path, &st) == 0 && (st.st_mode & 0777) == 0775);
    assert(strcmp(original(), stub) == 0);
    /* Current already: not written again. */
    inode = hook_inode();
    assert(start_level() == 9 && hook_inode() == inode);

    /* A call has the chip raised: the hook that raised it lowers it. */
    put("Audio_State.sh", old_hook, 0775);
    put("mark", "14\n", 0644);
    inode = hook_inode();
    assert(start_level() == 9 && hook_inode() == inode && strcmp(get("Audio_State.sh"), old_hook) == 0);
    drop("mark");
    assert(start_level() == 9 && strcmp(get("Audio_State.sh"), hook) == 0);

    /* Without the lever on this station: left for the next level change. */
    put("Audio_State.sh", old_hook, 0775);
    put("IP_PE.cr", "other\n", 0644);
    inode = hook_inode();
    assert(start_level() == 9 && hook_inode() == inode);
    put("IP_PE.cr", "profile\n", 0644);

    /* Ours without a level, stock and a foreign hook. */
    put("Audio_State.sh", "#!/bin/sh\n# c300x-agent audio hook v0\nV=x\nexit 1\n", 0775);
    inode = hook_inode();
    assert(start_level() == 0 && hook_inode() == inode);
    put("Audio_State.sh", stub, 0775);
    inode = hook_inode();
    assert(start_level() == 0 && hook_inode() == inode);
    put("Audio_State.sh", "#!/bin/sh\necho mine\n# c300x-agent audio hook\nV=14\n", 0755);
    inode = hook_inode();
    assert(start_level() == 0 && hook_inode() == inode);
    drop("Audio_State.sh");
    assert(start_level() == 0 && !exists("Audio_State.sh"));
}

/* A stand-in for the chip tool: every call logged, data memory as one file
 * a word under chip/, read back as the tool prints it. */
static void put_zl_tool(void)
{
    char text[1024];
    char chip[640];

    path_of(chip, sizeof(chip), "chip");
    (void)mkdir(chip, 0755);
    assert((size_t)snprintf(text, sizeof(text),
        "#!/bin/sh\n"
        "echo \"$*\" >> '%s/zl.log'\n"
        "[ \"$1\" != -v ] || shift\n"
        "case \"$1\" in\n"
        "RD) printf 'RD ADDR = %%s\\n<Zarlink-Microsemi>\\tDATA    = %%X\\n' \"$2\" \"$((0x$(cat '%s'/\"$2\")))\";;\n"
        "WR) echo \"$3\" > '%s'/\"$2\";;\n"
        "*) exit 2;;\n"
        "esac\n", dir, chip, chip) < sizeof(text));
    put("zl", text, 0755);
}

static void chip_words(const char *e, const char *band)
{
    static const char *const bands[] = {"chip/0560", "chip/0561", "chip/0562", "chip/0563"};
    put("chip/05ED", e, 0644);
    for (size_t index = 0; index < sizeof(bands) / sizeof(bands[0]); index++) {
        put(bands[index], band, 0644);
    }
}

/* The installed hook as the HAL runs it. */
static void run_hook(const char *state)
{
    char path[640];
    int status = 0;
    pid_t pid;

    path_of(path, sizeof(path), "Audio_State.sh");
    pid = fork();
    assert(pid >= 0);
    if (pid == 0) {
        execl("/bin/sh", "sh", path, state, (char *)NULL);
        _exit(127);
    }
    assert(waitpid(pid, &status, 0) == pid && WIFEXITED(status) && WEXITSTATUS(status) == 1);
}

static void test_hum(void)
{
    char error[64] = "";
    char hook[HOOK_MAX];
    char json[C300X_AUDIO_LEVEL_JSON_MAX];
    int steps = -1;
    int hum = -1;
    ino_t inode;

    reset_device();
    put_zl_tool();
    chip_words("40\n", "1234\n");
    drop("hum");

    /* The filter alone: our hook at the stock level, no raise. */
    assert(c300x_audio_chip_apply(0, C300X_HUM_FILTER_MILD, error, sizeof(error)));
    assert(c300x_audio_chip_hook_state(&steps, &hum) == C300X_AUDIO_HOOK_OURS && steps == 0 && hum == 1);
    assert(strstr(get("Audio_State.sh"), "\nV=11\nH=1\n") != NULL);
    assert(c300x_audio_chip_render_hook(0, 1, hook, sizeof(hook)) > 0 && strcmp(get("Audio_State.sh"), hook) == 0);
    assert(strcmp(original(), stub) == 0);
    inode = hook_inode();
    assert(c300x_audio_chip_apply(0, C300X_HUM_FILTER_MILD, error, sizeof(error)) && hook_inode() == inode);
    run_hook("EN_AUDIO_IP_EU");
    assert(!exists("mark") && strcmp(get("hum"), "05ED 0040\n") == 0);
    assert(strcmp(get("chip/05ED"), "0050\n") == 0 && strcmp(get("chip/0560"), "1234\n") == 0);
    run_hook("EN_AUDIO_OFF");
    assert(!exists("hum") && strcmp(get("chip/05ED"), "0040\n") == 0);

    /* Strong with a level: both in one hook, the filter put back with the
     * stub while a call still has it. */
    assert(c300x_audio_chip_apply(2, C300X_HUM_FILTER_STRONG, error, sizeof(error)));
    assert(c300x_audio_chip_hook_state(&steps, &hum) == C300X_AUDIO_HOOK_OURS && steps == 2 && hum == 2);
    assert(strstr(get("Audio_State.sh"), "\nV=13\nH=2\n") != NULL);
    run_hook("EN_AUDIO_IP_EU");
    assert(strcmp(get("hum"), "05ED 0040\n0560 1234\n0561 1234\n0562 1234\n0563 1234\n") == 0);
    assert(strcmp(get("chip/05ED"), "0050\n") == 0 && strcmp(get("chip/0563"), "0000\n") == 0);
    put("sout", "13\n", 0644);
    /* Not while a mark is there: the hook that set it undoes it. */
    put("Audio_State.sh", "#!/bin/sh\n# c300x-agent audio hook v1\nV=13\nexit 1\n", 0775);
    inode = hook_inode();
    drop("mark");
    assert(c300x_audio_chip_refresh(error, sizeof(error)) && hook_inode() == inode);
    put("mark", "13\n", 0644);
    assert(c300x_audio_chip_apply(2, C300X_HUM_FILTER_STRONG, error, sizeof(error)));
    assert(c300x_audio_chip_apply(0, C300X_HUM_FILTER_OFF, error, sizeof(error)));
    assert(strcmp(get("Audio_State.sh"), stub) == 0);
    assert(!exists("hum") && !exists("mark") && atoi(get("sout")) == 11);
    assert(strcmp(get("chip/05ED"), "0040\n") == 0 && strcmp(get("chip/0560"), "1234\n") == 0
        && strcmp(get("chip/0563"), "1234\n") == 0);

    /* No tool: nothing saved, nothing written, the level still works. */
    assert(c300x_audio_chip_apply(1, C300X_HUM_FILTER_STRONG, error, sizeof(error)));
    drop("zl");
    drop("zl.log");
    run_hook("EN_AUDIO_IP_EU");
    assert(!exists("hum") && !exists("hum.new") && strcmp(get("mark"), "12\n") == 0);
    run_hook("EN_AUDIO_OFF");
    put_zl_tool();

    /* The status and the setting: kept on a station without the lever, never
     * written there. */
    assert(c300x_audio_level_set(0, 0, C300X_HUM_FILTER_MILD));
    assert(strstr(get("Audio_State.sh"), "\nV=11\nH=1\n") != NULL);
    assert(c300x_audio_level_json(json, sizeof(json)) > 0);
    level_json_has(json, "\"chip_lever\":\"off\"");
    level_json_has(json, "\"hum_filter\":\"mild\",\"hum_filter_supported\":true,"
        "\"hum_notch\":null,\"hum_notch_supported\":true}");
    assert(!c300x_audio_level_set(0, 0, 3) && !c300x_audio_level_set(0, 0, -1));
    assert(c300x_audio_level_set(12, -10, C300X_HUM_FILTER_STRONG));
    assert(c300x_audio_level_json(json, sizeof(json)) > 0);
    level_json_has(json, "\"hum_filter\":\"strong\",\"hum_filter_supported\":true,"
        "\"hum_notch\":null,\"hum_notch_supported\":true}");
    model = C300X_DEVICE_MODEL_C100X;
    assert(c300x_audio_level_set(0, 0, C300X_HUM_FILTER_STRONG));
    assert(strcmp(get("Audio_State.sh"), stub) == 0);
    assert(c300x_audio_level_json(json, sizeof(json)) > 0);
    level_json_has(json, "\"chip_lever\":\"unsupported\"");
    level_json_has(json, "\"hum_filter\":\"strong\",\"hum_filter_supported\":false,"
        "\"hum_notch\":null,\"hum_notch_supported\":true}");
    model = C300X_DEVICE_MODEL_C300X;
    assert(c300x_hum_filter_parse("off") == 0 && c300x_hum_filter_parse("mild") == 1
        && c300x_hum_filter_parse("strong") == 2 && c300x_hum_filter_parse("Mild") == -1
        && c300x_hum_filter_parse("") == -1 && c300x_hum_filter_parse(NULL) == -1);
    assert(strcmp(c300x_hum_filter_name(7), "off") == 0);
}

/* After a start the filter comes back from the hook, an older hook becomes
 * this agent's with no filter. */
static void test_hum_start(void)
{
    char error[64] = "";
    char hook[HOOK_MAX];

    reset_device();
    drop("hum");
    put("Audio_State.sh", "#!/bin/sh\n# c300x-agent audio hook v1\nV=13\nexit 1\n", 0775);
    assert(start_level() == 6);
    assert(c300x_audio_chip_render_hook(2, 0, hook, sizeof(hook)) > 0 && strcmp(get("Audio_State.sh"), hook) == 0);
    assert(c300x_audio_chip_apply(0, C300X_HUM_FILTER_STRONG, error, sizeof(error)));
    assert(start_level() == 0);
    if (fork() == 0) {
        char json[C300X_AUDIO_LEVEL_JSON_MAX];
        _exit(c300x_audio_level_json(json, sizeof(json)) > 0
            && strstr(json, "\"hum_filter\":\"strong\"") != NULL ? 0 : 1);
    }
    {
        int status = 0;
        assert(wait(&status) > 0 && WIFEXITED(status) && WEXITSTATUS(status) == 0);
    }
}

/* The body of POST /api/v1/video/doorbell/audio: all three fields. */
/* A tone through the door path in 2 s of 20 ms packets: the energy of its
 * second second out over in. PCMU in place, else linear samples. */
static double tone_ratio(double hz, int pcmu, int apply)
{
    unsigned char packet[160];
    int16_t linear[160];
    double in = 0.0;
    double out = 0.0;

    for (int n = 0; n < 100; n++) {
        for (int i = 0; i < 160; i++) {
            double sine;
            double cosine;
            c300x_sincos(2.0 * C300X_PI * hz * (n * 160 + i) / 8000.0, &sine, &cosine);
            packet[i] = c300x_pcmu_encode((int16_t)(8000.0 * sine));
            linear[i] = c300x_pcmu_decode(packet[i]);
            in += n >= 50 ? (double)linear[i] * linear[i] : 0.0;
        }
        if (pcmu) {
            c300x_audio_level_pcmu(packet, sizeof(packet), apply);
        } else {
            c300x_audio_level_to_pcmu(linear, packet, 160, apply);
        }
        for (int i = 0; i < 160 && n >= 50; i++) {
            out += (double)c300x_pcmu_decode(packet[i]) * c300x_pcmu_decode(packet[i]);
        }
    }
    return out / in;
}

/* -15 dB, +-0.3 dB and 6 +-0.3 dB as energy ratios. */
#define CUT_15_DB 0.0316
#define WITHIN_03_DB(ratio) ((ratio) > 0.933 && (ratio) < 1.072)
#define PLUS_6_DB(ratio) ((ratio) > 3.715 && (ratio) < 4.256)

static void test_notch(void)
{
    char json[C300X_AUDIO_LEVEL_JSON_MAX];
    unsigned char pcmu[256];
    float rest;

    reset_device();
    assert(c300x_audio_level_set(0, 0, 0));
    assert(c300x_audio_level_json(json, sizeof(json)) > 0);
    level_json_has(json, "\"hum_notch\":null,\"hum_notch_supported\":true}");

    /* Without notches at 0 dB every PCMU byte passes as it came. */
    for (int code = 0; code < 256; code++) {
        pcmu[code] = (unsigned char)code;
    }
    c300x_audio_level_pcmu(pcmu, sizeof(pcmu), 1);
    for (int code = 0; code < 256; code++) {
        assert(pcmu[code] == code);
    }

    assert(!c300x_audio_level_set_notch(11999, 400) && !c300x_audio_level_set_notch(26001, 400)
        && !c300x_audio_level_set_notch(25000, 99) && !c300x_audio_level_set_notch(25000, 801)
        && !c300x_audio_level_set_notch(-1, 400));
    assert(c300x_audio_level_json(json, sizeof(json)) > 0);
    level_json_has(json, "\"hum_notch\":null");

    assert(c300x_audio_level_set_notch(25036, 651));
    assert(c300x_audio_level_json(json, sizeof(json)) > 0);
    level_json_has(json, "\"hum_notch\":{\"step_mhz\":25036,\"top_hz\":651,\"notches\":24},"
        "\"hum_notch_supported\":true}");
    /* Every codec: the line is cut, speech passes. */
    assert(tone_ratio(25.036 * 12, 1, 1) < CUT_15_DB);
    assert(tone_ratio(25.036 * 12, 0, 1) < CUT_15_DB);
    assert(tone_ratio(25.036 * 3, 1, 1) < CUT_15_DB);
    assert(WITHIN_03_DB(tone_ratio(1500.0, 1, 1)) && WITHIN_03_DB(tone_ratio(3100.0, 0, 1)));
    /* Calls with the home keep their sound. */
    assert(tone_ratio(25.036 * 12, 1, 0) == 1.0 && tone_ratio(25.036 * 12, 0, 0) == 1.0);
    /* The gain comes after the notches. */
    assert(c300x_audio_level_set(0, 6, 0));
    assert(PLUS_6_DB(tone_ratio(1500.0, 1, 1)) && tone_ratio(25.036 * 12, 1, 1) < 4.0 * CUT_15_DB);
    assert(c300x_audio_level_set(0, 0, 0));

    /* The same bank sent again keeps its state; a session boundary rests it. */
    (void)tone_ratio(25.036 * 12, 1, 1);
    rest = level.notch.notch[9].z1;
    assert(rest != 0.0f);
    assert(c300x_audio_level_set_notch(25036, 651));
    assert(level.notch.notch[9].z1 == rest);
    c300x_audio_level_session_boundary();
    for (int index = 0; index < level.notch.count; index++) {
        assert(level.notch.notch[index].z1 == 0.0f && level.notch.notch[index].z2 == 0.0f);
    }
    assert(c300x_audio_level_set_notch(25036, 400));
    assert(level.notch.count == 13);

    /* Off again: byte for byte. */
    assert(c300x_audio_level_set_notch(0, 0));
    assert(c300x_audio_level_json(json, sizeof(json)) > 0);
    level_json_has(json, "\"hum_notch\":null,\"hum_notch_supported\":true}");
    for (int code = 0; code < 256; code++) {
        pcmu[code] = (unsigned char)code;
    }
    c300x_audio_level_pcmu(pcmu, sizeof(pcmu), 1);
    for (int code = 0; code < 256; code++) {
        assert(pcmu[code] == code);
    }
}

static void test_parse_notch(void)
{
    static const char *const invalid[] = {
        "{\"hum_notch\":{\"step_mhz\":11999,\"top_hz\":400}}",
        "{\"hum_notch\":{\"step_mhz\":26001,\"top_hz\":400}}",
        "{\"hum_notch\":{\"step_mhz\":25036,\"top_hz\":99}}",
        "{\"hum_notch\":{\"step_mhz\":25036,\"top_hz\":801}}",
        "{\"hum_notch\":{\"step_mhz\":25036.5,\"top_hz\":400}}",
        "{\"hum_notch\":{\"step_mhz\":\"25036\",\"top_hz\":400}}",
        "{\"hum_notch\":{\"step_mhz\":25036}}",
        "{\"hum_notch\":{\"top_hz\":400}}",
        "{\"hum_notch\":{\"step_mhz\":null,\"top_hz\":null}}",
        "{\"hum_notch\":{}}",
        "{\"hum_notch\":[25036,400]}",
        "{\"hum_notch\":true}",
        "{\"hum_notch\":0}",
        "{\"hum_notch\":\"off\"}",
        "{\"hum_notch\":{\"step_mhz\":25036,\"top_hz\":400}",
    };
    int step = -1;
    int top = -1;

    assert(c300x_parse_hum_notch_request("{\"door_level_db\":0}", &step, &top) && step == 0 && top == 0);
    step = top = -1;
    assert(c300x_parse_hum_notch_request("{\"hum_notch\":null,\"door_level_db\":0}", &step, &top)
        && step == 0 && top == 0);
    assert(c300x_parse_hum_notch_request("{\"hum_notch\": {\"top_hz\": 651, \"step_mhz\": 25036}}", &step, &top)
        && step == 25036 && top == 651);
    assert(c300x_parse_hum_notch_request("{\"hum_notch\":{\"step_mhz\":12000,\"top_hz\":100}}", &step, &top)
        && step == 12000 && top == 100);
    assert(c300x_parse_hum_notch_request("{\"hum_notch\":{\"step_mhz\":26000,\"top_hz\":800}}", &step, &top)
        && step == 26000 && top == 800);
    for (size_t index = 0; index < sizeof(invalid) / sizeof(invalid[0]); index++) {
        step = top = 7;
        if (c300x_parse_hum_notch_request(invalid[index], &step, &top) || step != 7 || top != 7) {
            fprintf(stderr, "accepted %s\n", invalid[index]);
            assert(0);
        }
    }
}

static void test_parse(void)
{
    static const char *const invalid[] = {
        "{\"door_level_db\":6,\"fine_gain_db\":0}",
        "{\"door_level_db\":6,\"fine_gain_db\":0,\"hum_filter\":\"loud\"}",
        "{\"door_level_db\":6,\"fine_gain_db\":0,\"hum_filter\":\"Mild\"}",
        "{\"door_level_db\":6,\"fine_gain_db\":0,\"hum_filter\":\"strongest\"}",
        "{\"door_level_db\":6,\"fine_gain_db\":0,\"hum_filter\":\"mild\\u0000\"}",
        "{\"door_level_db\":6,\"fine_gain_db\":0,\"hum_filter\":1}",
        "{\"door_level_db\":6,\"fine_gain_db\":0,\"hum_filter\":null}",
        "{\"door_level_db\":6,\"fine_gain_db\":0,\"hum_filter\":\"\"}",
        "{\"door_level_db\":5,\"fine_gain_db\":0,\"hum_filter\":\"off\"}",
        "{\"door_level_db\":6,\"hum_filter\":\"off\"}",
        "{\"door_level_db\":6,\"fine_gain_db\":0,\"hum_filter\":\"off\"",
    };
    int door = -1;
    int fine = -1;
    int hum = -1;

    assert(c300x_parse_audio_level_request(
        "{\"door_level_db\":6,\"fine_gain_db\":-2,\"hum_filter\":\"strong\"}", &door, &fine, &hum));
    assert(door == 6 && fine == -2 && hum == C300X_HUM_FILTER_STRONG);
    assert(c300x_parse_audio_level_request(
        "{\"hum_filter\":\"mild\",\"door_level_db\":0,\"fine_gain_db\":0}", &door, &fine, &hum));
    assert(door == 0 && fine == 0 && hum == C300X_HUM_FILTER_MILD);
    assert(c300x_parse_audio_level_request(
        "{\"door_level_db\":12,\"fine_gain_db\":10,\"hum_filter\":\"off\"}", &door, &fine, &hum));
    assert(hum == C300X_HUM_FILTER_OFF);
    for (size_t index = 0; index < sizeof(invalid) / sizeof(invalid[0]); index++) {
        hum = 7;
        if (c300x_parse_audio_level_request(invalid[index], &door, &fine, &hum) || hum != 7) {
            fprintf(stderr, "accepted %s\n", invalid[index]);
            assert(0);
        }
    }
    test_parse_notch();
}

int main(int argc, char **argv)
{
    if ((argc == 3 || argc == 4) && strcmp(argv[1], "render") == 0) {
        char hook[HOOK_MAX];
        assert(c300x_audio_chip_render_hook(atoi(argv[2]), argc == 4 ? atoi(argv[3]) : 0, hook, sizeof(hook)) > 0);
        fputs(hook, stdout);
        return 0;
    }
    assert(argc == 3);
    snprintf(dir, sizeof(dir), "%s", argv[1]);
    env("C300X_OVERLAY_RUN", "run");
    env("C300X_OVERLAY_STORE", "store");
    assert(setenv("C300X_OVERLAY_EMULATE", "1", 1) == 0);
    env("C300X_AUDIO_STATE_HOOK", "Audio_State.sh");
    env("C300X_SOUT_MARK", "mark");
    env("C300X_SOUT_GAIN_FILE", "sout");
    env("C300X_HUM_MARK", "hum");
    env("C300X_ZL_TOOL", "zl");
    env("C300X_ZL_IP_PROFILE", "IP_PE.cr");
    env("C300X_AMIXER", "amixer");
    put("IP_PE.cr", "profile\n", 0644);
    put("amixer", "#!/bin/sh\n", 0755);

    if (strcmp(argv[2], "gain") == 0) {
        test_gain_curve();
    } else if (strcmp(argv[2], "gain_bounds") == 0) {
        test_gain_bounds();
    } else if (strcmp(argv[2], "chip") == 0) {
        test_chip();
    } else if (strcmp(argv[2], "level") == 0) {
        test_level();
    } else if (strcmp(argv[2], "timing") == 0) {
        test_timing();
    } else if (strcmp(argv[2], "refresh") == 0) {
        test_refresh();
    } else if (strcmp(argv[2], "hum") == 0) {
        test_hum();
    } else if (strcmp(argv[2], "hum_start") == 0) {
        test_hum_start();
    } else if (strcmp(argv[2], "notch") == 0) {
        test_notch();
    } else if (strcmp(argv[2], "parse") == 0) {
        test_parse();
    } else {
        return 2;
    }
    puts("ok");
    return 0;
}
