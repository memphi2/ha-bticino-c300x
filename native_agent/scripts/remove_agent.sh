#!/bin/sh
# Removes the agent. Its patches of the station are only laid over the
# original files at the start, so they are gone with the reboot that ends this;
# undone here is only what the agent changed elsewhere.
set -u

AGENT_DIR="${C300X_AGENT_DIR:-/home/bticino/cfg/extra/c300x-native-agent}"
BACKUP_ROOT="${C300X_BACKUP_ROOT:-/home/bticino/cfg/extra/c300x-device-file-backups}"
INIT_SCRIPT="${C300X_INIT_SCRIPT:-/etc/init.d/c300x-native-agent}"
INIT_LINK="${C300X_INIT_LINK:-/etc/rc5.d/S40c300x-native-agent}"
SSH_INIT="${C300X_SSH_INIT:-/etc/init.d/dropbear}"
REBOOT="${C300X_REBOOT:-/sbin/reboot}"
LEGACY_BRIDGE="${C300X_LEGACY_MQTT_BRIDGE:-/etc/tcpdump2mqtt/TcpDump2Mqtt}"
LEGACY_BRIDGE_MODE="$BACKUP_ROOT/legacy-mqtt/bridge-mode"

case "${1:-}" in
    remove)
        # From a copy: the shell reads on while the agent's folder goes.
        COPY="$(mktemp "${TMPDIR:-/tmp}/c300x-remove-agent.XXXXXX")" || exit 1
        trap 'rm -f "$COPY"' EXIT
        cp "$0" "$COPY" || exit 1
        sh "$COPY" --run-from-tmp
        exit $?
        ;;
    --run-from-tmp) ;;
    *)
        printf 'Usage: %s remove\n' "$0" >&2
        exit 64
        ;;
esac

ROOT_WRITABLE=0
AGENT_STOPPED=0

root_writable() {
    mount -o remount,rw / >/dev/null 2>&1 || return 1
    ROOT_WRITABLE=1
}

root_readonly() {
    [ "$ROOT_WRITABLE" = 0 ] || mount -o remount,ro / >/dev/null 2>&1 || return 1
    ROOT_WRITABLE=0
}

# Nothing is removed yet: the station goes on as before.
abort() {
    printf '%s; the agent stays installed\n' "$1" >&2
    root_readonly || printf 'The root file system stays writable until the next reboot\n' >&2
    if [ "$AGENT_STOPPED" = 1 ]; then
        "$INIT_SCRIPT" restart >/dev/null 2>&1 \
            || printf 'The agent could not be started again; start it with %s restart\n' "$INIT_SCRIPT" >&2
    fi
    exit 1
}
trap 'abort Interrupted' HUP INT TERM

agent_gone() {
    agent_pids="$(pidof c300x-agent-native 2>/dev/null)"
    [ -z "$agent_pids" ]
}

# By the process name, not a possibly stale PID file. The agent finishes what
# it writes first.
stop_agent() {
    agent_gone && return 0
    AGENT_STOPPED=1
    killall c300x-agent-native >/dev/null 2>&1
    for attempt in 1 2 3 4 5 6 7 8 9 10; do
        agent_gone && return 0
        sleep 1
    done
    agent_gone
}

# Legacy MQTT off took the execute bits of fquinto's bridge, and his watchdog
# can start it only with them. Like the agent's "on": the recorded mode when
# it belongs to the file, else its read bits as execute bits; only a regular
# file, never through a link, and nothing to do without the record.
restore_legacy_bridge() {
    [ -f "$LEGACY_BRIDGE_MODE" ] && [ -f "$LEGACY_BRIDGE" ] && [ ! -L "$LEGACY_BRIDGE" ] || return 0
    bridge_mode="$(stat -c %a "$LEGACY_BRIDGE")" || return 1
    case "$bridge_mode" in ''|*[!0-7]*) return 1 ;; esac
    bridge_mode=$((0$bridge_mode))
    [ $((bridge_mode & 0111)) = 0 ] || return 0
    bridge_record=""
    read -r bridge_record < "$LEGACY_BRIDGE_MODE" || [ -n "$bridge_record" ] || bridge_record=""
    case "$bridge_record" in
        [0-7][0-7][0-7]|[0-7][0-7][0-7][0-7]) bridge_record=$((0$bridge_record)) ;;
        *) bridge_record=0 ;;
    esac
    if [ $((bridge_record & 0111)) = 0 ] || [ $((bridge_record & ~0111)) != "$bridge_mode" ]; then
        bridge_record=$((bridge_mode | ((bridge_mode & 0444) >> 2)))
    fi
    root_writable && chmod "$(printf '%04o' "$bridge_record")" "$LEGACY_BRIDGE"
}

"$SSH_INIT" start >/dev/null 2>&1 || true
stop_agent || abort 'The agent does not end'
# Originals of an agent before 4.0.0 that are not back in their place yet.
if [ -e "$BACKUP_ROOT/original" ] || [ -e "$BACKUP_ROOT/c100x-display" ]; then
    abort 'Original files of an earlier version are not back in place; reboot the station and try again'
fi
"$AGENT_DIR/c300x-agent-native" --remove-smartphone-route >/dev/null \
    || abort 'Smartphone calls still go to Home Assistant'
restore_legacy_bridge || abort 'The legacy MQTT bridge did not get its execute bits back'
root_writable || abort 'The root file system cannot be written'
rm -f "$INIT_LINK" 2>/dev/null
if [ -e "$INIT_LINK" ] || [ -L "$INIT_LINK" ]; then
    abort 'The start link cannot be removed'
fi
# Without its start link the agent never runs again: whatever fails from here
# on leaves files behind, but the station starts as delivered.
trap '' HUP INT TERM
result=0
rm -f "$INIT_SCRIPT" || result=1
root_readonly || result=1
rm -rf "$AGENT_DIR" "$BACKUP_ROOT" || result=1
[ "$result" = 0 ] || printf 'Some files of the agent could not be deleted\n' >&2
"$REBOOT" >/dev/null 2>&1 &
exit "$result"
