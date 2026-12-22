#include "audio_chip.h"

#include "detached_command.h"
#include "device_profile.h"
#include "device_file.h"
#include "overlay.h"
#include "sha256.h"

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sound/asound.h>
#include <unistd.h>

#define SOUT_CONTROL "ZL0 Sout Gain Volume"
#define HOOK_MAX 2048
/* Every version of our hook carries this line; the level is its V= line, the
 * hum filter its H= line (none: off). An
 * agent recognises an older or newer template by it and rewrites it at its
 * start (c300x_audio_chip_refresh) or at the next level change. */
#define HOOK_MARKER "# c300x-agent audio hook "
/* The vendor's empty Audio_State.sh and IP_PE.cr, the same bytes on 1.7.19,
 * 2.0.2 and 3.0.6. */
#ifndef STOCK_HOOK_SHA256
#define STOCK_HOOK_SHA256 "358cd68c78aa70569e9ec4546afa8c4ff33227f4bf21d8a586ae93a3a0a15aa8"
#endif
#ifndef IP_PROFILE_SHA256
#define IP_PROFILE_SHA256 "03d9dfe656d6d2fc7b367cae47e0b0f01e73ed801fda219ded15e5341488b6bc"
#endif

/* Run as root at every audio state change; it ends with exit 1, like the
 * stub. The mark comes whole (renamed into place) and before the raise: the
 * agent reads the live value while it is there, so a mark without the raise
 * yet counts 0 dB, never the other way round. The states the stub lists,
 * apart from OFF, IP_EU and IP_IU, load a profile with its own gain; anything
 * else (FAKE, an empty or unknown state) gets the profile's 11 back, so
 * nothing leaves it raised. The hum filter (H=1: high-pass on the door input;
 * H=2: also the lowest equalizer bands off) is set in IP_EU too: the words it
 * changes are saved whole to their own mark first, and without that mark
 * nothing is written. A state that loads its own profile has its own words
 * again, so it only drops the marks; every other state, and IP_EU without
 * the filter, writes the saved words back first. Only RD and WR of these five
 * words. Each step that has nothing to do starts no program: the chip tool
 * prints its words as four hex digits at most ("DATA    = %X"), read and
 * changed here with the shell's own means. */
static const char hook_template[] =
    "#!/bin/sh\n"
    HOOK_MARKER "v3\n"
    "V=%d\n"
    "H=%d\n"
    "A=${C300X_AMIXER:-/usr/bin/amixer}\n"
    "M=${C300X_SOUT_MARK:-/run/c300x-sout-raised}\n"
    "Z=${C300X_ZL_TOOL:-/bin/zl38005_ioctl-v2}\n"
    "F=${C300X_HUM_MARK:-/run/c300x-hum-filter}\n"
    "W=05ED; [ \"$H\" != 2 ] || W=\"05ED 0560 0561 0562 0563\"\n"
    "put() { \"$A\" -q -c 0 cset \"name='" SOUT_CONTROL "'\" \"$1\" >/dev/null 2>&1; }\n"
    "low() { [ ! -e \"$M\" ] || { put 11; rm -f \"$M\"; }; }\n"
    "zl() { LD_LIBRARY_PATH=/home/bticino/lib \"$Z\" \"$@\" </dev/null 2>/dev/null; }\n"
    "hex() { case \"$v\" in ''|?????*|*[!0-9A-Fa-f]*) return 1;; esac; while [ ${#v} -lt 4 ]; do v=0$v; done; }\n"
    "rd() { v=; n=0; o=$(LD_LIBRARY_PATH=/home/bticino/lib \"$Z\" -v RD \"$1\" </dev/null 2>/dev/null)\n"
    "while IFS= read -r l; do t=${l##*DATA}; [ \"$t\" != \"$l\" ] || continue; t=${t#\"${t%%%%[! ]*}\"}\n"
    "case \"$t\" in =*) t=${t#=};; *) continue;; esac; t=${t#\"${t%%%%[! ]*}\"}; t=${t%%\"${t##*[![:space:]]}\"}\n"
    "case \"$t\" in *[!0-9A-Fa-f]*) ;; *) v=$t; n=$((n+1));; esac; done <<E\n"
    "$o\n"
    "E\n"
    "[ $n = 1 ] && hex; }\n"
    "back() { [ -e \"$F\" ] || return 0\n"
    "while read -r a v; do case \"$a\" in 05ED|0560|0561|0562|0563) hex && zl WR \"$a\" \"$v\" >/dev/null;; esac; done < \"$F\"\n"
    "rm -f \"$F\" \"$F.new\"; }\n"
    "save() { : > \"$F.new\" || return 1\n"
    "for a in $W; do rd \"$a\" && echo \"$a $v\" >> \"$F.new\" || return 1; [ \"$a\" != 05ED ] || e=$v; done\n"
    "mv -f \"$F.new\" \"$F\"; }\n"
    /* The high-pass bit is 0x0010: the third digit with its lowest bit set. */
    "on() { back; save || { rm -f \"$F.new\"; return; }; c=${e#??}; c=${c%%?}\n"
    "case \"$c\" in [0-9]) c=$((c|1));; [AaBb]) c=B;; [CcDd]) c=D;; *) c=F;; esac\n"
    "zl WR 05ED \"${e%%??}$c${e#???}\" >/dev/null\n"
    "[ \"$H\" != 2 ] || for a in 0560 0561 0562 0563; do zl WR \"$a\" 0000 >/dev/null; done; }\n"
    "case \"$1\" in\n"
    "EN_AUDIO_IP_EU) if [ \"$V\" -gt 11 ]; then echo \"$V\" > \"$M.new\" && mv -f \"$M.new\" \"$M\" && put \"$V\" || rm -f \"$M\" \"$M.new\"; else low; fi\n"
    "if [ \"$H\" -gt 0 ]; then on; else back; fi;;\n"
    "EN_AUDIO_BEEP|EN_AUDIO_PASSTHR|EN_AUDIO_PASSTHR_INT|EN_AUDIO_IP|EN_AUDIO_RINGING|EN_AUDIO_RINGING_LOC"
    "|EN_AUDIO_PLAY_LOC|EN_AUDIO_PLAY_LOC_SCS|EN_AUDIO_REC_SCS|EN_AUDIO_REC_MIC)\n"
    "[ ! -e \"$M\" ] && [ ! -e \"$F\" ] && [ ! -e \"$F.new\" ] || rm -f \"$M\" \"$F\" \"$F.new\";;\n"
    "*) low; back;;\n"
    "esac\n"
    "exit 1\n";

static const char *env_path(const char *name, const char *fallback)
{
    const char *value = getenv(name);
    return value != NULL && value[0] != '\0' ? value : fallback;
}

static const char *hook_path(void)
{
    return env_path("C300X_AUDIO_STATE_HOOK", "/home/root/demo/Audio_State.sh");
}

static const char *mark_path(void)
{
    return env_path("C300X_SOUT_MARK", "/run/c300x-sout-raised");
}

static const char *hum_mark_path(void)
{
    return env_path("C300X_HUM_MARK", "/run/c300x-hum-filter");
}

static void set_err(char *error, size_t error_len, const char *message)
{
    if (error != NULL && error_len > 0) {
        snprintf(error, error_len, "%s", message);
    }
}

size_t c300x_audio_chip_render_hook(int steps, int hum, char *out, size_t out_len)
{
    int written;

    if (steps < 0 || steps > C300X_AUDIO_CHIP_MAX_STEPS || hum < C300X_HUM_FILTER_OFF || hum > C300X_HUM_FILTER_STRONG) {
        return 0;
    }
    written = snprintf(out, out_len, hook_template, C300X_AUDIO_CHIP_STOCK_SOUT + steps, hum);
    return written > 0 && (size_t)written < out_len ? (size_t)written : 0;
}

static int sha_matches(const char *data, size_t len, const char *expected)
{
    char hex[65];
    return c300x_sha256_bytes_hex((const unsigned char *)data, len, hex, sizeof(hex))
        && strcmp(hex, expected) == 0;
}

static int is_stub(const char *data, size_t len)
{
    return sha_matches(data, len, STOCK_HOOK_SHA256);
}

/* The number on a hook's "\n<key>" line (key with its '='), min..max, else
 * fallback. */
static int hook_value(const char *data, const char *key, long min, long max, int fallback)
{
    const char *at = strstr(data, key);
    const char *digits;
    char *end = NULL;
    long value;

    if (at == NULL) {
        return fallback;
    }
    digits = at + strlen(key);
    value = strtol(digits, &end, 10);
    if (end == digits || *end != '\n' || value < min || value > max) {
        return fallback;
    }
    return (int)value;
}

/* The level and the filter a hook of ours carries, 0 when its V= or H= line
 * is not one. */
static void hook_settings(const char *data, int *steps, int *hum)
{
    *steps = hook_value(data, "\nV=", C300X_AUDIO_CHIP_STOCK_SOUT, C300X_AUDIO_CHIP_MAX_SOUT,
        C300X_AUDIO_CHIP_STOCK_SOUT) - C300X_AUDIO_CHIP_STOCK_SOUT;
    *hum = hook_value(data, "\nH=", C300X_HUM_FILTER_OFF, C300X_HUM_FILTER_STRONG, C300X_HUM_FILTER_OFF);
}

/* data is NUL-terminated (c300x_device_file_read). *current: the bytes are
 * exactly what this agent renders for that level. */
static enum c300x_audio_hook_state classify(const char *data, size_t len, int *steps, int *hum, int *current)
{
    char ours[HOOK_MAX];
    size_t ours_len;

    *steps = 0;
    *hum = 0;
    *current = 0;
    if (is_stub(data, len)) {
        return C300X_AUDIO_HOOK_STOCK;
    }
    if (strlen(data) != len || strncmp(data, "#!", 2) != 0 || strstr(data, "\n" HOOK_MARKER) == NULL) {
        return C300X_AUDIO_HOOK_FOREIGN;
    }
    hook_settings(data, steps, hum);
    ours_len = *steps > 0 || *hum > 0 ? c300x_audio_chip_render_hook(*steps, *hum, ours, sizeof(ours)) : 0;
    *current = ours_len == len && memcmp(ours, data, len) == 0;
    return C300X_AUDIO_HOOK_OURS;
}

static enum c300x_audio_hook_state hook_state(int *steps, int *hum, int *current)
{
    char *data = NULL;
    size_t len = 0;
    enum c300x_audio_hook_state state;

    *steps = 0;
    *hum = 0;
    *current = 0;
    if (!c300x_device_file_read(hook_path(), &data, &len, NULL)) {
        return C300X_AUDIO_HOOK_MISSING;
    }
    state = classify(data, len, steps, hum, current);
    free(data);
    return state;
}

enum c300x_audio_hook_state c300x_audio_chip_hook_state(int *steps, int *hum)
{
    int found = 0;
    int filter = 0;
    int current = 0;
    enum c300x_audio_hook_state state = hook_state(&found, &filter, &current);

    if (steps != NULL) {
        *steps = found;
    }
    if (hum != NULL) {
        *hum = filter;
    }
    return state;
}

/* A test names a plain file holding the value instead of the ALSA control. */
static int sout_stand_in(int *value, int write_value)
{
    const char *path = getenv("C300X_SOUT_GAIN_FILE");
    FILE *fp;
    int ok;

    if (path == NULL || path[0] == '\0') {
        return -1;
    }
    fp = fopen(path, write_value >= 0 ? "we" : "re");
    if (fp == NULL) {
        return 0;
    }
    ok = write_value >= 0 ? fprintf(fp, "%d\n", write_value) > 0 : fscanf(fp, "%d", value) == 1;
    return fclose(fp) == 0 && ok;
}

/* One ALSA control ioctl on card 0, no library and no child process. */
static int sout_control(int *value, int write_value)
{
    struct snd_ctl_elem_value control;
    int stand_in = sout_stand_in(value, write_value);
    int fd;
    int ok;

    if (stand_in >= 0) {
        return stand_in;
    }
    fd = open(env_path("C300X_ALSA_CONTROL", "/dev/snd/controlC0"), O_RDWR | O_CLOEXEC);
    if (fd < 0) {
        return 0;
    }
    memset(&control, 0, sizeof(control));
    control.id.iface = SNDRV_CTL_ELEM_IFACE_MIXER;
    snprintf((char *)control.id.name, sizeof(control.id.name), "%s", SOUT_CONTROL);
    if (write_value >= 0) {
        control.value.integer.value[0] = write_value;
        ok = ioctl(fd, SNDRV_CTL_IOCTL_ELEM_WRITE, &control) >= 0;
    } else {
        ok = ioctl(fd, SNDRV_CTL_IOCTL_ELEM_READ, &control) == 0;
        *value = (int)control.value.integer.value[0];
    }
    close(fd);
    return ok;
}

static int read_sout(int *value)
{
    int read_value = -1;
    if (!sout_control(&read_value, -1) || read_value < 0 || read_value > C300X_AUDIO_CHIP_MAX_SOUT) {
        return 0;
    }
    *value = read_value;
    return 1;
}

int c300x_audio_chip_supported(void)
{
    char hex[65];
    int value;

    return c300x_device_sound_path_writable()
        && c300x_sha256_file_hex(env_path("C300X_ZL_IP_PROFILE", "/home/bticino/microsemi/IP_PE.cr"), hex, sizeof(hex))
        && strcmp(hex, IP_PROFILE_SHA256) == 0
        && access(env_path("C300X_AMIXER", "/usr/bin/amixer"), X_OK) == 0
        && read_sout(&value);
}

static int read_mark(int *value)
{
    FILE *fp = fopen(mark_path(), "re");
    int ok;

    if (fp == NULL) {
        return 0;
    }
    ok = fscanf(fp, "%d", value) == 1 && *value > C300X_AUDIO_CHIP_STOCK_SOUT
        && *value <= C300X_AUDIO_CHIP_MAX_SOUT;
    fclose(fp);
    return ok;
}

int c300x_audio_chip_current_db(int *db)
{
    int marked = 0;
    int parsed;
    int value;

    *db = 0;
    if (access(mark_path(), F_OK) != 0) {
        return 1;
    }
    /* The live value wins: a level changed during the call is not in the
     * chip before the next state change. A mark caught half written still
     * says the hook raised the gain. */
    parsed = read_mark(&marked);
    if (!read_sout(&value)) {
        if (!parsed) {
            return 0;
        }
        value = marked;
    }
    *db = (value - C300X_AUDIO_CHIP_STOCK_SOUT) * C300X_AUDIO_CHIP_DB_PER_STEP;
    return 1;
}

/* A call that ends after the stub is back runs no hook of ours any more:
 * put the profile's value back now. */
static void lower_raised_gain(void)
{
    int unused = 0;

    if (access(mark_path(), F_OK) == 0) {
        (void)sout_control(&unused, C300X_AUDIO_CHIP_STOCK_SOUT);
        (void)unlink(mark_path());
    }
}

/* The filter words a running call still has go back as our hook writes them
 * back in any state but IP_EU: this agent's hook, run from memory, so no
 * state change can set them again once the stub is in place. */
static void restore_hum_filter(void)
{
    char hook[HOOK_MAX];

    if (access(hum_mark_path(), F_OK) == 0 && c300x_audio_chip_render_hook(0, 0, hook, sizeof(hook)) > 0) {
        (void)c300x_run_shell_script(hook, "EN_AUDIO_OFF");
    }
}

/* Also takes off a hook that is kept but not laid over. */
static int restore_stub(char *error, size_t error_len)
{
    int raised = c300x_audio_chip_hook_state(NULL, NULL) == C300X_AUDIO_HOOK_OURS;

    if (!c300x_overlay_drop(hook_path(), error, error_len)) {
        return 0;
    }
    if (raised) {
        lower_raised_gain();
        restore_hum_filter();
    }
    return 1;
}

int c300x_audio_chip_apply(int steps, int hum, char *error, size_t error_len)
{
    char hook[HOOK_MAX];
    size_t hook_len;
    int current = 0;
    int current_hum = 0;
    int exact = 0;
    enum c300x_audio_hook_state state;

    if (!c300x_device_identity_allows_writes()) {
        set_err(error, error_len, "device_model_incompatible");
        return 0;
    }
    if (steps < 0 || steps > C300X_AUDIO_CHIP_MAX_STEPS || hum < C300X_HUM_FILTER_OFF || hum > C300X_HUM_FILTER_STRONG) {
        set_err(error, error_len, "invalid_level");
        return 0;
    }
    if (steps == 0 && hum == C300X_HUM_FILTER_OFF) {
        return restore_stub(error, error_len);
    }
    state = hook_state(&current, &current_hum, &exact);
    if (state == C300X_AUDIO_HOOK_OURS && current == steps && current_hum == hum && exact) {
        return 1;
    }
    if (state != C300X_AUDIO_HOOK_STOCK && state != C300X_AUDIO_HOOK_OURS) {
        set_err(error, error_len, state == C300X_AUDIO_HOOK_MISSING ? "hook_missing" : "hook_foreign");
        return 0;
    }
    hook_len = c300x_audio_chip_render_hook(steps, hum, hook, sizeof(hook));
    if (hook_len == 0) {
        set_err(error, error_len, "render_failed");
        return 0;
    }
    return c300x_overlay_put(hook_path(), hook, hook_len, error, error_len);
}

/* A template fix reaches an installed hook without a level change. Never
 * while a call has the chip raised: the mark is the one thing the hook that
 * raised the gain and the hook that lowers it again must agree on, and a
 * newer template may keep it elsewhere; the same holds for the filter's
 * saved words. The hook that wrote a mark undoes it itself; the next start
 * or level change brings the new template. */
int c300x_audio_chip_refresh(char *error, size_t error_len)
{
    char hook[HOOK_MAX];
    size_t hook_len;
    int steps = 0;
    int hum = 0;
    int exact = 0;

    if (hook_state(&steps, &hum, &exact) != C300X_AUDIO_HOOK_OURS || (steps == 0 && hum == 0) || exact
        || access(mark_path(), F_OK) == 0 || access(hum_mark_path(), F_OK) == 0
        || !c300x_audio_chip_supported()) {
        return 1;
    }
    hook_len = c300x_audio_chip_render_hook(steps, hum, hook, sizeof(hook));
    if (hook_len == 0) {
        set_err(error, error_len, "render_failed");
        return 0;
    }
    return c300x_overlay_put(hook_path(), hook, hook_len, error, error_len);
}
