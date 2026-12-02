#ifndef C300X_MIC_CUE_H
#define C300X_MIC_CUE_H

/* The tone that tells when the station listens: the station's own key tone,
 * the way its software plays it on firmware 1.7.x, 2.0.x and 3.0.x alike
 * (hal_audio_enable(BEEP), then hal_set_amplifier_volume(80, ring)): the
 * sound state for a key tone, the audio chip's configuration for it (to RAM
 * only), the speaker gain and the amplifier of row 80 % of the device's
 * table for ringing, the speaker unmuted, and the device's player. When
 * tone() returns the sound is over, the amplifier off and the speaker muted,
 * however far it came. The file "cue" in the state directory says that a
 * key tone state found on the device is the script's own; the sound driver
 * of firmware 3.0.x keeps it when the player ends.
 * calm() waits half a second for the device to be idle after the tone; any
 * other sound state is the device's own.
 * Shell text for both scripts, after their tools; $3 is the sound device. */
#define C300X_MIC_CUE_SHELL \
    "Y=${C300X_APLAY:-/usr/bin/aplay}\n" \
    "W=${C300X_MIC_CUE_FILE:-/home/bticino/ringtones/beep.wav}\n" \
    "S=$3\n" \
    "tone() { : > \"$T/cue\"\n" \
    "put Zia_Aud_St 1 && zl DOWNLOAD_CR \"$D/BEEP.cr\" NOT_SAVE NOT_FORCE && put 'ZL0 Rout Gain Volume' 64" \
    " && put 'TPA2028D1 Volume' 14 && put 'ZL0 Mute Rout' off" \
    " && \"$Y\" -q -D \"$S\" -d 1 \"$W\" >/dev/null 2>&1 3>&-\n" \
    "put 'TPA2028D1 Volume' 0; put 'ZL0 Mute Rout' on; }\n" \
    "calm() { n=0; until case \"$(val Zia_Aud_St)\" in 0|1) closed;; *) false;; esac; do\n" \
    "n=$((n + 1)); [ \"$n\" -lt 5 ] || return 1; sleep 0.1; done; }\n"

/* The player and the two files of the key tone are there. */
int c300x_mic_cue_supported(void);
/* The body of a start, empty or a JSON object: 1 and whether the tones are
 * asked for; 0 if its "cue" is not true or false. */
int c300x_mic_cue_request(const char *body, int *cue);

#endif
