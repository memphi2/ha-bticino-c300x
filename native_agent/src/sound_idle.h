#ifndef C300X_SOUND_IDLE_H
#define C300X_SOUND_IDLE_H

/* Whether nobody plays or records on the sound card, as shell text for the
 * scripts that take the sound path. On firmware 1.7.x and 2.0.x the sound
 * driver says so in the status file of each side of the card in /proc: P is
 * the playing side's, Q the capture side's, S the playing side's in the
 * announcement scripts. */
#define C300X_SOUND_CLOSED_PROC "closed() { grep -q closed \"$P\" && grep -q closed \"$Q\"; }\n"
#define C300X_CAPTURE_CLOSED_PROC "grep -q closed \"$Q\""
#define C300X_PLAYBACK_CLOSED_PROC "grep -q closed \"$S\""

/* Firmware 3.0.x: its kernel has no such files (CONFIG_SND_VERBOSE_PROCFS is
 * off). Every user of the card, the device's own through dmix and dsnoop too,
 * holds the device node of its side open itself while it plays or records
 * (alsa-lib 1.2.6: each client opens hw:0,0, no server). unused() is true when
 * the firmware's busybox fuser finds nobody: it then says nothing and exits 1.
 * It also exits 1 for a node it cannot find, so a node is looked at first. A
 * missing node or tool, or any other answer, counts as in use. */
#define C300X_SOUND_NODES_SHELL \
    "F=${C300X_FUSER:-/usr/bin/fuser}\n" \
    "N=${C300X_PCM_NODE:-/dev/snd/pcmC0D0p}\n" \
    "M=${C300X_PCM_CAPTURE_NODE:-/dev/snd/pcmC0D0c}\n" \
    "unused() { for u; do [ -c \"$u\" ] || return 1; done; u=$(\"$F\" \"$@\" 2>&1); [ $? = 1 ] && [ -z \"$u\" ]; }\n"
#define C300X_SOUND_CLOSED_NODES C300X_SOUND_NODES_SHELL "closed() { unused \"$N\" \"$M\"; }\n"
#define C300X_CAPTURE_CLOSED_NODES "unused \"$M\""
#define C300X_PLAYBACK_CLOSED_NODES "unused \"$N\""

#endif
