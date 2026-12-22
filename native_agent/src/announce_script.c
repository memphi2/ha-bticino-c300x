#include "announce_device.h"
#include "device_profile.h"
#include "sound_idle.h"

/* NODES: what firmware 3.0.x needs to tell whether the card plays (sound_idle.h). */
#define TOOLS(NODES) \
    "A=${C300X_AMIXER:-/usr/bin/amixer}\n" \
    "S=${C300X_PCM_STATUS:-/proc/asound/card0/pcm0p/sub0/status}\n" \
    "put() { \"$A\" -q cset \"name='$1'\" \"$2\"; }\n" \
    "val() { \"$A\" cget \"name='$1'\" 2>/dev/null | sed -n 's/.*: values=//p'; }\n" \
    NODES

/* The device plays sound only in a sound state with the audio chip's
 * configuration for it loaded (to RAM, never saved), the speaker unmuted and
 * the amplifier on; the device's own software does the same for a voice
 * memo. The gain before, and that the speaker is on, are told to the agent. The script has no signal
 * handling: a stop or a door call ends its whole process group at once.
 * DEVICE: the sound device the station's own software plays on. Firmware
 * 1.7.x and 2.0.x open the card itself (hw:0), which one program at a time
 * can; firmware 3.0.x plays through "default" of /etc/asound.conf (dmix over
 * hw:0,0), where a player on the card itself would lock the station's ring
 * and key tones out while it plays. */
#define PLAY(NODES, PLAYBACK_CLOSED, DEVICE) \
    TOOLS(NODES) \
    "P=${C300X_APLAY:-/usr/bin/aplay}\n" \
    "Z=${C300X_ZL_TOOL:-/bin/zl38005_ioctl-v2}\n" \
    "C=${C300X_ZL_PLAY_CONFIG:-/home/bticino/microsemi/MEMO_AM_PLAY.cr}\n" \
    "case \"$(val Zia_Aud_St)\" in 0|9) " PLAYBACK_CLOSED " || exit 3;; *) exit 3;; esac\n" \
    "echo \"gain=$(val 'ZL0 Rout Gain Volume')\"\n" \
    "put Zia_Aud_St 9 || exit 4\n" \
    "LD_LIBRARY_PATH=/home/bticino/lib \"$Z\" DOWNLOAD_CR \"$C\" NOT_SAVE NOT_FORCE >/dev/null 2>&1 || exit 4\n" \
    "put 'ZL0 Mute Rout' off && put 'ZL0 Rout Gain Volume' \"$2\" && put 'TPA2028D1 Volume' 9 || exit 4\n" \
    "echo speaker=on\n" \
    "if [ \"$3\" = live ]; then \"$P\" -q -D " DEVICE " -t raw -f S16_LE -c 1 -r 16000 || exit 5; exit 0; fi\n" \
    "\"$P\" -q -D " DEVICE " -d \"$3\" \"$1\" || exit 5\n"

/* After every sound the speaker is muted, the amplifier off and the gain as
 * before. While the device's software has a state of its own or plays itself,
 * the speaker is its: switching off waits until the device is idle again, ten
 * minutes at a time, and says so when it gave up. Its sound driver sets the
 * state to off by itself when a playing ends. */
#define CLEAN(NODES, PLAYBACK_CLOSED) \
    TOOLS(NODES) \
    "sleep \"$2\"\n" \
    "n=0\n" \
    "until case \"$(val Zia_Aud_St)\" in 0|9) " PLAYBACK_CLOSED ";; *) false;; esac; do\n" \
    "n=$((n + 1)); [ \"$n\" -lt \"${C300X_ANNOUNCE_IDLE_CHECKS:-300}\" ] || exit 6\n" \
    "sleep \"${C300X_ANNOUNCE_IDLE_POLL:-2}\"\n" \
    "done\n" \
    "put 'ZL0 Mute Rout' on; put 'TPA2028D1 Volume' 0\n" \
    "[ -z \"$3\" ] || put 'ZL0 Rout Gain Volume' \"$3\"\n" \
    "[ \"$(val Zia_Aud_St)\" != 9 ] || put Zia_Aud_St 0\n" \
    "exit 0\n"

static const char PLAY_SCRIPT[] = PLAY("", C300X_PLAYBACK_CLOSED_PROC, "plughw:0,0");
static const char CLEAN_SCRIPT[] = CLEAN("", C300X_PLAYBACK_CLOSED_PROC);
static const char PLAY_SCRIPT_SHARED[] = PLAY(C300X_SOUND_NODES_SHELL, C300X_PLAYBACK_CLOSED_NODES, "default");
static const char CLEAN_SCRIPT_SHARED[] = CLEAN(C300X_SOUND_NODES_SHELL, C300X_PLAYBACK_CLOSED_NODES);

const char *c300x_announce_play_script(void)
{
    return c300x_device_sound_card_shared() ? PLAY_SCRIPT_SHARED : PLAY_SCRIPT;
}

const char *c300x_announce_clean_script(void)
{
    return c300x_device_sound_card_shared() ? CLEAN_SCRIPT_SHARED : CLEAN_SCRIPT;
}
