/* The hum learning: the analysis of synthetic door sound, the worker with
 * the media calls stubbed and the request. Built with -lm for the test
 * signal only. argv[1] names the case. */
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define HUM_LEARN_POLL_MS 5
#define HUM_LEARN_FIRST_AUDIO_MS 300
#define HUM_LEARN_AUDIO_GAP_MS 200

#include "../src/audio_math.c"
#include "../src/audio_notch.c"
#include "../src/hum_analysis.c"
#include "../src/hum_tap.c"
#include "../src/hum_learn.c"
#include "../src/http_hum_learn.c"

#define RATE 8000.0

/* The media the worker meets, set by each case. */
static int media_running;
static int ring_active;
static int home_call;
static int start_ok = 1;
static int starts;
static unsigned long stopped = 99;

void c300x_video_status(struct c300x_video *video, struct c300x_video_status *status)
{
    (void)video;
    memset(status, 0, sizeof(*status));
    status->bridge_media_active = media_running;
    status->ring_call_active = ring_active;
    status->home_call_active = home_call;
}

int c300x_video_activate(struct c300x_video *video, int include_audio, const char *devaddr)
{
    (void)video;
    assert(include_audio == 1 && devaddr == NULL);
    return 1;
}

bool c300x_media_own_view_start(struct c300x_video *video, unsigned long *generation)
{
    (void)video;
    starts++;
    *generation = 7;
    media_running = start_ok;
    return start_ok;
}

void c300x_media_own_view_stop(struct c300x_video *video, unsigned long generation)
{
    (void)video;
    stopped = generation;
    media_running = 0;
}

bool c300x_media_ring_call_active(const struct c300x_video *video)
{
    (void)video;
    return ring_active;
}

/* A reproducible noise source. */
static unsigned long long noise_state = 88172645463325252ULL;

static double uniform(void)
{
    noise_state ^= noise_state << 13;
    noise_state ^= noise_state >> 7;
    noise_state ^= noise_state << 17;
    return (double)(noise_state >> 11) / 9007199254740992.0;
}

static double gauss(void)
{
    double u = uniform() + 1e-12;
    return sqrt(-2.0 * log(u)) * cos(2.0 * M_PI * uniform());
}

/* Door sound: speech-band noise (white noise through a high-pass at about
 * 300 Hz and a low-pass at about 3.4 kHz) over a quiet white floor, and the
 * given lines (multiples first..last of grid Hz, amplitude each). */
static void door_sound(int16_t *out, size_t count, double grid, int first, int last, double amplitude)
{
    double hp_in = 0.0;
    double hp_out = 0.0;
    double lp = 0.0;
    double hp = 1.0 / (1.0 + 2.0 * M_PI * 300.0 / RATE);
    double lp_k = 1.0 - exp(-2.0 * M_PI * 3400.0 / RATE);

    for (size_t at = 0; at < count; at++) {
        double white = gauss();
        double value;
        hp_out = hp * (hp_out + white - hp_in);
        hp_in = white;
        lp += lp_k * (hp_out - lp);
        value = 1500.0 * lp + 60.0 * gauss();
        for (int k = first; k <= last && grid > 0.0; k++) {
            value += amplitude * sin(2.0 * M_PI * grid * k * (double)at / RATE + k);
        }
        out[at] = (int16_t)lrint(value);
    }
}

static void analyze(double grid, int first, int last, double amplitude, int seconds, struct c300x_hum_result *result)
{
    struct c300x_hum_welch welch;
    size_t count = (size_t)seconds * 8000;
    int16_t *sound = malloc(count * sizeof(*sound));

    assert(sound != NULL && c300x_hum_welch_open(&welch));
    door_sound(sound, count, grid, first, last, amplitude);
    /* In packets, as the worker gets them. */
    for (size_t at = 0; at < count; at += 160) {
        c300x_hum_welch_add(&welch, sound + at, 160);
    }
    assert(welch.blocks == (count - 8192) / 4096 + 1);
    c300x_hum_analyze(&welch, result);
    c300x_hum_welch_close(&welch);
    assert(welch.window == NULL && welch.fft == NULL && welch.power == NULL);
    free(sound);
}

static void test_learn_25(void)
{
    struct c300x_hum_result result;

    analyze(25.036, 3, 24, 200.0, 20, &result);
    fprintf(stderr, "25: step %d top %d lines %d strongest %.1f reduction %.1f\n", result.step_mhz, result.top_hz,
        result.lines, result.strongest_db, result.reduction_db);
    assert(result.found && abs(result.step_mhz - 25036) <= 5);
    assert(result.top_hz == 800 && result.lines == 22);
    assert(result.strongest_db >= 8.0 && result.reduction_db >= 15.0);
    assert(result.strongest_db * 10.0 == (double)lrint(result.strongest_db * 10.0));
    /* A short learning finds it too. */
    analyze(25.036, 3, 24, 200.0, 10, &result);
    assert(result.found && abs(result.step_mhz - 25036) <= 5 && result.top_hz == 800);
    /* Lines only up to 300 Hz: the notches still reach 800 Hz. */
    analyze(25.036, 3, 12, 200.0, 20, &result);
    assert(result.found && abs(result.step_mhz - 25036) <= 5 && result.top_hz == 800 && result.lines == 10);
}

static void test_learn_12(void)
{
    struct c300x_hum_result result;

    analyze(25.036 / 2.0, 6, 48, 200.0, 20, &result);
    fprintf(stderr, "12.5: step %d top %d lines %d strongest %.1f reduction %.1f\n", result.step_mhz,
        result.top_hz, result.lines, result.strongest_db, result.reduction_db);
    assert(result.found && abs(result.step_mhz - 12518) <= 3);
    assert(result.top_hz == 800 && result.lines == 43 && result.reduction_db >= 15.0);
}

static void test_no_hum(void)
{
    struct c300x_hum_result result;

    analyze(0.0, 0, 0, 0.0, 20, &result);
    assert(!result.found && result.lines == 0 && result.step_mhz == 0 && result.top_hz == 0);
    /* Tones off the 25 Hz grid are no hum. */
    analyze(47.7, 2, 9, 200.0, 20, &result);
    assert(!result.found && result.lines == 0);
    /* One line on the grid is not enough. */
    analyze(150.0, 2, 2, 200.0, 20, &result);
    assert(!result.found);
}

/* Feeds the learning seconds of door sound as the packet path does. */
static void feed(double grid, int seconds)
{
    size_t count = (size_t)seconds * 8000;
    int16_t *sound = malloc(count * sizeof(*sound));

    assert(sound != NULL);
    door_sound(sound, count, grid, 3, 24, 200.0);
    for (size_t at = 0; at < count;) {
        size_t room;
        pthread_mutex_lock(&tap_lock);
        room = tap.ring != NULL ? C300X_HUM_TAP_SAMPLES - tap.count : 0;
        pthread_mutex_unlock(&tap_lock);
        if (room < 160 || !c300x_hum_tap_listening()) {
            usleep(1000);
            continue;
        }
        c300x_hum_tap_put(sound + at, 160);
        at += 160;
    }
    free(sound);
}

/* Until the worker has taken this much of what was fed. */
static void wait_collected(long samples)
{
    for (int round = 0; round < 20000; round++) {
        long collected;
        pthread_mutex_lock(&learn_lock);
        collected = learn.collected;
        pthread_mutex_unlock(&learn_lock);
        if (collected >= samples) {
            return;
        }
        usleep(1000);
    }
    assert(0);
}

static enum state wait_end(void)
{
    for (int round = 0; round < 20000; round++) {
        enum state state;
        pthread_mutex_lock(&learn_lock);
        state = learn.state;
        pthread_mutex_unlock(&learn_lock);
        if (state != RUNNING) {
            return state;
        }
        usleep(1000);
    }
    assert(0);
    return FAILED;
}

static void expect_json(const char *expected)
{
    char json[C300X_HUM_LEARN_JSON_MAX];

    assert(c300x_hum_learn_json(json, sizeof(json)) > 0);
    if (strcmp(json, expected) != 0) {
        fprintf(stderr, "json %s\nwant %s\n", json, expected);
        assert(0);
    }
}

static struct c300x_video *const video = (struct c300x_video *)&media_running;

static void test_worker(void)
{
    char json[C300X_HUM_LEARN_JSON_MAX];
    int16_t late[4] = {1, 2, 3, 4};
    int step;

    expect_json("{\"state\":\"idle\",\"error\":null,\"seconds\":0,\"result\":null}");
    assert(c300x_hum_learn_json(json, 10) == 0);

    /* No media: a view of its own, ended after; the result. */
    assert(c300x_hum_learn_start(video, 10) == C300X_HUM_LEARN_STARTED);
    expect_json("{\"state\":\"running\",\"error\":null,\"seconds\":0,\"result\":null}");
    assert(c300x_hum_learn_start(video, 10) == C300X_HUM_LEARN_BUSY);
    feed(25.036, 10);
    assert(wait_end() == DONE);
    assert(starts == 1 && stopped == 7 && !media_running && !c300x_hum_tap_listening() && tap.ring == NULL);
    assert(c300x_hum_learn_json(json, sizeof(json)) > 0);
    assert(sscanf(json, "{\"state\":\"done\",\"error\":null,\"seconds\":10,\"result\":{\"step_mhz\":%d,"
        "\"top_hz\":800,\"lines\":22,", &step) == 1 && abs(step - 25036) <= 5);
    assert(strstr(json, "\"strongest_db\":") != NULL && strstr(json, "\"reduction_db\":") != NULL);
    /* Samples after the end go nowhere. */
    c300x_hum_tap_put(late, 4);
    assert(c300x_hum_tap_take(late, 4) == 0);

    /* A view runs already: only listened to, never ended. */
    media_running = 1;
    stopped = 99;
    assert(c300x_hum_learn_start(video, 10) == C300X_HUM_LEARN_STARTED);
    feed(0.0, 10);
    assert(wait_end() == DONE && starts == 1 && stopped == 99 && media_running);
    expect_json("{\"state\":\"done\",\"error\":null,\"seconds\":10,\"result\":{\"step_mhz\":null,\"top_hz\":null,"
        "\"lines\":0,\"strongest_db\":0.0,\"reduction_db\":0.0}}");

    /* A ring or a Home Call: busy. */
    ring_active = 1;
    assert(c300x_hum_learn_start(video, 10) == C300X_HUM_LEARN_BUSY);
    ring_active = 0;
    home_call = 1;
    assert(c300x_hum_learn_start(video, 10) == C300X_HUM_LEARN_BUSY);
    home_call = 0;

    /* A ring during the learning ends it; the own view ends with it. */
    media_running = 0;
    assert(c300x_hum_learn_start(video, 10) == C300X_HUM_LEARN_STARTED);
    feed(25.036, 1);
    wait_collected(8000);
    ring_active = 1;
    assert(wait_end() == FAILED && stopped == 7);
    ring_active = 0;
    expect_json("{\"state\":\"failed\",\"error\":\"interrupted\",\"seconds\":1,\"result\":null}");

    /* No sound at all. */
    stopped = 99;
    assert(c300x_hum_learn_start(video, 10) == C300X_HUM_LEARN_STARTED);
    assert(wait_end() == FAILED && stopped == 7);
    expect_json("{\"state\":\"failed\",\"error\":\"no_audio\",\"seconds\":0,\"result\":null}");

    /* The sound stops half-way. */
    assert(c300x_hum_learn_start(video, 10) == C300X_HUM_LEARN_STARTED);
    feed(25.036, 2);
    assert(wait_end() == FAILED);
    expect_json("{\"state\":\"failed\",\"error\":\"interrupted\",\"seconds\":2,\"result\":null}");

    /* The view does not start. */
    start_ok = 0;
    stopped = 99;
    assert(c300x_hum_learn_start(video, 10) == C300X_HUM_LEARN_STARTED);
    assert(wait_end() == FAILED && stopped == 99);
    expect_json("{\"state\":\"failed\",\"error\":\"media_start_failed\",\"seconds\":0,\"result\":null}");
    start_ok = 1;

    /* The agent ends: the worker stops and is waited for. */
    assert(c300x_hum_learn_start(video, 30) == C300X_HUM_LEARN_STARTED);
    feed(25.036, 1);
    wait_collected(8000);
    c300x_hum_learn_close();
    assert(learn.state == FAILED && !learn.joinable && stopped == 7);
    expect_json("{\"state\":\"failed\",\"error\":\"interrupted\",\"seconds\":1,\"result\":null}");
}

static void test_parse(void)
{
    static const char *const invalid[] = {
        "{\"seconds\":9}", "{\"seconds\":31}", "{\"seconds\":20.5}", "{\"seconds\":\"20\"}",
        "{\"seconds\":null}", "{\"seconds\":20", "[20]", "20", "x",
    };
    int seconds = -1;

    assert(c300x_parse_hum_learn_request(NULL, &seconds) && seconds == 20);
    assert(c300x_parse_hum_learn_request("", &seconds) && seconds == 20);
    assert(c300x_parse_hum_learn_request(" \r\n", &seconds) && seconds == 20);
    assert(c300x_parse_hum_learn_request("{}", &seconds) && seconds == 20);
    assert(c300x_parse_hum_learn_request("{\"seconds\":10}", &seconds) && seconds == 10);
    assert(c300x_parse_hum_learn_request("{\"seconds\": 30, \"other\": 1}", &seconds) && seconds == 30);
    for (size_t index = 0; index < sizeof(invalid) / sizeof(invalid[0]); index++) {
        seconds = 7;
        if (c300x_parse_hum_learn_request(invalid[index], &seconds) || seconds != 7) {
            fprintf(stderr, "accepted %s\n", invalid[index]);
            assert(0);
        }
    }
}

int main(int argc, char **argv)
{
    assert(argc == 2);
    if (strcmp(argv[1], "learn_25") == 0) {
        test_learn_25();
    } else if (strcmp(argv[1], "learn_12") == 0) {
        test_learn_12();
    } else if (strcmp(argv[1], "no_hum") == 0) {
        test_no_hum();
    } else if (strcmp(argv[1], "worker") == 0) {
        test_worker();
    } else if (strcmp(argv[1], "parse") == 0) {
        test_parse();
    } else {
        return 2;
    }
    puts("ok");
    return 0;
}
