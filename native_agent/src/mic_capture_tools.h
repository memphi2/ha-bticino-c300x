#ifndef C300X_MIC_CAPTURE_TOOLS_H
#define C300X_MIC_CAPTURE_TOOLS_H

#include "mic_capture_device.h"
#include "mic_cue.h"

/* The start of both microphone scripts. The seven controls the audio chip's
 * configurations and the device's own software set differently per state:
 * read before the capture, set back after it. CLOSED defines closed(): the
 * sound card is not in use (sound_idle.h). */
#define C300X_MIC_TOOLS(CLOSED) \
    "A=${C300X_AMIXER:-/usr/bin/amixer}\n" \
    "P=${C300X_PCM_STATUS:-/proc/asound/card0/pcm0p/sub0/status}\n" \
    "Q=${C300X_PCM_CAPTURE_STATUS:-" C300X_MIC_CAPTURE_PCM_STATUS "}\n" \
    "Z=${C300X_ZL_TOOL:-/bin/zl38005_ioctl-v2}\n" \
    "D=${C300X_ZL_CONFIG_DIR:-/home/bticino/microsemi}\n" \
    "T=$1; L=$4\n" \
    "put() { \"$A\" -q cset \"name='$1'\" \"$2\"; }\n" \
    "val() { \"$A\" cget \"name='$1'\" 2>/dev/null | sed -n 's/.*: values=//p'; }\n" \
    "zl() { if [ -n \"$L\" ]; then LD_LIBRARY_PATH=\"$L\" \"$Z\" \"$@\"; else \"$Z\" \"$@\"; fi >/dev/null 2>&1; }\n" \
    CLOSED \
    "ctls() { for c in 'ZL0 Mute Rout' 'ZL0 Mute Sout' 'ZL0 AEC Adaptation Disable'" \
    " 'ZL0 LEC Adaptation Disable' 'ZL0 Rout Gain Volume' 'ZL0 Sout Gain Volume' 'TPA2028D1 Volume'\n" \
    "do \"$@\" \"$c\"; done; }\n" \
    C300X_MIC_CUE_SHELL

#endif
