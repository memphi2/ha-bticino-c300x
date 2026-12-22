#!/bin/sh
# The display pages of the Classe 100X. Its display program cannot be
# restarted, so the pages are built here and the agent's overlay lays them over
# with the next boot, on trial: that boot confirms them or they go again.
set -eu
ACTION=${1:-status}
AGENT_BIN=${C300X_AGENT_DIR:-/home/bticino/cfg/extra/c300x-native-agent}/c300x-agent-native
# The agent's pages: the overlay adds no other file to the display.
OWN=${C300X_QML_SOURCE_DIR:-${C300X_AGENT_DIR:-/home/bticino/cfg/extra/c300x-native-agent}/qml}
GUI=${C100X_GUI_DIR:-/home/bticino/bin/gui/skins/default}
BIN=${C100X_GUI_BIN:-/home/bticino/bin/gui/BtClass100}
WRAPPER=${C100X_GUI_WRAPPER:-/home/bticino/bin/BtClass100_qws}
WORK=

fail() { printf '%s\n' "c100x_display: $1" >&2; exit 1; }
# The agent's UI listener (listen.uiPort), handed down by the agent.
ui_port() {
    case "${C300X_QML_UI_PORT:-}" in ""|0*|*[!0-9]*) fail 'UI port unknown' ;; esac
    [ "${#C300X_QML_UI_PORT}" -le 5 ] && [ "$C300X_QML_UI_PORT" -le 65535 ] || fail 'UI port unknown'
    printf '%s\n' "$C300X_QML_UI_PORT"
}
overlay() { "$AGENT_BIN" --overlay "$@"; }
identity() { [ "$(sha256sum "$1" 2>/dev/null | awk '{print $1}')" = "$2" ]; }
# The generation a main.qml loads its pages from; nothing for the original.
generation_of() {
    awk '/^        source: "\.c100x-[0-9a-f]+\/C100XBridge.qml"$/ {
        sub(/^        source: "\.c100x-/, ""); sub(/\/C100XBridge.qml"$/, ""); print
    }'
}

# Only the pages of the generations named stay in the agent's folder.
keep_pages() {
    for folder in "$OWN"/.c100x-*; do
        [ -d "$folder" ] || continue
        case " $* " in
            *" ${folder##*/.c100x-} "*) ;;
            *) rm -rf "$folder" ;;
        esac
    done
}

read_state() {
    ACTIVE=$(generation_of 2>/dev/null < "$GUI/main.qml") || fail 'display pages unreadable'
    KEPT=$(overlay read "$GUI" main.qml 2>/dev/null | generation_of)
    TRIAL=$(overlay trial) || fail 'trial unreadable'
    RESULT=${TRIAL#* }
    TRIAL=${TRIAL%% *}
}

status_json() {
    switched=false
    confirmed=false
    reboot_due=false
    phase=$TRIAL
    generation=$KEPT
    if [ "$TRIAL" = none ]; then
        phase=stock
        if [ -n "$KEPT" ] && [ "$ACTIVE" = "$KEPT" ]; then
            phase=installed
            confirmed=true
        elif [ -n "$ACTIVE" ]; then
            # The running display keeps its pages until the station restarts.
            reboot_due=true
        fi
        [ "$phase" = installed ] || generation=
    elif [ -n "$KEPT" ] && { [ "$TRIAL" = prepared ] || [ "$ACTIVE" = "$KEPT" ]; }; then
        switched=true
    fi
    printf '{"ok":true,"phase":"%s","trial_switched":%s,"confirmed":%s,"reboot_due":%s,"generation":"%s","available":"%s","last_result":"%s"}\n' \
        "$phase" "$switched" "$confirmed" "$reboot_due" "$generation" "${C100X_PAYLOAD_GENERATION:-}" "$RESULT"
}

prepare() {
    [ "$TRIAL" = none ] || fail 'trial pending'
    stock=$(overlay stock "$GUI") || fail 'original pages unreadable'
    identity "$BIN" 84e3f9fa36a4a3abffe39dd46b10b47074c6144287a2cd0f63bcce622770c3dc || fail 'unsupported GUI binary'
    identity "$WRAPPER" ad6d23db69795afb712751b3d92afbca3356d524b40bdb441de096b3d12c3612 || fail 'unsupported GUI wrapper'
    identity "$stock/EventManager.qml" 3ca4b5e8c27c8c8b283d533106091072e25632bb090d414ee4c1d93f3a06b181 || fail 'unsupported event manager'
    identity "$stock/main.qml" ff1740e9742951f5cda2225d605eae06141f43ee26d900ca21d7fdf14960e6fb || fail 'unsupported main page'
    identity "$stock/MainPage.qml" ba3edae9b9e670dad86894f93747f510f07c2389f498697e5d20dd95b4cb8e80 || fail 'unsupported menu page'
    release=.c100x-$C100X_PAYLOAD_GENERATION
    port=$(ui_port)
    WORK=$(mktemp -d "${TMPDIR:-/tmp}/c100x-display.XXXXXX") || fail 'work directory unavailable'
    mkdir "$WORK/pages"
    cp -r "$C100X_SOURCE_DIR" "$WORK/pages/$release"
    rm -rf "$WORK/pages/$release/hooks" "$WORK/pages/$release/SHA256SUMS"
    keep_pages "$KEPT" "$C100X_PAYLOAD_GENERATION"
    # A generation's name is the hash of its pages: one there is complete.
    if [ ! -d "$OWN/$release" ]; then
        rm -rf "$OWN/$release.new"
        mkdir -p "$OWN" && cp -r "$WORK/pages/$release" "$OWN/$release.new" \
            && mv "$OWN/$release.new" "$OWN/$release" || fail 'pages not kept'
    fi
    # The lines of the pages checked above that the hooks go to.
    for page in main:main.qml:14:608 menu:MainPage.qml:7:98; do
        mode=${page%%:*}; lines=${page#*:}; name=${lines%%:*}; lines=${lines#*:}
        awk -v mode="$mode" -v hooks="$C100X_SOURCE_DIR/hooks" -v release="$release" -v port="$port" \
            -v hooks_at="${lines%%:*}" -v step_at="${lines#*:}" -f "$C100X_HOOKS_AWK" \
            "$stock/$name" > "$WORK/pages/$name" || fail 'page not built'
    done
    overlay next-tree "$GUI" "$WORK/pages" || fail 'pages not kept'
}

# The display answers a question of the agent by opening a new request; only
# the agent's loopback listener is asked, never through a proxy.
ask_display() {
    unset http_proxy https_proxy all_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY
    port=$(ui_port) || return 1
    url=http://127.0.0.1:$port/ui/c100x/presence
    token=$(wget -q -Y off -T 2 -O - --header='X-C100X-GUI: presence-v1' "$url/probe?generation=$KEPT" \
        | "$AGENT_BIN" --c100x-gui-response challenge - -) || return 1
    # The agent takes the answer for two seconds only.
    for attempt in 1 2 3 4; do
        if wget -q -Y off -T 2 -O - --header='X-C100X-GUI: presence-v1' "$url/status?generation=$KEPT&probe=$token" \
            | "$AGENT_BIN" --c100x-gui-response ready "$KEPT" "$token"; then
            return 0
        fi
        sleep 0.25
    done
    return 1
}

trap '[ -z "$WORK" ] || rm -rf "$WORK"' EXIT
trap 'exit 1' HUP INT TERM
read_state
case "$ACTION" in
    status) status_json; exit 0 ;;
    prepare) prepare ;;
    boot-confirm)
        [ "$TRIAL" = trial ] && [ "$ACTIVE" = "$KEPT" ] || fail 'not the trial boot'
        ask_display || fail 'readiness not confirmed; trial retained'
        overlay trial-confirm || fail 'trial not confirmed'
        keep_pages "$KEPT"
        ;;
    recover)
        [ "$TRIAL" = none ] || overlay trial-withdraw || fail 'trial not withdrawn'
        keep_pages "$(overlay read "$GUI" main.qml 2>/dev/null | generation_of)"
        ;;
    restore)
        overlay trial-forget "$GUI" || fail 'pages not removed'
        keep_pages
        ;;
    *) fail 'unsupported action' ;;
esac
printf '{"ok":true}\n'
