#include "mic_capture_device.h"
#include "mic_capture.h"
#include "mic_cue.h"

#define STR2(value) #value
#define STR(value) STR2(value)

/* The seven controls the audio chip's configurations and the device's own
 * software set differently per state: read before the capture, set back after it. */
#define TOOLS \
    "A=${C300X_AMIXER:-/usr/bin/amixer}\n" \
    "P=${C300X_PCM_STATUS:-/proc/asound/card0/pcm0p/sub0/status}\n" \
    "Q=${C300X_PCM_CAPTURE_STATUS:-" C300X_MIC_CAPTURE_PCM_STATUS "}\n" \
    "Z=${C300X_ZL_TOOL:-/bin/zl38005_ioctl-v2}\n" \
    "D=${C300X_ZL_CONFIG_DIR:-/home/bticino/microsemi}\n" \
    "T=$1; L=$4\n" \
    "put() { \"$A\" -q cset \"name='$1'\" \"$2\"; }\n" \
    "val() { \"$A\" cget \"name='$1'\" 2>/dev/null | sed -n 's/.*: values=//p'; }\n" \
    "zl() { if [ -n \"$L\" ]; then LD_LIBRARY_PATH=\"$L\" \"$Z\" \"$@\"; else \"$Z\" \"$@\"; fi >/dev/null 2>&1; }\n" \
    "closed() { grep -q closed \"$P\" && grep -q closed \"$Q\"; }\n" \
    "ctls() { for c in 'ZL0 Mute Rout' 'ZL0 Mute Sout' 'ZL0 AEC Adaptation Disable'" \
    " 'ZL0 LEC Adaptation Disable' 'ZL0 Rout Gain Volume' 'ZL0 Sout Gain Volume' 'TPA2028D1 Volume'\n" \
    "do \"$@\" \"$c\"; done; }\n" \
    C300X_MIC_CUE_SHELL

/* The device records its microphone in its sound state for a voice memo, with
 * the audio chip's configuration for it loaded (to RAM, never saved) and the
 * microphone's way out of the chip unmuted; the device's own software does the
 * same. The script takes the sound path only from an idle device, and first
 * notes what to set back: the vendor's configuration closest to the one the
 * chip has (its tool writes the current one into the working directory) and
 * the controls. The answer to the client is written here, once it is known:
 * the sound after a 200, or why there is none. Nothing else reaches the
 * client: the script's own standard output is closed. While the recorder
 * runs, a sound state other than the script's own means the device took its
 * sound path back; the recorder ends and nothing is touched any more. Asked
 * for with $5, the tone comes once the state is noted and before the
 * microphone is switched, so that it is not recorded. The script has no
 * signal handling: a stop or a door call ends its whole process group at once. */
const char C300X_MIC_CAPTURE_SCRIPT[] =
    TOOLS
    "R=${C300X_ARECORD:-/usr/bin/arecord}\n"
    "exec 3>&1 >/dev/null\n"
    "say() { b=\"{\\\"ok\\\":false,\\\"error\\\":\\\"mic_$2\\\"}\"\n"
    "printf 'HTTP/1.1 %s\\r\\nContent-Type: application/json\\r\\nContent-Length: %s\\r\\n"
    "Connection: close\\r\\n\\r\\n%s\\n' \"$1\" \"$((${#b} + 1))\" \"$b\" >&3; }\n"
    "idle() { [ \"$(val Zia_Aud_St)\" = 0 ] && closed; }\n"
    "busy() { rm -f \"$T/state\" \"$T/cue\"; say '409 Conflict' device_busy; exit " STR(C300X_MIC_EXIT_DEVICE_BUSY) "; }\n"
    "fail() { say '500 Internal Server Error' sound_path_failed; exit 4; }\n"
    "n=0\n"
    "until idle; do n=$((n + 1)); [ \"$n\" -lt 12 ] || busy; sleep 0.1; done\n"
    "mkdir -p \"$T\" && cd \"$T\" || fail\n"
    "rm -f state ZLUpload_CFRegister_RAM.cr\n"
    "zl READ_CURRENT_CFGR && [ -s ZLUpload_CFRegister_RAM.cr ] || fail\n"
    "best=; least=17\n"
    "for f in \"$D\"/*.cr; do\n"
    "d=$(awk 'NR==FNR{a[FNR]=$0;n=FNR;next} a[FNR]!=$0{d++} END{print d+(n>FNR?n-FNR:0)}'"
    " ZLUpload_CFRegister_RAM.cr \"$f\")\n"
    "[ \"${d:-99}\" -ge \"$least\" ] || { least=$d; best=${f##*/}; }\n"
    "done\n"
    "[ -n \"$best\" ] || fail\n"
    "sav() { echo \"$1=$(val \"$1\")\"; }\n"
    "{ echo \"profile=$best\"; ctls sav; } > state.new && mv state.new state || fail\n"
    "idle || busy\n"
    "[ -z \"$5\" ] || { tone; calm || busy; }\n"
    "put Zia_Aud_St 12 && rm -f cue && zl DOWNLOAD_CR \"$D/MEMO_RECORD.cr\" NOT_SAVE NOT_FORCE && put 'ZL0 Mute Sout' off"
    " && put 'ZL0 AEC Adaptation Disable' off && put 'ZL0 LEC Adaptation Disable' off || fail\n"
    "[ \"$(val Zia_Aud_St)\" = 12 ] || busy\n"
    "printf 'HTTP/1.1 200 OK\\r\\nContent-Type: audio/L16;rate=" STR(C300X_MIC_CAPTURE_RATE)
    ";channels=" STR(C300X_MIC_CAPTURE_CHANNELS) "\\r\\nConnection: close\\r\\n\\r\\n' >&3\n"
    "\"$R\" -q -t raw -D \"$3\" -f S16_LE -r " STR(C300X_MIC_CAPTURE_RATE) " -c " STR(C300X_MIC_CAPTURE_CHANNELS)
    " -d \"$2\" >&3 2>/dev/null &\n"
    "r=$!\n"
    "while kill -0 \"$r\" 2>/dev/null; do\n"
    /* A recorder that has just ended closed the sound device itself. */
    "[ \"$(val Zia_Aud_St)\" = 12 ] || { grep -q closed \"$Q\" && break; kill -9 \"$r\"; exit "
    STR(C300X_MIC_EXIT_YIELDED) "; }\n"
    "sleep 0.15\n"
    "done\n"
    "wait \"$r\"; s=$?\n"
    "[ \"$s\" != 0 ] || exit 0\n"
    "[ \"$s\" != 141 ] || exit 8\n"
    "exit 5\n";

/* After a capture the chip gets the configuration back that it had, then the
 * controls. Only an idle device is touched: one whose software has a sound
 * state of its own, or that plays or records, has set its sound path itself.
 * A sound state the capture left behind is switched off: its recorder never
 * ran, or the sound driver does not switch off by itself when the card is
 * closed (firmware 3.0.x; the one of 1.7.x and 2.0.x does); so is a key tone
 * state that the file "cue" says is a tone's own. Asked for with $5, the
 * tone that tells the end comes first, and the device is looked at again.
 * Without a saved state, after a capture that gave way, only the amplifier
 * and the speaker of a tone that was cut off are switched off. */
const char C300X_MIC_RESTORE_SCRIPT[] =
    TOOLS
    "sleep \"$2\"\n"
    "n=0\n"
    "gone() { rm -f \"$T/state\" \"$T/cue\"; exit 6; }\n"
    "off() { case \"$(val Zia_Aud_St)\" in 12) put Zia_Aud_St 0;; 1) [ ! -f \"$T/cue\" ] || put Zia_Aud_St 0;; esac; }\n"
    "until case \"$(val Zia_Aud_St)\" in 0|12) closed;; 1) [ -f \"$T/cue\" ] && closed;; *) false;; esac; do\n"
    "n=$((n + 1)); [ \"$n\" -lt 15 ] || gone\n"
    "sleep 0.15\n"
    "done\n"
    "off\n"
    "if [ -f \"$T/state\" ]; then\n"
    "[ -z \"$5\" ] || { tone; calm || gone; off; }\n"
    "p=$(sed -n 's/^profile=//p' \"$T/state\")\n"
    "case \"$p\" in */*) ;; *.cr) [ -r \"$D/$p\" ] && zl DOWNLOAD_CR \"$D/$p\" NOT_SAVE NOT_FORCE;; esac\n"
    "back() { v=$(sed -n \"s/^$1=//p\" \"$T/state\"); [ -z \"$v\" ] || put \"$1\" \"$v\"; }\n"
    "ctls back\n"
    "elif [ -f \"$T/cue\" ]; then put 'TPA2028D1 Volume' 0; put 'ZL0 Mute Rout' on\n"
    "fi\n"
    "rm -f \"$T/state\" \"$T/cue\" \"$T/ZLUpload_CFRegister_RAM.cr\"\n"
    "exit 0\n";

/* A later agent finds a script by the start of its command line: 8192 bytes. */
_Static_assert(sizeof(C300X_MIC_CAPTURE_SCRIPT) < 7800 && sizeof(C300X_MIC_RESTORE_SCRIPT) < 7800, "script too long");
