#include "mic_capture_device.h"
#include "announce_file.h"
#include "command_job.h"
#include "device_profile.h"
#include "http_util.h"
#include "mic_capture.h"
#include "mic_cue.h"
#include "json_util.h"

#include <fcntl.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

#define STR2(value) #value
#define STR(value) STR2(value)
/* The script and the recorder end by themselves; the agent ends what hangs. */
#define CAPTURE_DEADLINE_MS ((C300X_MIC_CAPTURE_SECONDS + 5) * 1000)
#define RESTORE_DEADLINE_MS 15000

/* Firmware 3.0.x: the device's own software opens the sound card through
 * the shared capture of /etc/asound.conf ("default": plug over dsnoop_44100),
 * as the same user as the agent. A recorder on the card itself would lock it
 * out; on "default" both read the one open card. Its sound driver has no
 * switching off of its own when the card is closed. */
static int shared_sound_device(void)
{
    return c300x_device_sound_card_shared();
}

int c300x_mic_capture_known_device(void)
{
    /* The C100X has another audio chip and no proven microphone path. */
    return c300x_device_sound_path_writable()
        && (c300x_device_display_kind() == C300X_DISPLAY_QT4_ONDISK || shared_sound_device());
}

const char *c300x_mic_capture_state_dir(void)
{
    /* Only root writes in /run: nobody else can put a file or a link there. */
    return c300x_announce_path("C300X_MIC_STATE_DIR", "/run/c300x-mic");
}

static const char *state_file(void)
{
    static char path[256];

    snprintf(path, sizeof(path), "%s/state", c300x_mic_capture_state_dir());
    return path;
}

void c300x_mic_capture_drop_state(void)
{
    (void)unlink(state_file());
}

int c300x_mic_capture_has_state(void)
{
    return access(state_file(), F_OK) == 0;
}

int c300x_mic_capture_supported(const struct c300x_mic_capture *mic)
{
    char config[256];

    snprintf(config, sizeof(config), "%s/MEMO_RECORD.cr",
        c300x_announce_path("C300X_ZL_CONFIG_DIR", "/home/bticino/microsemi"));
    return c300x_mic_capture_known_device() && mic->door_events
        && access(c300x_announce_path("C300X_AMIXER", "/usr/bin/amixer"), X_OK) == 0
        && access(c300x_announce_path("C300X_ARECORD", "/usr/bin/arecord"), X_OK) == 0
        && access(c300x_announce_path("C300X_ZL_TOOL", "/bin/zl38005_ioctl-v2"), X_OK) == 0
        && access(config, R_OK) == 0;
}

int c300x_mic_capture_offer(const struct c300x_mic_capture *mic)
{
    return !c300x_mic_capture_supported(mic) ? 0 : c300x_mic_cue_supported() ? 2 : 1;
}

/* The sound device to record from, and where the chip tool's library is
 * unless the firmware has it in its library path (3.0.x: /usr/lib). The
 * shared device gives the same 8 kHz stereo: its plug converts. */
static void device_arguments(const char **sound_device, const char **library_path)
{
    *sound_device = shared_sound_device() ? "default" : "plughw:0,0";
    *library_path = shared_sound_device() ? "" : "/home/bticino/lib";
}

int c300x_mic_capture_start_script(struct c300x_command_job *job, int client_fd, int cue)
{
    const char *sound_device, *library_path;
    char *argv[] = {"/bin/sh", "-c", NULL, C300X_MIC_CAPTURE_NAME,
        (char *)c300x_mic_capture_state_dir(), STR(C300X_MIC_CAPTURE_SECONDS), NULL, NULL, cue ? "1" : "", NULL};
    int flags = fcntl(client_fd, F_GETFL);
    int one = 1, null_fd;

    device_arguments(&sound_device, &library_path);
    argv[2] = (char *)(shared_sound_device() ? C300X_MIC_CAPTURE_SCRIPT_SHARED : C300X_MIC_CAPTURE_SCRIPT);
    argv[6] = (char *)sound_device;
    argv[7] = (char *)library_path;
    /* The recorder writes at the pace of the sound and waits for a slow client. */
    if (flags < 0 || fcntl(client_fd, F_SETFL, flags & ~O_NONBLOCK) < 0) {
        return 0;
    }
    set_socket_timeout(client_fd, 0);
    (void)setsockopt(client_fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
    if (!c300x_command_job_start_stdout(job, argv[0], argv, client_fd, CAPTURE_DEADLINE_MS)) {
        return 0;
    }
    /* The socket is the script's alone now. The request's end would shut the
     * connection down for the script too: the agent's number leads nowhere. */
    null_fd = open("/dev/null", O_RDWR | O_CLOEXEC);
    if (null_fd < 0 || dup2(null_fd, client_fd) < 0) {
        /* The connection cannot be kept apart from the request: no capture. */
        c300x_command_job_close(job);
        c300x_command_job_init(job);
        if (null_fd >= 0) {
            close(null_fd);
        }
        return 0;
    }
    (void)fcntl(client_fd, F_SETFD, FD_CLOEXEC);
    close(null_fd);
    return 1;
}

int c300x_mic_capture_start_restore(struct c300x_command_job *job, int delay_seconds, int cue)
{
    const char *sound_device, *library_path;
    char delay_text[16];
    char *argv[] = {"/bin/sh", "-c", NULL, C300X_MIC_RESTORE_NAME,
        (char *)c300x_mic_capture_state_dir(), delay_text, NULL, NULL, cue ? "1" : "", NULL};

    device_arguments(&sound_device, &library_path);
    argv[2] = (char *)(shared_sound_device() ? C300X_MIC_RESTORE_SCRIPT_SHARED : C300X_MIC_RESTORE_SCRIPT);
    argv[6] = (char *)sound_device;
    argv[7] = (char *)library_path;
    snprintf(delay_text, sizeof(delay_text), "%d", delay_seconds);
    return c300x_command_job_start_wait(job, argv[0], argv, delay_seconds * 1000 + RESTORE_DEADLINE_MS);
}

const char *c300x_mic_capture_result_of(int ending, int timed_out, int status)
{
    if (ending == C300X_MIC_YIELDED || ending == C300X_MIC_STOPPED) {
        return ending == C300X_MIC_YIELDED ? "yielded" : "stopped";
    }
    if (timed_out) {
        return "timeout";
    }
    return status == 0 ? "completed" : status == 8 ? "closed" : status == C300X_MIC_EXIT_DEVICE_BUSY ? "device_busy"
        : status == C300X_MIC_EXIT_YIELDED ? "yielded" : status == 4 ? "sound_path_failed"
        : status == 5 ? "capture_failed" : "failed";
}

void c300x_mic_capture_wait_closed(void)
{
    const char *path = c300x_announce_path("C300X_PCM_CAPTURE_STATUS", C300X_MIC_CAPTURE_PCM_STATUS);

    /* A shared card locks nobody out, and stays open while another reads it. */
    if (shared_sound_device()) {
        return;
    }
    for (int round = 0; round < 30; round++) {
        char text[64] = "";
        int fd = open(path, O_RDONLY | O_CLOEXEC);
        ssize_t size = fd >= 0 ? read(fd, text, sizeof(text) - 1) : -1;

        if (fd >= 0) {
            close(fd);
        }
        if (size < 0 || strstr(text, "closed") != NULL) {
            return;
        }
        (void)usleep(10000);
    }
}

void c300x_mic_capture_status_json(const struct c300x_mic_capture *mic, char *body, size_t size)
{
    snprintf(body, size,
        "{\"ok\":true,\"supported\":%s,\"capturing\":%s,\"busy\":%s,\"result\":\"%s\","
        "\"rate\":%d,\"channels\":%d,\"max_seconds\":%d}\n",
        JSON_BOOL(c300x_mic_capture_supported(mic)), JSON_BOOL(c300x_mic_capture_capturing(mic)),
        JSON_BOOL(c300x_mic_capture_busy(mic)), mic->result, C300X_MIC_CAPTURE_RATE,
        C300X_MIC_CAPTURE_CHANNELS, C300X_MIC_CAPTURE_SECONDS);
}
