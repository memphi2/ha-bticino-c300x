#!/bin/sh
set -eu

ACTION="${1:-status}"
GUI_DIR="${C300X_QML_GUI_DIR:-/home/bticino/bin/gui/skins/default}"
SOURCE_DIR="${C300X_QML_SOURCE_DIR:-${C300X_AGENT_DIR:-/home/bticino/cfg/extra/c300x-native-agent}/qml}"
RELOAD_GUI="${C300X_QML_RELOAD_GUI:-1}"
GUI_ROOT="${C300X_QML_GUI_ROOT:-/home/bticino}"
GUI_WRAPPER="${C300X_QML_GUI_WRAPPER:-/home/bticino/bin/BtClass_qws}"
GUI_RELOAD_DELAY_SECONDS="${C300X_QML_GUI_RELOAD_DELAY_SECONDS:-2}"
GUI_STOP_SECONDS="${C300X_QML_GUI_STOP_SECONDS:-10}"
PROC_DIR="${C300X_QML_PROC_DIR:-/proc}"
# The start script laid over the station's own restarts the display in place
# when the flag is set, under the PID it noted, so that no ended start script
# is left behind as a zombie.
GUI_LOOP_DIR="${C300X_QML_GUI_LOOP_DIR:-${TMPDIR:-/tmp}}"
GUI_LOOP_PID="$GUI_LOOP_DIR/c300x-gui-loop"
GUI_AGAIN="$GUI_LOOP_DIR/c300x-gui-again"
AGENT_BIN="${C300X_QML_AGENT_BIN:-${C300X_AGENT_DIR:-/home/bticino/cfg/extra/c300x-native-agent}/c300x-agent-native}"
# Firmware 1.7.x and 2.0.x: the start script of the Display patch preloads this
# library into the display program; it sets Qt's swipe threshold to 16 pixels.
TOUCH_LIB="${C300X_AGENT_DIR:-/home/bticino/cfg/extra/c300x-native-agent}/c300x-swipe-threshold.so"
# device-profile-begin
# The agent reads the station's model file and display markers: "<model>
# <ok|unread|mismatch> <display>". Without its answer nothing is written.
read -r DEVICE_MODEL DEVICE_MODEL_CHECK DEVICE_DISPLAY <<EOF || true
$("$AGENT_BIN" --device-profile 2>/dev/null || true)
EOF
case "$DEVICE_MODEL_CHECK" in ok|unread|mismatch) ;; *) DEVICE_MODEL_CHECK=mismatch ;; esac
case "$DEVICE_DISPLAY" in qt4_ondisk|qt5_rcc|qt5_ondisk) ;; *) DEVICE_DISPLAY=qt4_ondisk DEVICE_MODEL_CHECK=mismatch ;; esac
# device-profile-end
# 1: stock layout, 0: side by side, unset: keep the layout on the device.
HOME_BUTTONS_REQUEST="${C300X_QML_DYNAMIC_HOME_PAGE:-}"
STAGING_DIR="${C300X_QML_STAGING_DIR:-${TMPDIR:-/tmp}/c300x-qml-patch.$$}"
WRITE_NOTE="${TMPDIR:-/tmp}/c300x-display-write"
CORE_PATCH_FILES="C300XRingerControl.qml js/c300x_ringer.js EventManager.qml"
MEDIA_USER_LABEL_FILES="Components/Settings/CallBlockPopup.qml"
# The display files this integration adds; every list of them derives from here.
GENERATED_FEATURE_FILES="C300XSettings.qml js/c300x_maintenance.js Alarm.qml HomeAssistant.qml C300XEnergy.qml C300XEnergyConsumers.qml js/c300x_energy_consumers.js C300XPageNavigation.qml C300XAgenda.qml C300XLeaveHome.qml C300XChecks.qml C300XSituations.qml C300XOptionalPages.qml C300XDetailControl.qml C300XEnergyReadout.qml C300XEnergySums.qml C300XAlerts.qml js/c300x_alerts.js js/c300x_energy.js js/c300x_ha.js js/c300x_i18n.js js/c300x_memos.js C300XRenderer.qml"
SHARED_FEATURE_FILES="C300XSettings.qml js/c300x_maintenance.js C300XAlerts.qml js/c300x_alerts.js js/c300x_ha.js js/c300x_i18n.js js/c300x_memos.js"
FEATURE_PATCH_FILES="Settings.qml MainApp.qml HomePage.qml MemoPage.qml Components/Settings/GeneralsChoice.qml $GENERATED_FEATURE_FILES"
MANAGED_FILES="$FEATURE_PATCH_FILES $CORE_PATCH_FILES $MEDIA_USER_LABEL_FILES"
QT5_VENDOR_FILES="EventManager.qml HomePage.qml MainApp.qml MemoPage.qml Settings.qml Components/Settings/GeneralsChoice.qml Components/Settings/CallBlockPopup.qml"
# Firmware 3.0.x has a Qt 5 display whose files are resources inside BtClass.
# The patch then works on a copy in RAM; the changed files reach the display as
# a resource file in RAM that c300x-qrc-overlay.so, preloaded by the start
# script, registers ahead of the program's own. The agent keeps only the
# changes and makes that file again at each start (--display-qt5 keep). A
# C100X has the Qt 5 library too, but another display program and no such
# overlay.
QT5_DISPLAY=0
# The station's own display files, also while a patch is laid over them.
find_stock_pages() {
    STOCK_DIR="$("$AGENT_BIN" --overlay stock "$GUI_DIR" 2>/dev/null || true)"
}
if [ "$DEVICE_DISPLAY" = "qt5_rcc" ]; then
    QT5_DISPLAY=1
    QT5_AGENT_DIR="${C300X_AGENT_DIR:-/home/bticino/cfg/extra/c300x-native-agent}"
    QT5_ROOT="${C300X_QML_QT5_ROOT:-${C300X_OVERLAY_RUN:-/var/volatile/c300x-overlay}/display-qt5}"
    QT5_RCC="${C300X_QML_QT5_RCC:-$QT5_ROOT/pages.rcc}"
    QT5_OVERLAY_LIB="${C300X_QML_QT5_OVERLAY_LIB:-$QT5_AGENT_DIR/c300x-qrc-overlay.so}"
    QT5_LOG="${C300X_QML_QT5_LOG:-/tmp/c300x-display-qt5.log}"
    QT5_BOOT_ID="${C300X_QML_BOOT_ID:-/proc/sys/kernel/random/boot_id}"
    # eglfs/Vivante gets 5 s to release the framebuffer of the display that ended.
    GUI_RELOAD_DELAY_SECONDS="${C300X_QML_GUI_RELOAD_DELAY_SECONDS:-5}"
    QT5_UPTIME="${C300X_QML_UPTIME:-/proc/uptime}"
    # A running display keeps a file of its own fresh, which the station
    # checks about every 60 s. The file of the display before stays until
    # that check, so a new display may write first 60 to 75 s after its start:
    # one that wrote none within 90 s is not starting.
    QT5_START_SECONDS="${C300X_QML_QT5_START_SECONDS:-90}"
    QT5_STABLE_SECONDS="${C300X_QML_QT5_STABLE_SECONDS:-8}"
    QT5_ALIVE_FILE="${C300X_QML_GUI_ALIVE_FILE:-/var/tmp/bticino/bt_wd/BtClass_qws}"
    # The Qt 5 restart: one worker in a session of its own serves the requests.
    GUI_RUN_DIR="${C300X_QML_GUI_RUN_DIR:-${TMPDIR:-/tmp}/c300x-gui-restart}"
    GUI_BUDGET_SECONDS="${C300X_QML_GUI_BUDGET_SECONDS:-24}"
    GUI_FLOCK="${C300X_QML_GUI_FLOCK:-flock}"
    GUI_SHELL="${C300X_QML_SHELL:-sh}"
    GUI_WRAPPER_NAME="${GUI_WRAPPER##*/}"
    GUI_REQUESTS=0
    SCRIPT_STARTED="$(date +%s)"
    QT5_UNSUPPORTED="$QT5_ROOT/unsupported"
    GUI_DIR="${C300X_QML_GUI_DIR:-$QT5_ROOT/skins/default}"
    STOCK_DIR="$QT5_ROOT/stock"
    QT5_VENDOR_DIR="$QT5_ROOT/vendor"
else
    find_stock_pages
fi

json_status() {
    changed_files="${1:-}"
    state=original
    patched=false
    core_state=original
    core_patched=false
    media_user_label_state=original
    media_user_label_patched=false
    gui_running=false
    DISPLAY_MODE="$(installed_display_mode)"
    mode_json=null
    if full_patch_present; then
        mode_json="\"$DISPLAY_MODE\""
        state=patched
        patched=true
    elif partial_patch_present; then
        state=partial
        patched=null
    fi
    if core_patch_present; then
        core_state=patched
        core_patched=true
    elif core_partial_patch_present; then
        core_state=partial
        core_patched=null
    fi
    if media_user_label_present; then
        media_user_label_state=patched
        media_user_label_patched=true
    elif media_user_label_partial_present; then
        media_user_label_state=partial
        media_user_label_patched=null
    fi
    if command -v pidof >/dev/null 2>&1 && pidof BtClass >/dev/null 2>&1; then
        gui_running=true
    fi
    qt5_fields=
    if [ "$QT5_DISPLAY" = "1" ]; then
        # A request nobody serves (its worker died, or no requester waits any
        # more) is taken up by the next status read.
        gui_restart=idle
        if [ -d "$GUI_RUN_DIR/requests" ] && gui_requests_waiting; then
            gui_spawn_worker
            gui_restart=pending
        elif [ -e "$GUI_RUN_DIR/lock" ] && command -v "$GUI_FLOCK" >/dev/null 2>&1 \
            && ! "$GUI_FLOCK" -n "$GUI_RUN_DIR/lock" true 2>/dev/null; then
            gui_restart=pending
        fi
        qt5_overlay="$(qt5_overlay_state)"
        # Left over from a run cut short: the next restore takes it away.
        if [ "$qt5_overlay" != "off" ] && [ "$state$core_state$media_user_label_state" = "originaloriginaloriginal" ]; then
            state=partial
            patched=null
        fi
        # pending: a display restart is still queued or running; its outcome
        # (gui_running, qt5_overlay) shows in a status read after it.
        qt5_fields=",\"qt5_overlay\":\"$qt5_overlay\",\"gui_restart\":\"$gui_restart\""
        # This run filed a display restart: Home Assistant needs no extra one.
        if [ "${GUI_RESTART_FILED:-0}" = "1" ]; then
            qt5_fields="$qt5_fields,\"gui_restarted\":true"
        fi
        if [ -s "$QT5_UNSUPPORTED" ]; then
            qt5_fields="$qt5_fields,\"qt5_unsupported\":\"$(tr -cd 'a-z0-9_' < "$QT5_UNSUPPORTED" | head -c 48)\""
        fi
    fi
    # The pages work with any start script; one the patch does not know stays
    # the station's, without the restart in place and the swipe threshold.
    start_script_field=
    if [ "$QT5_DISPLAY" != "1" ] && [ "$state$core_state" != "originaloriginal" ] \
        && [ -f "$(qt5_stock_wrapper)" ] && ! page_positions "$(qt5_stock_wrapper)" BtClass_qws >/dev/null; then
        start_script_field=',"start_script":"unknown"'
    fi
    home_buttons="$(installed_home_buttons)"
    if [ "$QT5_DISPLAY" = "1" ] && [ "$qt5_overlay" != "active" ]; then
        home_buttons=null
        mode_json=null
    fi
    changed_field=
    if [ -n "$changed_files" ]; then
        changed_field=",\"changed_files\":$changed_files"
    fi
    if [ "$core_patched" = true ]; then
        for policy in true false; do
            if file_contains "$GUI_DIR/EventManager.qml" "property bool c300xStarSuppressed: $policy"; then
                changed_field="$changed_field,\"star_suppressed\":$policy"
            fi
        done
    fi
    printf '{"ok":true,"available":true,"state":"%s","patched":%s,"core_state":"%s","core_patched":%s,"media_user_label_state":"%s","media_user_label_patched":%s,"gui_running":%s,"display_mode":%s,"home_buttons":%s%s%s%s}\n' "$state" "$patched" "$core_state" "$core_patched" "$media_user_label_state" "$media_user_label_patched" "$gui_running" "$mode_json" "$home_buttons" "$changed_field" "$qt5_fields" "$start_script_field"
}

installed_home_buttons() {
    if file_contains "$GUI_DIR/HomePage.qml" 'id: displayBridgeButtonRow'; then
        printf '"side_by_side"\n'
    elif file_contains "$GUI_DIR/HomePage.qml" '+ (page.alarmButtonVisible ? 1 : 0) + (page.haButtonVisible ? 1 : 0) + 2'; then
        printf '"stock"\n'
    else
        printf 'null\n'
    fi
}

json_reload_failed() {
    gui_running=false
    if command -v pidof >/dev/null 2>&1 && pidof BtClass >/dev/null 2>&1; then
        gui_running=true
    fi
    printf '{"ok":false,"available":true,"state":"reload_failed","patched":null,"core_state":"unknown","core_patched":null,"gui_running":%s}\n' "$gui_running"
}

file_contains() {
    file="$1"
    text="$2"
    [ -f "$file" ] && grep -F -q "$text" "$file"
}

# Keep the mode with the pages themselves, so rollback and boot restore it too.
installed_display_mode() {
    for mode in app renderer; do
        if file_contains "$GUI_DIR/MainApp.qml" "property string c300xDisplayMode: \"$mode\""; then
            echo "$mode"
            return
        fi
    done
    echo qml
}

profile_needs_file() {
    case "$1" in
        C300XRenderer.qml) [ "$DISPLAY_MODE" = renderer ] ;;
        *)
            case " $SHARED_FEATURE_FILES " in
                *" $1 "*) return 0 ;;
                *) [ "$DISPLAY_MODE" = qml ] ;;
            esac ;;
    esac
}

profile_present() {
    for profile_file in $GENERATED_FEATURE_FILES; do
        if profile_needs_file "$profile_file"; then
            [ -s "$GUI_DIR/$profile_file" ] || return 1
        else
            [ ! -e "$GUI_DIR/$profile_file" ] || return 1
        fi
    done
    if [ "$DISPLAY_MODE" = qml ]; then
        file_contains "$GUI_DIR/MainApp.qml" 'sourceUrl: "Alarm.qml"' \
            && file_contains "$GUI_DIR/MainApp.qml" 'alarmPage,' \
            && file_contains "$GUI_DIR/MainApp.qml" 'sourceUrl: "HomeAssistant.qml"' \
            && file_contains "$GUI_DIR/MainApp.qml" 'haPage,' \
            && file_contains "$GUI_DIR/Alarm.qml" 'headerLabel: uiText("alarm")' \
            && file_contains "$GUI_DIR/HomeAssistant.qml" 'Api.dashboard'
        return
    fi
    ! file_contains "$GUI_DIR/MainApp.qml" 'alarmPage' \
        && ! file_contains "$GUI_DIR/HomePage.qml" 'alarmPage' || return 1
    if [ "$DISPLAY_MODE" = app ]; then
        ! file_contains "$GUI_DIR/MainApp.qml" 'haPage' \
            && ! file_contains "$GUI_DIR/HomePage.qml" 'haPage' \
            && file_contains "$GUI_DIR/HomePage.qml" 'c300xPanel.open(false, true)'
    else
        file_contains "$GUI_DIR/HomePage.qml" 'c300xDisplayPreferences.rendererAlarm = true' \
            && file_contains "$GUI_DIR/HomePage.qml" 'c300xDisplayPreferences.rendererAlarm = false' \
            && file_contains "$GUI_DIR/MainApp.qml" 'sourceUrl: "C300XRenderer.qml"' \
            && file_contains "$GUI_DIR/MainApp.qml" 'haPage,'
    fi
}

full_patch_present() {
    profile_present \
        && file_contains "$GUI_DIR/MainApp.qml" 'id: c300xDisplayPreferences' \
        && file_contains "$GUI_DIR/MainApp.qml" 'property string bridgeProblem' \
        && file_contains "$GUI_DIR/Settings.qml" 'c300xIntegrationButton.checked = true' \
        && feature_port="$(station_ui_port)" \
        && file_contains "$GUI_DIR/MainApp.qml" "property string uiBaseUrl: \"http://127.0.0.1:$feature_port\"" \
        && file_contains "$GUI_DIR/MainApp.qml" 'id: c300xAlerts' \
        && file_contains "$GUI_DIR/EventManager.qml" 'function c300xPreemptAlert()' \
        && file_contains "$GUI_DIR/Settings.qml" 'sourceUrl: "C300XSettings.qml"' \
        && file_contains "$GUI_DIR/Settings.qml" 'c300xSettings.item.clearConfirmation()' \
        && ! general_settings_partial_present \
        && home_page_feature_patch_present \
        && file_contains "$GUI_DIR/HomePage.qml" 'MemoSync.syncHomeNotifications(page, function(ok) {' \
        && file_contains "$GUI_DIR/HomePage.qml" 'property alias eventRetryTimer: memoRetryTimer' \
        && file_contains "$GUI_DIR/HomePage.qml" 'objectName: "alarmButton"' \
        && file_contains "$GUI_DIR/HomePage.qml" 'objectName: "haButton"' \
        && file_contains "$GUI_DIR/HomePage.qml" 'images/call/icon_call-home.svg' \
        && file_contains "$GUI_DIR/MemoPage.qml" 'MemoSync.syncMemoModel' \
        && file_contains "$GUI_DIR/js/c300x_ha.js" 'function homeButtons' \
        && file_contains "$GUI_DIR/js/c300x_ha.js" 'function loadDisplayPreferences' \
        && file_contains "$GUI_DIR/js/c300x_i18n.js" 'function weather' \
        && file_contains "$GUI_DIR/js/c300x_memos.js" 'function syncHomeNotifications' \
        && file_contains "$GUI_DIR/js/c300x_memos.js" 'function syncMemoModel'
}

partial_patch_present() {
    file_contains "$GUI_DIR/MainApp.qml" 'sourceUrl: "Alarm.qml"' \
        || file_contains "$GUI_DIR/MainApp.qml" 'id: c300xDisplayPreferences' \
        || file_contains "$GUI_DIR/MainApp.qml" 'sourceUrl: "HomeAssistant.qml"' \
        || file_contains "$GUI_DIR/MainApp.qml" 'sourceUrl: "C300XRenderer.qml"' \
        || file_contains "$GUI_DIR/HomePage.qml" 'id: homeAssistantButtonRow' \
        || file_contains "$GUI_DIR/HomePage.qml" 'function displayBridgeButtonCount()' \
        || file_contains "$GUI_DIR/HomePage.qml" 'id: displayBridgeButtonRow' \
        || file_contains "$GUI_DIR/HomePage.qml" 'property bool alarmButtonVisible' \
        || file_contains "$GUI_DIR/MemoPage.qml" 'MemoSync.syncMemoModel' \
        || file_contains "$GUI_DIR/Settings.qml" c300xSettings \
        || general_settings_partial_present \
        || generated_feature_file_present
}

generated_feature_file_present() {
    for present_rel in $GENERATED_FEATURE_FILES; do
        if [ -f "$GUI_DIR/$present_rel" ]; then
            return 0
        fi
    done
    return 1
}

general_settings_partial_present() {
    file_contains "$GUI_DIR/Components/Settings/GeneralsChoice.qml" 'c300xDisplayPreferences' \
        || file_contains "$GUI_DIR/Components/Settings/GeneralsChoice.qml" 'c300xFeedbackSetting'
}

home_page_feature_patch_present() {
    file_contains "$GUI_DIR/HomePage.qml" 'page.startMessageNotificationWatch()' || return 1
    file_contains "$GUI_DIR/HomePage.qml" 'id: buttonRetryTimer' || return 1
    file_contains "$GUI_DIR/HomePage.qml" 'if (registrationPossible) page.buttonRetries = 0' || return 1
    file_contains "$GUI_DIR/HomePage.qml" 'id: c300xBridgeHint' || return 1
    [ "$DISPLAY_MODE" = renderer ] || file_contains "$GUI_DIR/HomePage.qml" 'id: c300xPanel' || return 1
    file_contains "$GUI_DIR/HomePage.qml" 'id: displayBridgeButtonRow' \
        || (
            file_contains "$GUI_DIR/HomePage.qml" 'HAConfig.homeButtons' \
            && file_contains "$GUI_DIR/HomePage.qml" '+ (page.alarmButtonVisible ? 1 : 0) + (page.haButtonVisible ? 1 : 0) + 2'
        )
}

# The event page laid over is the one the patch makes from the original now,
# with the star setting it has, and the ringer files are the agent's.
core_patch_present() {
    file_contains "$GUI_DIR/EventManager.qml" 'function c300xNotifyMediaClosed()' \
        && [ -n "$STOCK_DIR" ] \
        && render_event_manager 2>/dev/null | cmp -s - "$GUI_DIR/EventManager.qml" \
        && cmp -s "$SOURCE_DIR/C300XRingerControl.qml" "$GUI_DIR/C300XRingerControl.qml" \
        && cmp -s "$SOURCE_DIR/js/c300x_ringer.js" "$GUI_DIR/js/c300x_ringer.js"
}

core_partial_patch_present() {
    file_contains "$GUI_DIR/EventManager.qml" 'function c300xNotifyMediaClosed()' \
        || file_contains "$GUI_DIR/EventManager.qml" '/ui/media-closed' \
        || file_contains "$GUI_DIR/EventManager.qml" 'c300xNotifyMediaClosed()' \
        || file_contains "$GUI_DIR/EventManager.qml" 'C300XRingerControl {' \
        || [ -f "$GUI_DIR/C300XRingerControl.qml" ] \
        || [ -f "$GUI_DIR/js/c300x_ringer.js" ]
}

media_user_label_present() {
    file_contains "$GUI_DIR/Components/Settings/CallBlockPopup.qml" 'Forward calls to Home Assistant' \
        && file_contains "$GUI_DIR/Components/Settings/CallBlockPopup.qml" 'Calls forwarded to Home Assistant' \
        && media_user_label_current
}

media_user_label_current() {
    render_call_block_popup "$STOCK_DIR/Components/Settings/CallBlockPopup.qml" 2>/dev/null \
        | cmp -s - "$GUI_DIR/Components/Settings/CallBlockPopup.qml"
}

media_user_label_partial_present() {
    file_contains "$GUI_DIR/Components/Settings/CallBlockPopup.qml" 'Forward calls to Home Assistant' \
        || file_contains "$GUI_DIR/Components/Settings/CallBlockPopup.qml" 'Calls forwarded to Home Assistant'
}

# A zombie has ended; the process that started the first start script may
# never reap it.
gui_pids_alive() {
    for gui_pid in $1; do
        kill -0 "$gui_pid" 2>/dev/null || continue
        gui_state="$(sed -n 's/^.*) \(.\).*$/\1/p' "$PROC_DIR/$gui_pid/stat" 2>/dev/null || true)"
        [ "$gui_state" = "Z" ] || return 0
    done
    return 1
}

gui_wait_gone() {
    gui_waited=0
    while gui_pids_alive "$1"; do
        if [ "$gui_waited" -ge "$2" ]; then
            return 1
        fi
        sleep 1
        gui_waited=$((gui_waited + 1))
    done
}

gui_pids() {
    if [ "$1" = BtClass ]; then
        pidof BtClass 2>/dev/null || true
    else
        # A start script runs as "sh <script>": only pidof -x names it.
        pidof -x "$1" 2>/dev/null || pidof "$1" 2>/dev/null || true
    fi
}

gui_phase() {
    printf '%s\n' "$1" > "$GUI_RUN_DIR/phase" 2>/dev/null || true
}

# Every start script process and display program ends before anything starts:
# a start script that does not end gets SIGKILL, so no trap of it runs later.
gui_stop() {
    rm -f "$GUI_AGAIN"
    # A start script that restarts in place stays and waits for the start.
    if gui_loop_running; then
        printf 'wait\n' > "$GUI_AGAIN" || return 1
        gui_old="$(gui_pids BtClass)"
        killall BtClass >/dev/null 2>&1 || true
        gui_wait_gone "$gui_old" "$GUI_STOP_SECONDS" && return 0
        for gui_pid in $gui_old; do
            kill -KILL "$gui_pid" >/dev/null 2>&1 || true
        done
        gui_wait_gone "$gui_old" 3
        return
    fi
    gui_old="$(gui_pids "$GUI_WRAPPER_NAME") $(gui_pids BtClass)"
    killall "$GUI_WRAPPER_NAME" >/dev/null 2>&1 || true
    killall BtClass >/dev/null 2>&1 || true
    if gui_wait_gone "$gui_old" "$GUI_STOP_SECONDS"; then
        return 0
    fi
    for gui_pid in $gui_old; do
        kill -KILL "$gui_pid" >/dev/null 2>&1 || true
    done
    gui_wait_gone "$gui_old" 3
}

gui_settle() {
    : > "$GUI_RUN_DIR/started"
    gui_phase settle
    # At least one second: the watchdog file of the new program is then newer.
    if [ "$GUI_RELOAD_DELAY_SECONDS" -ge 1 ]; then
        sleep "$GUI_RELOAD_DELAY_SECONDS"
    else
        sleep 1
    fi
}

gui_start() {
    gui_phase start
    [ -f "$1" ] || return 1
    # It starts the start script laid over now; a set mark makes that the shipped display.
    # Held until the display program runs: the start script has read the mark then.
    if [ "$(cat "$GUI_AGAIN" 2>/dev/null)" = wait ] && gui_loop_running; then
        printf 'go\n' > "$GUI_AGAIN"
        for gui_wait in 1 2 3 4 5; do
            [ -z "$(gui_pids BtClass)" ] || return 0
            sleep 1
        done
        return
    fi
    rm -f "$GUI_AGAIN"
    gui_session=
    if command -v setsid >/dev/null 2>&1; then
        gui_session=setsid
    fi
    gui_shell=/bin/sh
    if [ -x "$1" ]; then
        gui_shell=
    fi
    (
        cd "$GUI_ROOT" || exit 1
        exec 9>&- 8>&-
        $gui_session $gui_shell "$1" </dev/null >/tmp/BtClass_qws.agent.log 2>&1 &
    )
}

# gui_result: ready (the display program wrote its watchdog file after the
# start and the same program kept running QT5_STABLE_SECONDS after that),
# overlay_failed (the start script marked the overlay and went on as shipped)
# or failed (no start script and no display program left, or no watchdog
# write within QT5_START_SECONDS).
gui_verify() {
    gui_phase verify
    # The mark as it was when the start script started: one written by a
    # start that crashed before the first look here is still its failure.
    gui_had_mark=
    [ "${1:-}" = "again" ] || gui_had_mark="${GUI_MARK_AT_START:-}"
    gui_waited=0
    gui_alive_at=
    gui_seen_pid=
    gui_stamp="$GUI_RUN_DIR/started"
    # Verified again without a new start (the shipped display after a failed
    # overlay): writes of the program before do not count.
    if [ "${1:-}" = "again" ]; then
        gui_stamp="$GUI_RUN_DIR/seen"
        : > "$gui_stamp"
    fi
    while :; do
        # A mark set while a write changes the files is the write's own.
        "$GUI_FLOCK" 8
        if gui_writer_active drop; then
            "$GUI_FLOCK" -u 8
            gui_result=superseded
            return 0
        fi
        gui_marked=0
        if qt5_failed_now; then
            gui_marked=1
        fi
        "$GUI_FLOCK" -u 8
        if [ -z "$gui_had_mark" ]; then
            gui_had_mark="$gui_marked"
        elif [ "$gui_had_mark" = "0" ] && [ "$gui_marked" = "1" ]; then
            gui_result=overlay_failed
            return 0
        fi
        sleep 1
        gui_waited=$((gui_waited + 1))
        gui_running="$(gui_pids BtClass)"
        if [ -z "$gui_running" ]; then
            gui_alive_at=
            if [ -z "$(gui_pids "$GUI_WRAPPER_NAME")" ]; then
                gui_result=failed
                return 0
            fi
        elif [ "$gui_running" != "$gui_seen_pid" ]; then
            # Another program than the one seen before: only its own writes count.
            if [ -n "$gui_seen_pid" ]; then
                gui_stamp="$GUI_RUN_DIR/seen"
                : > "$gui_stamp"
            fi
            gui_seen_pid="$gui_running"
            gui_alive_at=
        fi
        if [ -n "$gui_running" ] && [ -z "$gui_alive_at" ] && [ "$QT5_ALIVE_FILE" -nt "$gui_stamp" ]; then
            gui_alive_at="$gui_waited"
        fi
        if [ -n "$gui_alive_at" ] && [ $((gui_waited - gui_alive_at)) -ge "$QT5_STABLE_SECONDS" ]; then
            gui_result=ready
            return 0
        fi
        if [ -z "$gui_alive_at" ] && [ "$gui_waited" -ge "$QT5_START_SECONDS" ]; then
            gui_result=failed
            return 0
        fi
    done
}

# Start, with the mark dropped or set first, unless a write changes the
# activation files: nothing starts with half of them (returns 2).
gui_start_unless_writing() {
    "$GUI_FLOCK" 8
    if gui_writer_active drop; then
        "$GUI_FLOCK" -u 8
        return 2
    fi
    case "${2:-}" in
        drop_mark) rm -f "$QT5_RCC.failed" ;;
        mark) qt5_mark_failed 2>/dev/null || true ;;
    esac
    GUI_MARK_AT_START=0
    if qt5_failed_now; then
        GUI_MARK_AT_START=1
    fi
    gui_start "$1" || true
    "$GUI_FLOCK" -u 8
}

# 0: a display runs, 1: none could be started, 2: a write changes the
# activation files; its own request restarts the display afterwards.
gui_cycle() {
    gui_phase stop
    gui_stop || return 1
    gui_settle
    if [ -n "$(gui_pids BtClass)" ]; then
        return 0
    fi
    gui_start_unless_writing "$GUI_WRAPPER" || return 2
    gui_verify
    if [ "$gui_result" = "overlay_failed" ] && [ "$1" = "retry" ]; then
        gui_phase stop
        gui_stop || return 1
        gui_settle
        gui_start_unless_writing "$GUI_WRAPPER" drop_mark || return 2
        gui_verify
    fi
    if [ "$gui_result" = "overlay_failed" ]; then
        gui_verify again
    fi
    if [ "$gui_result" = "failed" ] && grep -q 'c300x-qrc-overlay' "$GUI_WRAPPER" 2>/dev/null \
        && qt5_original_wrapper_valid "$(qt5_stock_wrapper)"; then
        gui_phase stop
        gui_stop || return 1
        gui_settle
        gui_start_unless_writing "$(qt5_stock_wrapper)" mark || return 2
        gui_verify
    fi
    [ "$gui_result" = "superseded" ] && return 2
    [ "$gui_result" = "ready" ]
}

gui_worker() {
    set +e
    mkdir -p "$GUI_RUN_DIR/requests" "$GUI_RUN_DIR/serving" "$GUI_RUN_DIR/done"
    exec 9>>"$GUI_RUN_DIR/lock" 8>>"$GUI_RUN_DIR/activation"
    "$GUI_FLOCK" -n 9 || exit 0
    # Requests of a worker that died are served again.
    for gui_request in "$GUI_RUN_DIR"/serving/*; do
        [ -f "$gui_request" ] && mv -f "$gui_request" "$GUI_RUN_DIR/requests/"
    done
    while :; do
        # A write in progress files its own request once its files are in place.
        while :; do
            "$GUI_FLOCK" 8
            gui_writer_active drop
            gui_writer_busy=$?
            "$GUI_FLOCK" -u 8
            [ "$gui_writer_busy" = "0" ] || break
            gui_phase wait
            sleep 1
        done
        gui_mode=
        for gui_request in "$GUI_RUN_DIR"/requests/*; do
            case "$gui_request" in
                *.tmp)
                    # Still being filed, or left by a requester that ended while filing it.
                    gui_owner="${gui_request##*/}"
                    kill -0 "${gui_owner%%.*}" 2>/dev/null || rm -f "$gui_request"
                    continue
                    ;;
            esac
            [ -f "$gui_request" ] || continue
            if [ "$(cat "$gui_request")" = "retry" ]; then
                gui_mode=retry
            elif [ -z "$gui_mode" ]; then
                gui_mode=keep
            fi
            mv -f "$gui_request" "$GUI_RUN_DIR/serving/"
        done
        if [ -z "$gui_mode" ]; then
            gui_phase idle
            # A request filed while the lock was still held is served too:
            # its requester saw a worker and started none.
            "$GUI_FLOCK" -u 9
            gui_requests_waiting && "$GUI_FLOCK" -n 9 && continue
            exit 0
        fi
        gui_answer=0
        gui_cycle "$gui_mode" || gui_answer=$?
        if [ "$gui_answer" = "2" ]; then
            # Served together with the write's request once it is done.
            for gui_request in "$GUI_RUN_DIR"/serving/*; do
                [ -f "$gui_request" ] && mv -f "$gui_request" "$GUI_RUN_DIR/requests/"
            done
            continue
        fi
        for gui_request in "$GUI_RUN_DIR"/serving/*; do
            [ -f "$gui_request" ] || continue
            gui_request="${gui_request##*/}"
            # Only for a requester still waiting; whole or not at all, as it
            # reads the answer as soon as it appears.
            if kill -0 "${gui_request%%.*}" 2>/dev/null; then
                printf '%s\n' "$gui_answer" > "$GUI_RUN_DIR/done/$gui_request.tmp" \
                    && mv -f "$GUI_RUN_DIR/done/$gui_request.tmp" "$GUI_RUN_DIR/done/$gui_request"
            fi
            rm -f "$GUI_RUN_DIR/serving/$gui_request"
        done
        # Answers of requesters that stopped waiting are never read.
        for gui_request in "$GUI_RUN_DIR"/done/*; do
            [ -f "$gui_request" ] || continue
            gui_request="${gui_request##*/}"
            kill -0 "${gui_request%%.*}" 2>/dev/null || rm -f "$GUI_RUN_DIR/done/$gui_request"
        done
    done
}

# A write that changes the activation files notes its PID here while it does;
# the worker then neither starts the display nor reads the quarantine mark,
# which the write sets while files change and settles when it is done.
gui_writing_begin() {
    [ "$QT5_DISPLAY" = "1" ] || return 0
    mkdir -p "$GUI_RUN_DIR" 2>/dev/null || return 0
    if command -v "$GUI_FLOCK" >/dev/null 2>&1; then
        "$GUI_FLOCK" "$GUI_RUN_DIR/activation" sh -c 'printf "%s\n" "$1" > "$2"' sh "$$" "$GUI_RUN_DIR/writing" || true
    else
        printf '%s\n' "$$" > "$GUI_RUN_DIR/writing" 2>/dev/null || true
    fi
}

gui_writing_end() {
    [ "$QT5_DISPLAY" = "1" ] || return 0
    if [ "$(cat "$GUI_RUN_DIR/writing" 2>/dev/null || true)" = "$$" ]; then
        rm -f "$GUI_RUN_DIR/writing"
    fi
    return 0
}

# A note whose PID is gone or is no longer this script (a killed writer, its
# PID reused) is no write; with "drop", called under the activation lock, the
# worker removes it. Only the worker asks, and it never writes: a note with its
# own PID is a killed writer's too.
gui_writer_active() {
    gui_writer="$(cat "$GUI_RUN_DIR/writing" 2>/dev/null || true)"
    [ -n "$gui_writer" ] || return 1
    if [ "$gui_writer" != "$$" ] && script_running "$gui_writer"; then
        return 0
    fi
    if [ "${1:-}" = "drop" ]; then
        rm -f "$GUI_RUN_DIR/writing"
    fi
    return 1
}

gui_requests_waiting() {
    for gui_waiting in "$GUI_RUN_DIR"/requests/* "$GUI_RUN_DIR"/serving/*; do
        case "$gui_waiting" in
            *.tmp) continue ;;
        esac
        [ -f "$gui_waiting" ] && return 0
    done
    return 1
}

gui_spawn_worker() {
    if "$GUI_FLOCK" -n "$GUI_RUN_DIR/lock" true 2>/dev/null; then
        gui_session=
        if command -v setsid >/dev/null 2>&1; then
            gui_session=setsid
        fi
        (
            exec 9>&-
            $gui_session $GUI_SHELL "$0" gui-worker </dev/null >/dev/null 2>&1 &
        )
    fi
}

# 0: a display program runs, 1: none could be started, 2: still restarting
# when the wait ended (not a failure; the worker finishes the restart).
gui_restart() {
    # Without the lock no worker can run: fail now instead of waiting for nobody.
    if ! command -v "$GUI_FLOCK" >/dev/null 2>&1; then
        printf 'The display restart needs flock, which is missing on this station\n' >&2
        return 1
    fi
    mkdir -p "$GUI_RUN_DIR/requests" "$GUI_RUN_DIR/serving" "$GUI_RUN_DIR/done" || return 1
    GUI_REQUESTS=$((GUI_REQUESTS + 1))
    gui_id="$$.$GUI_REQUESTS"
    rm -f "$GUI_RUN_DIR/done/$gui_id"
    if ! printf '%s\n' "$1" > "$GUI_RUN_DIR/requests/$gui_id.tmp" \
        || ! mv -f "$GUI_RUN_DIR/requests/$gui_id.tmp" "$GUI_RUN_DIR/requests/$gui_id"; then
        rm -f "$GUI_RUN_DIR/requests/$gui_id.tmp"
        return 1
    fi
    gui_until=$((SCRIPT_STARTED + GUI_BUDGET_SECONDS))
    while :; do
        # At most 5 s once the agent has ended the write.
        if [ "${WRITE_ABORTED:-0}" = "1" ] && [ -z "${GUI_SIGNAL_UNTIL:-}" ]; then
            GUI_SIGNAL_UNTIL=$(($(date +%s) + 5))
        fi
        if [ -n "${GUI_SIGNAL_UNTIL:-}" ] && [ "$GUI_SIGNAL_UNTIL" -lt "$gui_until" ]; then
            gui_until="$GUI_SIGNAL_UNTIL"
        fi
        gui_answer="$(cat "$GUI_RUN_DIR/done/$gui_id" 2>/dev/null || true)"
        if [ -n "$gui_answer" ]; then
            rm -f "$GUI_RUN_DIR/done/$gui_id"
            [ "$gui_answer" = "0" ] && return 0
            return 1
        fi
        gui_spawn_worker
        [ "$(date +%s)" -lt "$gui_until" ] || return 2
        sleep 1
    done
}

# A start script that restarts the display in place runs.
gui_loop_running() {
    gui_loop="$(cat "$GUI_LOOP_PID" 2>/dev/null || true)"
    case "$gui_loop" in ""|*[!0-9]*) return 1 ;; esac
    tr '\000' ' ' < "$PROC_DIR/$gui_loop/cmdline" 2>/dev/null | grep -q -F "${GUI_WRAPPER##*/}"
}

# 0: the start script started a new display program, 1: it did not.
reload_gui_in_place() {
    command -v pidof >/dev/null 2>&1 && command -v killall >/dev/null 2>&1 || return 1
    printf 'wait\n' > "$GUI_AGAIN" || return 1
    if killall BtClass >/dev/null 2>&1; then
        sleep "$GUI_RELOAD_DELAY_SECONDS"
        if pidof BtClass >/dev/null 2>&1; then
            # It may only end late: the start script starts it again whenever it does.
            printf 'go\n' > "$GUI_AGAIN"
            return 0
        fi
        printf 'go\n' > "$GUI_AGAIN"
        for gui_wait in 1 2 3 4 5; do
            sleep 1
            pidof BtClass >/dev/null 2>&1 && return 0
        done
    fi
    rm -f "$GUI_AGAIN"
    return 1
}

# Firmware 1.7.19 and 2.0.2: in place, else the restart of release 2.9.1.
reload_gui_qt4() {
    if gui_loop_running && reload_gui_in_place; then
        return 0
    fi
    if command -v killall >/dev/null 2>&1; then
        killall BtClass >/dev/null 2>&1 || true
    fi
    sleep "$GUI_RELOAD_DELAY_SECONDS"
    # Nothing starts a display again that ends after this script: wait for a late end.
    if command -v pidof >/dev/null 2>&1 && ! gui_wait_gone "$(gui_pids BtClass)" "$GUI_STOP_SECONDS"; then
        return 0
    fi
    if [ -f "$GUI_WRAPPER" ]; then
        # A session of its own: the agent kills this script's process group
        # when a job passes its time limit, and the GUI must outlive that.
        gui_session=
        if command -v setsid >/dev/null 2>&1; then
            gui_session=setsid
        fi
        (
            cd "$GUI_ROOT"
            $gui_session /bin/sh "$GUI_WRAPPER" >/tmp/BtClass_qws.agent.log 2>&1 &
        )
    fi
    sleep "$GUI_RELOAD_DELAY_SECONDS"
    if ! command -v pidof >/dev/null 2>&1; then
        return 1
    fi
    # Process presence only: the firmware exposes no QML readiness handshake here.
    pidof BtClass >/dev/null 2>&1
}

reload_gui() {
    if [ "$RELOAD_GUI" != "1" ]; then
        return 0
    fi
    if [ "$QT5_DISPLAY" != "1" ]; then
        reload_gui_qt4
        return
    fi
    reload_mode=keep
    if qt5_retry_action; then
        reload_mode=retry
    fi
    reload_rc=0
    GUI_RESTART_FILED=1
    gui_restart "$reload_mode" || reload_rc=$?
    if [ "$reload_rc" = "1" ]; then
        printf 'No display program could be started\n' >&2
        return 1
    fi
}

# The agent's SIGTERM at the job deadline can fall between the stop and the
# start of the GUI. The restart is repeated once, so the display is not left off.
# On the Qt 5 display the restart worker, in a session of its own, stops and
# starts the display; it serves the filed request without this script, and a
# repeat here would file a second restart.
abort_reload() {
    trap : HUP INT TERM
    if [ "$QT5_DISPLAY" != "1" ]; then
        reload_gui || true
    fi
    exit 131
}

script_running() {
    case "$1" in
        ''|*[!0-9]*) return 1 ;;
    esac
    kill -0 "$1" 2>/dev/null || return 1
    [ -r "$PROC_DIR/$1/cmdline" ] || return 0
    tr '\000' ' ' < "$PROC_DIR/$1/cmdline" | grep -q -F "${0##*/}"
}

json_write_status() {
    if [ "$GUI_RELOAD_FAILED" = "1" ]; then
        json_reload_failed
    else
        json_status "$changed_count"
    fi
}

# The original pages and start scripts the patch knows, each by its SHA-256,
# with the lines the patch works at. A file with another hash is left alone.
# C300X_QML_PAGE_TABLE names further rows (tests with stand-in pages).
page_table() {
    [ -z "${C300X_QML_PAGE_TABLE:-}" ] || cat "$C300X_QML_PAGE_TABLE"
    cat <<'EOF'
03fd85e2895e140ffc02087f830d4f716f28d52e6b32407a767ed2f3041faffd Settings.qml screen_off=14 show=24 last_tab=103 spacing=62 group=82
47755feab44e9c821249e670baf19fe95faa91939bb853357d5b55b4aa92d57b HomePage.qml imports=8 page_id=11 small_clock=13 count_sum=587 holder_flow=606 five=704 unread_messages=627 unread_memos=694 settings_end=717
d07b3745c22dced536c641a0be824221a96ffa0e78d101d7752c23f04d609b8f MemoPage.qml imports=5 top_margin=21
74d5d0803d6f68af38c09c84c7bd37045b4211770d779db3e17e6216f4223a1e Components/Settings/CallBlockPopup.qml message=26 button=92
2c37be0fa12e88a39aff53cb613e3556b219211747140113aee6c14ffbc2b248 EventManager.qml root=9 star_down=62 star_up=99 calls=191,205,214,236,247,269 call_end=218,256 ring_start=278 ring_end=287 screen_on=320 keys=50,89
498be32cfbc357508d5bf8b946d9413b5c8b720221b375b39fd05238efb591dd MainApp.qml imports=1 root=5 memo_page=17 settings_loader=111
37147c9913b2d52c07c3f3124341133a33b80dc8a04dc249f4764dff8eb1144c Settings.qml screen_off=18 show=28 last_tab=107 spacing=66 group=86
f666799ff5c1c6c1fed4c5eb8fc1b2f2db35c916e4a5823091f129b504d6105c HomePage.qml imports=8 page_id=11 small_clock=13 count_sum=589 holder_flow=608 five=706 unread_messages=629 unread_memos=696 settings_end=719
71f894b58179f1709bf9f71af2f0ce90f178561f276eec55f06e23bae1c7fefa EventManager.qml root=9 star_down=62 star_up=99 calls=192,206,215,237,248,270 call_end=219,257 ring_start=279 ring_end=288 screen_on=321 keys=50,89
3681c6129697780f722cda596b37e8c5d1a9360622715a304d24cadee6bd1585 MainApp.qml imports=1 root=5 memo_page=17 settings_loader=111
903eeca1eb142238f32345c6837125c29dcb2a5b63fb4eda935a82e70104229f BtClass_qws wait=20 start=19
852a5b0f0755a738e4e25127cd10b903fbf9c2ebdb4109872d4e1d0aac13c59c BtClass_qws wait=26 start=25
EOF
}

# The lines of an original page, as "name=line[,line] ..."; 1 for a page the
# patch does not know.
page_positions() {
    page_sum="$(sha256sum "$1" 2>/dev/null | awk '{ print $1 }')"
    [ -n "$page_sum" ] || return 1
    page_table | awk -v sum="$page_sum" -v rel="$2" '
        $1 == sum && $2 == rel { $1 = $2 = ""; sub(/^ +/, ""); print; found = 1; exit }
        END { exit !found }
    '
}

unknown_page() {
    printf 'Unknown original page, left unchanged: %s\n' "$1" >&2
}

# Read by every awk program below: kind[line] names what the patch does there.
AT_BEGIN='BEGIN {
    count = split(at, pairs, " ")
    for (i = 1; i <= count; i++) {
        split(pairs[i], pair, "=")
        lines = split(pair[2], list, ",")
        for (j = 1; j <= lines; j++) kind[list[j] + 0] = pair[1]
    }
}'

# A page is always made from the station's own one, and only from one the
# patch knows; its lines are left in PAGE_AT.
stock_page() {
    PAGE_AT="$(page_positions "$STOCK_DIR/$1" "$1")" || { unknown_page "$1"; return 1; }
}

# A page that comes inside this script is one of the agent's pages as well: the
# overlay adds no other file to the display. Written only when it changed.
keep_own_page() {
    if cmp -s "$SOURCE_DIR/$1.new" "$SOURCE_DIR/$1"; then
        rm -f "$SOURCE_DIR/$1.new"
    else
        chmod 644 "$SOURCE_DIR/$1.new" && mv -f "$SOURCE_DIR/$1.new" "$SOURCE_DIR/$1"
    fi
}

copy_generated_file() {
    # C300X_EMBEDDED_DISPLAY_FILES
    [ ! -f "$SOURCE_DIR/$1.new" ] || keep_own_page "$1" || return 1
    if [ ! -f "$SOURCE_DIR/$1" ]; then
        printf 'Missing display source file: %s\n' "$1" >&2
        return 1
    fi
    mkdir -p "$(dirname "$PATCH_OUTPUT_DIR/$1")"
    cp -p "$SOURCE_DIR/$1" "$PATCH_OUTPUT_DIR/$1"
}

verify_generated_page() {
    page_file="$1"
    page_name="$2"
    shift 2
    [ -s "$page_file" ]
    for marker in "$@"; do
        if ! grep -F -q "$marker" "$page_file"; then
            printf 'Generated %s is missing marker: %s\n' "$page_name" "$marker" >&2
            return 1
        fi
    done
}

patch_general_settings() {
    render_settings "$STOCK_DIR/Settings.qml" > "$PATCH_OUTPUT_DIR/Settings.qml"
}

render_settings() {
    settings_at="$(page_positions "$1" Settings.qml)" || { unknown_page Settings.qml; return 1; }
    awk -v at="$settings_at" "$AT_BEGIN"'
        kind[FNR] == "screen_off" {
            print; print "        if (c300xSettings.item) c300xSettings.item.clearConfirmation()"; next
        }
        kind[FNR] == "show" {
            print
            print "        if (typeof c300xDisplayPreferences !== \"undefined\" && c300xDisplayPreferences.openIntegration) {"
            print "            c300xDisplayPreferences.openIntegration = false"
            print "            c300xIntegrationButton.checked = true"
            print "        }"
            next
        }
        kind[FNR] == "last_tab" {
            print $0 ","; print "                c300xSettings"; next
        }
        kind[FNR] == "spacing" { print "        spacing: 4"; next }
        kind[FNR] == "group" {
            print "    BasicButton {"
            print "        visible: typeof c300xDisplayPreferences !== \"undefined\""
            print "        anchors.right: column.right"
            print "        anchors.top: column.bottom"
            print "        anchors.topMargin: 4"
            print "        id: c300xIntegrationButton"
            print "        property Item tab: c300xSettings"
            print "        checkable: true"
            print "        exclusiveGroup: menuGroup"
            print "        style: CheckableButtonStyle {"
            print "            defaultImage: \"images/settings/settings-menu_btn.svg\""
            print "            checkedImage: \"images/settings/settings-menu_btn_p.svg\""
            print "            description: (trsl.language === \"it\" ? \"Integrazione\" : (trsl.language === \"es\" ? \"Integración\" : \"Integration\")) + trsl.empty"
            print "        }"
            print "    }"
            print "    PageLoader {"
            print "        id: c300xSettings"
            print "        anchors.fill: sectionView"
            print "        sourceUrl: \"C300XSettings.qml\""
            print "    }"
        }
        { print }
    ' "$1"
}

home_buttons_layout() {
    case "$HOME_BUTTONS_REQUEST" in
        1) printf 'stock\n' ;;
        0) printf 'side_by_side\n' ;;
        *)
            if file_contains "$GUI_DIR/HomePage.qml" 'id: displayBridgeButtonRow' \
                || file_contains "$GUI_DIR/HomePage.qml" 'id: homeAssistantButtonRow'; then
                printf 'side_by_side\n'
            else
                printf 'stock\n'
            fi
            ;;
    esac
}

patch_home_page() {
    layout="$(home_buttons_layout)"
    output_dir="$PATCH_OUTPUT_DIR"
    home_page="$output_dir/HomePage.qml"
    source_home_page="$STOCK_DIR/HomePage.qml"
    temp_file="$output_dir/HomePage.qml.tmp.$$"
    stock_page "HomePage.qml"
    mkdir -p "$output_dir"
    awk -v layout="$layout" -v mode="$DISPLAY_MODE" -v at="$PAGE_AT" "$AT_BEGIN"'
        function print_memo_sync_import() {
            if (!printed_memo_sync_import) {
                print "import \"js/c300x_memos.js\" as MemoSync"
                print "import \"js/c300x_ha.js\" as HAConfig"
                printed_memo_sync_import=1
            }
        }
        function print_home_notification_helpers() {
            print ""
            print "    property int externalUnreadMessages: -1"
            print "    property int externalUnreadMemos: -1"
            print "    property string uiBaseUrl: c300xDisplayPreferences.uiBaseUrl"
            print "    property alias eventRetryTimer: memoRetryTimer"
            print ""
            print "    Timer {"
            print "        id: memoRetryTimer"
            print "        repeat: false"
            print "        running: false"
            print "        onTriggered: HAConfig.retryEventWatch()"
            print "    }"
            print ""
            print "    function unreadMessagesCount() {"
            print "        return externalUnreadMessages >= 0 ? externalUnreadMessages : answeringModel.obj.unreadMessages"
            print "    }"
            print ""
            print "    function unreadMemosCount() {"
            print "        return externalUnreadMemos >= 0 ? externalUnreadMemos : answeringModel.obj.unreadMemos"
            print "    }"
            print ""
            print "    function refreshMessageNotifications() {"
            print "        MemoSync.syncHomeNotifications(page, function(ok) {"
            print "            if (!ok) HAConfig.failEventWatch(page)"
            print "        })"
            print "    }"
            print ""
            print "    function handleMessageNotificationEvent(event) {"
            print "        if (!event) return"
            print "        if (event.topic === \"connection.error\") {"
            print "            MemoSync.cancelHomeNotifications()"
            print "            page.externalUnreadMessages = -1"
            print "            page.externalUnreadMemos = -1"
            print "            return"
            print "        }"
            print "        var started = event.topic === \"watch.sync\""
            print "        var registrationPossible = event.changed[\"display_bridge.state\"] === true"
            print "        if (registrationPossible || (started && event.recovered) || event.changed[\"notifications\"] || event.changed[\"assist\"]) {"
            print "            if (registrationPossible) page.buttonRetries = 0"
            print "            HAConfig.invalidateSharedRead(\"/ui/state\")"
            print "            refreshDisplayBridgeButtons()"
            print "        }"
            print "        if (started || event.changed[\"memos\"] || event.changed[\"answering_machine.messages\"]) {"
            print "            refreshMessageNotifications()"
            print "        }"
            print "    }"
            print ""
            print "    function startMessageNotificationWatch() {"
            print "        HAConfig.startEventWatch(handleMessageNotificationEvent, page,"
            print "            [\"notifications\", \"assist\", \"display_bridge.state\", \"memos\", \"answering_machine.messages\"])"
            print "    }"
            print ""
            print "    function stopMessageNotificationWatch() {"
            print "        HAConfig.stopEventWatch(page)"
            print "        MemoSync.cancelHomeNotifications()"
            print "    }"
        }
        function print_display_bridge_button_helpers() {
            print ""
            print "    property bool alarmButtonVisible: false"
            print "    property bool haButtonVisible: false"
            print "    property int buttonReadGeneration: 0"
            print "    property int buttonRetries: 0"
            print "    property string assistState: \"\""
            print "    property bool assistSending: false"
            print "    Timer {"
            print "        id: buttonRetryTimer"
            print "        repeat: false"
            print "        onTriggered: page.refreshDisplayBridgeButtons()"
            print "    }"
            print ""
            print "    function refreshDisplayBridgeButtons() {"
            print "        if (!page.visible) return"
            print "        buttonRetryTimer.stop()"
            print "        var generation = ++page.buttonReadGeneration"
            print "        HAConfig.homeButtons(function(alarmConfigured, dashboardAvailable, valid, reason, pages, assist) {"
            print "            if (!page.visible || generation !== page.buttonReadGeneration) return"
            print "            page.assistState = valid && assist ? assist : \"\""
            print "            if (!valid) {"
            print "                if (page.buttonRetries < 6) {"
            print "                    buttonRetryTimer.interval = 1000 * Math.pow(2, page.buttonRetries++)"
            print "                } else {"
            print "                    c300xDisplayPreferences.bridgeProblem = reason"
            print "                    buttonRetryTimer.interval = 300000"
            print "                }"
            print "                buttonRetryTimer.restart()"
            print "                return"
            print "            }"
            print "            page.buttonRetries = 0"
            print "            c300xDisplayPreferences.bridgeProblem = \"\""
            print "            c300xDisplayPreferences.bridgeShown = pages !== false"
            print "            page.alarmButtonVisible = alarmConfigured"
            print "            page.haButtonVisible = dashboardAvailable"
            print "        }, page, function() { return page.visible && generation === page.buttonReadGeneration })"
            print "    }"
            print ""
            print "    function assistKey() {"
            print "        if (page.assistSending || (page.assistState !== \"idle\" && page.assistState !== \"listening\")) return"
            print "        page.assistSending = true"
            print "        HAConfig.assistKey(function(state) {"
            print "            page.assistSending = false"
            print "            if (state !== \"\") page.assistState = state"
            print "            else page.refreshDisplayBridgeButtons()"
            print "        }, page)"
            print "    }"
            print ""
            if (mode != "renderer") print_panel_launcher()
            print_bridge_hint()
        }
        function print_panel_launcher() {
            print "    function c300xOpenPanel(fromAlert) {"
            print "        c300xPanel.open(fromAlert)"
            print "    }"
            print ""
            print "    Item {"
            print "        id: c300xPanel"
            print "        property bool opening: false"
            print "        property bool held: false"
            print "        property bool shown: false"
            print "        property bool fromAlert: false"
            print "        property bool stopped: false"
            print "        property int failures: 0"
            print "        property alias pollDelay: c300xPanelPoll"
            print "        property alias answerDeadline: c300xPanelTimeout"
            if (mode == "app") {
                print "        property string wallpaper: typeof homeProperties !== \"undefined\" ? String(homeProperties.homeBgImage) : \"\""
                print "        Connections {"
                print "            target: global.hardwareKeys"
                print "            onPressed: {"
                print "                if (code !== HwKeys.Autoswitching || !global.guiReadyToReceiveCalls) return"
                print "                HAConfig.releasePanel(c300xPanel)"
                print "                HAConfig.panelCall(\"POST\", \"/ui/panel/camera\", function() {})"
                print "            }"
                print "        }"
                print "        function open(alert, alarm) {"
                print "            HAConfig.openPanel(c300xPanel, alert, alarm)"
            } else {
                print "        function open(alert) {"
                print "            HAConfig.openPanel(c300xPanel, alert)"
            }
            print "        }"
            print "        function hold() {"
            print "            if (fromAlert) global.screenState.simulateClick()"
            print "            global.screenState.enableState(ScreenState.ForcedNormal)"
            print "        }"
            print "        function release() {"
            print "            global.screenState.disableState(ScreenState.ForcedNormal)"
            print "        }"
            print "        function sleepScreen() {"
            print "            if (!global.guiReadyToReceiveCalls || typeof eventManager === \"undefined\" ||"
            print "                    eventManager.c300xCallActive || eventManager.c300xRinging) return"
            print "            if (global.screenState.state !== ScreenState.Normal) return"
            print "            global.screenState.disableState(ScreenState.Normal)"
            print "            global.screenState.enableState(ScreenState.ScreenOff)"
            print "        }"
            print "        function unavailable() {"
            if (mode == "qml") {
                print "            if (!fromAlert) tabView.activateTab(haPage)"
                print "            else if (typeof c300xAlerts !== \"undefined\") c300xAlerts.showAllowedSmartHome()"
            }
            print "        }"
            print "        Timer {"
            print "            id: c300xPanelPoll"
            print "            interval: 2000"
            print "            repeat: false"
            print "            onTriggered: HAConfig.pollPanel(c300xPanel)"
            print "        }"
            print "        Timer {"
            print "            id: c300xPanelTimeout"
            print "            interval: 5000"
            print "            repeat: false"
            print "            onTriggered: HAConfig.panelTimedOut(c300xPanel)"
            print "        }"
            print "        Component.onDestruction: {"
            print "            stopped = true"
            print "            HAConfig.releasePanel(c300xPanel)"
            print "        }"
            print "    }"
            print ""
        }
        function print_bridge_hint() {
            print "    Image {"
            print "        id: c300xBridgeHint"
            print "        objectName: \"bridgeHint\""
            print "        visible: c300xDisplayPreferences.bridgeShown"
            print "        source: \"images/call/icon_call-home.svg\""
            print "        anchors.verticalCenter: header.verticalCenter"
            print "        x: (datecert.visible ? datecert.x + datecert.width : off.x + off.width) + page.width / 100 * 2"
            print "        Rectangle {"
            print "            visible: c300xDisplayPreferences.bridgeProblem !== \"\""
            print "            anchors.horizontalCenter: parent.right"
            print "            anchors.verticalCenter: parent.bottom"
            print "            width: 16"
            print "            height: 16"
            print "            radius: 8"
            print "            color: \"#f1c40f\""
            print "            Text {"
            print "                anchors.centerIn: parent"
            print "                text: \"!\""
            print "                color: \"#0a1c8c\""
            print "                font.pixelSize: 13"
            print "                font.bold: true"
            print "            }"
            print "        }"
            print "        Rectangle {"
            print "            objectName: \"assistMark\""
            print "            visible: c300xDisplayPreferences.bridgeProblem === \"\" && page.assistState !== \"\" && page.assistState !== \"idle\""
            print "            anchors.horizontalCenter: parent.right"
            print "            anchors.verticalCenter: parent.bottom"
            print "            width: 16"
            print "            height: 16"
            print "            radius: 8"
            print "            color: page.assistState === \"listening\" ? \"#58d68d\" : \"#c7d0d9\""
            print "        }"
            print "        BeepingMouseArea {"
            print "            anchors.fill: parent"
            print "            anchors.margins: -6"
            print "            onPressed: {"
            print "                if (c300xDisplayPreferences.bridgeProblem === \"\" && page.assistState !== \"\") {"
            print "                    page.assistKey()"
            print "                } else {"
            print "                    c300xDisplayPreferences.openIntegration = true"
            print "                    tabView.activateTab(settingsPage)"
            print "                }"
            print "            }"
            print "        }"
            print "    }"
        }
        function print_home_assistant_button(name, flag, icon, size, description, target) {
            print "            BasicButton {"
            if (layout == "stock") {
                print "                id: " name
            }
            print "                objectName: \"" name "\""
            if (layout == "stock") {
                print "                visible: page." flag
            } else {
                print "                opacity: page." flag " ? 1 : 0"
                print "                enabled: page." flag
                if (name == "haButton") {
                    print "                x: buttonPrototype.width + foobar.spacing"
                }
            }
            print "                style: Item {"
            print "                    width: bg.width"
            print "                    height: bg.height + label.height"
            print "                    Image {"
            print "                        id: bg"
            print "                        source: control.pressed ? \"images/function_btn_p.svg\" : \"images/function_btn.svg\""
            print "                    }"
            print "                    Image {"
            print "                        anchors.centerIn: bg"
            print "                        source: control.pressed ? \"images/" icon "_p.svg\" : \"images/" icon ".svg\""
            print "                        " size
            print "                    }"
            print "                    UbuntuLightText {"
            print "                        id: label"
            print "                        anchors.top: bg.bottom"
            print "                        anchors.topMargin: 2"
            print "                        anchors.horizontalCenter: bg.horizontalCenter"
            print "                        width: bg.width + foobar.spacing"
            print "                        horizontalAlignment: Text.AlignHCenter"
            print "                        elide: Text.ElideRight"
            print "                        color: \"white\""
            print "                        font.pixelSize: 18"
            print "                        text: " description
            print "                    }"
            print "                }"
            if (mode == "renderer") {
                print "                onTouched: {"
                print "                    c300xDisplayPreferences.rendererAlarm = " (name == "alarmButton" ? "true" : "false")
                print "                    tabView.activateTab(haPage)"
                print "                }"
            } else if (name == "haButton") {
                print "                onTouched: c300xPanel.open(false)"
            } else if (mode == "app") {
                print "                onTouched: c300xPanel.open(false, true)"
            } else {
                print "                onTouched: tabView.activateTab(" target ")"
            }
            print "            }"
        }
        function print_home_assistant_flow_item() {
            print ""
            if (layout != "stock") {
                print "            Item {"
                print "                id: displayBridgeButtonRow"
                print "                width: buttonPrototype.width * 2 + foobar.spacing"
                print "                height: buttonPrototype.height"
            }
            print_home_assistant_button("alarmButton", "alarmButtonVisible", "keylock_icon-small", "sourceSize.width: 46", "trsl.language === \"de\" ? \"Alarmanlage\" : (trsl.language === \"it\" ? \"Allarme\" : (trsl.language === \"fr\" ? \"Alarme\" : (trsl.language === \"es\" ? \"Alarma\" : \"Alarm\")))", "alarmPage")
            print ""
            print_home_assistant_button("haButton", "haButtonVisible", "call/icon_call-home", "sourceSize.height: 41", "\"Home Assistant\"", "haPage")
            if (layout != "stock") {
                print "            }"
            }
        }
        kind[FNR] == "imports" {
            print
            print_memo_sync_import()
            next
        }
        kind[FNR] == "imports_before" {
            print_memo_sync_import()
            print
            next
        }
        kind[FNR] == "page_id" {
            print
            print_home_notification_helpers()
            print_display_bridge_button_helpers()
            next
        }
        kind[FNR] == "small_clock" {
            print "    property bool screenOff: false"
            print "    property bool watching: visible && !screenOff"
            print "    onWatchingChanged: {"
            print "        if (watching) {"
            print "            page.startMessageNotificationWatch()"
            print "            page.refreshDisplayBridgeButtons()"
            print "        } else {"
            print "            ++page.buttonReadGeneration"
            print "            page.buttonRetries = 0"
            print "            buttonRetryTimer.stop()"
            print "            HAConfig.invalidateSharedRead(\"/ui/state\")"
            print "            stopMessageNotificationWatch()"
            print "        }"
            print "    }"
            print ""
            print "    Connections {"
            print "        target: global.screenState"
            print "        onStateChangedInt: page.screenOff = new_state === ScreenState.ScreenOff"
            print "    }"
            print ""
            if (layout == "stock") {
                print
            } else {
                print "    property bool smallDateTimePresent: true"
            }
            next
        }
        kind[FNR] == "count_sum" {
            if (layout == "stock") sub(/\+ 2$/, "+ (page.alarmButtonVisible ? 1 : 0) + (page.haButtonVisible ? 1 : 0) + 2")
            else sub(/\+ 2$/, "+ (homeLinksModel.count > 0 ? 4 : 2)")
            print
            next
        }
        layout != "stock" && kind[FNR] == "holder_flow" {
            print "            flow: homeLinksModel.count > 0 ? Flow.LeftToRight : Flow.TopToBottom"
            print "            width: homeLinksModel.count > 0 ? buttonPrototype.width * 4 + spacing * 3 : undefined"
            next
        }
        layout != "stock" && kind[FNR] == "five" {
            print $0 " && homeLinksModel.count === 0"
            next
        }
        kind[FNR] == "unread_messages" {
            sub(/: .*$/, ": page.unreadMessagesCount()")
            print
            next
        }
        kind[FNR] == "unread_memos" {
            sub(/: .*$/, ": page.unreadMemosCount()")
            print
            next
        }
        kind[FNR] == "settings_end" {
            print
            print_home_assistant_flow_item()
            next
        }
        { print }
    ' "$source_home_page" > "$temp_file"
    if [ "$layout" = "stock" ]; then
        verify_generated_page \
            "$temp_file" \
            "HomePage.qml" \
            'import "js/c300x_memos.js" as MemoSync' \
            'import "js/c300x_ha.js" as HAConfig' \
            'function refreshMessageNotifications()' \
            'property alias eventRetryTimer: memoRetryTimer' \
            'property string uiBaseUrl: c300xDisplayPreferences.uiBaseUrl' \
            'onTriggered: HAConfig.retryEventWatch()' \
            'HAConfig.homeButtons' \
            'id: c300xBridgeHint' \
            '+ (page.alarmButtonVisible ? 1 : 0) + (page.haButtonVisible ? 1 : 0) + 2' \
            'visible: page.alarmButtonVisible' \
            'visible: page.haButtonVisible' \
            'objectName: "alarmButton"' \
            'objectName: "haButton"' \
            'images/call/icon_call-home.svg'
    else
        verify_generated_page \
            "$temp_file" \
            "HomePage.qml" \
            'import "js/c300x_memos.js" as MemoSync' \
            'import "js/c300x_ha.js" as HAConfig' \
            'function refreshMessageNotifications()' \
            'property alias eventRetryTimer: memoRetryTimer' \
            'property string uiBaseUrl: c300xDisplayPreferences.uiBaseUrl' \
            'onTriggered: HAConfig.retryEventWatch()' \
            'HAConfig.homeButtons' \
            'id: c300xBridgeHint' \
            'id: displayBridgeButtonRow' \
            '+ (homeLinksModel.count > 0 ? 4 : 2)' \
            'flow: homeLinksModel.count > 0 ? Flow.LeftToRight : Flow.TopToBottom' \
            'width: homeLinksModel.count > 0 ? buttonPrototype.width * 4 + spacing * 3 : undefined' \
            'opacity: page.alarmButtonVisible ? 1 : 0' \
            'opacity: page.haButtonVisible ? 1 : 0' \
            'objectName: "alarmButton"' \
            'objectName: "haButton"' \
            'images/call/icon_call-home.svg'
    fi
    mv "$temp_file" "$home_page"
}

patch_memo_page() {
    output_dir="$PATCH_OUTPUT_DIR"
    memo_page="$output_dir/MemoPage.qml"
    source_memo_page="$STOCK_DIR/MemoPage.qml"
    temp_file="$output_dir/MemoPage.qml.tmp.$$"
    stock_page "MemoPage.qml"
    mkdir -p "$output_dir"
    awk -v at="$PAGE_AT" "$AT_BEGIN"'
        function print_memo_import() {
            if (!printed_import) {
                print "import \"js/c300x_memos.js\" as MemoSync"
                printed_import=1
            }
        }
        kind[FNR] == "imports" {
            print
            print_memo_import()
            next
        }
        kind[FNR] == "imports_before" {
            print_memo_import()
            print
            next
        }
        kind[FNR] == "top_margin" {
            print "    property string uiBaseUrl: c300xDisplayPreferences.uiBaseUrl"
            print "    function aboutToShow() {"
            print "        MemoSync.syncMemoModel(page, AnsweringMessage.TextMemo)"
            print "    }"
            print ""
            print
            next
        }
        { print }
    ' "$source_memo_page" > "$temp_file"
    verify_generated_page \
        "$temp_file" \
        "MemoPage.qml" \
        'import "js/c300x_memos.js" as MemoSync' \
        'function aboutToShow()' \
        'MemoSync.syncMemoModel(page, AnsweringMessage.TextMemo)' \
        'property string uiBaseUrl: c300xDisplayPreferences.uiBaseUrl'
    mv "$temp_file" "$memo_page"
}

render_call_block_popup() {
    popup_at="$(page_positions "$1" Components/Settings/CallBlockPopup.qml)" \
        || { unknown_page Components/Settings/CallBlockPopup.qml; return 1; }
    awk -v at="$popup_at" "$AT_BEGIN"'
        kind[FNR] == "message" {
            sub(/qsTr\("[^"]*"\)/, "(trsl.language === \"de\" ? \"Anrufe an Home Assistant weitergeleitet\" : (trsl.language === \"it\" ? \"Chiamate inoltrate a Home Assistant\" : (trsl.language === \"fr\" ? \"Appels renvoyés vers Home Assistant\" : (trsl.language === \"es\" ? \"Llamadas enviadas a Home Assistant\" : \"Calls forwarded to Home Assistant\"))))")
            print
            next
        }
        kind[FNR] == "button" {
            print "                    {text: (trsl.language === \"de\" ? \"Anrufe an Home Assistant\" : (trsl.language === \"it\" ? \"Inoltra chiamate a Home Assistant\" : (trsl.language === \"fr\" ? \"Renvoyer les appels vers Home Assistant\" : (trsl.language === \"es\" ? \"Envía llamadas a Home Assistant\" : \"Forward calls to Home Assistant\")))) + trsl.empty, action: AnsweringMachine.InHouseOnly},"
            next
        }
        { print }
    ' "$1"
}

patch_call_block_popup() {
    output_dir="$PATCH_OUTPUT_DIR"
    popup="$output_dir/Components/Settings/CallBlockPopup.qml"
    source_popup="$STOCK_DIR/Components/Settings/CallBlockPopup.qml"
    temp_file="$output_dir/Components/Settings/CallBlockPopup.qml.tmp.$$"
    stock_page "Components/Settings/CallBlockPopup.qml"
    mkdir -p "$output_dir/Components/Settings"
    render_call_block_popup "$source_popup" > "$temp_file"
    verify_generated_page \
        "$temp_file" \
        "Components/Settings/CallBlockPopup.qml" \
        'Calls forwarded to Home Assistant' \
        'Forward calls to Home Assistant' \
        'action: AnsweringMachine.InHouseOnly'
    mv "$temp_file" "$popup"
}

# The event page with the call, ringer and star key hooks. The star setting
# is the installed one unless the action sets it.
render_event_manager() {
    core_port="$(station_ui_port)" || return 1
    source_event_manager="$STOCK_DIR/EventManager.qml"
    stock_page "EventManager.qml" || return 1
    star_policy=false
    file_contains "$GUI_DIR/EventManager.qml" 'property bool c300xStarSuppressed: true' && star_policy=true
    case "$ACTION" in
        star-suppress) star_policy=true ;;
        star-default) star_policy=false ;;
    esac
    # Pages without the star key's lines keep no star setting.
    case " $PAGE_AT " in
        *" star_down="*) ;;
        *) if [ "$star_policy" = false ]; then star_policy=; fi ;;
    esac
    awk -v port="$core_port" -v star="$star_policy" -v action="$ACTION" -v at="$PAGE_AT" "$AT_BEGIN"'
        kind[FNR] == "star_down" {
            down++
            print "            if (!c300xStar(true)) return"
        }
        kind[FNR] == "star_up" {
            up++
            print "            if (!c300xStar(false)) return"
        }
        END {
            if ((star == "true" || action == "star-default" || down || up) && (down != 1 || up != 1)) exit 1
        }
        kind[FNR] == "root" {
            print
            print ""
            if (star != "") {
                print "    property bool c300xStarSuppressed: " star
                print "    property string c300xStarEdges: \"\""
                print "    function c300xStar(down) {"
                print "        if (c300xStarEdges.length < 16) {"
                print "            c300xStarEdges += down ? \"p\" : \"r\""
                print "            if (c300xStarEdges.length === 1) c300xSendStar()"
                print "        }"
                print "        return !c300xStarSuppressed"
                print "    }"
                print "    function c300xSendStar() {"
                print "        try {"
                print "            var request = new XMLHttpRequest()"
                print "            var edge = c300xStarEdges.charAt(0) === \"p\" ? \"pressed\" : \"released\""
                print "            request.open(\"POST\", c300xRinger.uiBaseUrl + \"/ui/star-key/\" + edge, true)"
                print "            request.setRequestHeader(\"X-C300X-GUI\", \"star-v1\")"
                print "            request.onreadystatechange = function() {"
                print "                if (request.readyState !== 4) return"
                print "                c300xStarEdges = c300xStarEdges.substring(1)"
                print "                if (c300xStarEdges.length) c300xSendStar()"
                print "            }"
                print "            request.send()"
                print "        } catch (error) {"
                print "            c300xStarEdges = \"\""
                print "        }"
                print "    }"
            }
            print "    function c300xNotifyMediaClosed() {"
            print "        var request = new XMLHttpRequest()"
            print "        request.open(\"GET\", c300xRinger.uiBaseUrl + \"/ui/media-closed\", true)"
            print "        request.send()"
            print "    }"
            print ""
            print "    C300XRingerControl { id: c300xRinger; uiBaseUrl: \"http://127.0.0.1:" port "\" }"
            print "    property bool c300xCallActive: typeof intercomModel === \"undefined\" || intercomModel.isVideoCall || intercomModel.isIntercomCall || intercomModel.isSipIntercomCall"
            print "    property bool c300xRinging: false"
            print "    function c300xPreemptAlert() {"
            print "        if (typeof c300xAlerts !== \"undefined\") c300xAlerts.preempt()"
            print "    }"
            print "    function c300xAlertUserInteraction() {"
            print "        if (typeof c300xAlerts !== \"undefined\") c300xAlerts.userInteraction()"
            print "    }"
            next
        }
        kind[FNR] == "calls" || kind[FNR] == "call_end" {
            print
            print "            c300xPreemptAlert()"
            if (kind[FNR] == "call_end") print "            c300xNotifyMediaClosed()"
            next
        }
        kind[FNR] == "ring_start" {
            print
            print "            c300xPreemptAlert()"
            print "            c300xRinging = true"
            next
        }
        kind[FNR] == "ring_end" {
            print
            print "            c300xPreemptAlert()"
            print "            c300xRinging = false"
            next
        }
        kind[FNR] == "screen_on" {
            print
            print "            if (c300xCallActive || c300xRinging) c300xPreemptAlert()"
            next
        }
        kind[FNR] == "keys" {
            print
            print "            c300xAlertUserInteraction()"
            next
        }
        { print }
    ' "$source_event_manager"
}

patch_event_manager() {
    core_port="$(station_ui_port)"
    output_dir="$PATCH_OUTPUT_DIR"
    event_manager="$output_dir/EventManager.qml"
    temp_file="$output_dir/EventManager.qml.tmp.$$"
    mkdir -p "$output_dir"
    render_event_manager > "$temp_file"
    verify_generated_page \
        "$temp_file" \
        "EventManager.qml" \
        'function c300xNotifyMediaClosed()' \
        "C300XRingerControl { id: c300xRinger; uiBaseUrl: \"http://127.0.0.1:$core_port\" }" \
        'request.open("GET", c300xRinger.uiBaseUrl + "/ui/media-closed", true)' \
        'c300xNotifyMediaClosed()'
    mv "$temp_file" "$event_manager"
}

# Firmware 3.0.x (Qt 5) writes the handlers in Connections as functions; the
# patch reads the older form, which Qt 5 still runs.
qt5_normalize() {
    awk '
        NR == 1 && $0 == "import QtQuick 2.7" { print "import QtQuick 1.1"; next }
        {
            line = $0
            if (top > 0 && kind[top] == "c" && line ~ /^ *function on[A-Z][A-Za-z]* *\(/) {
                indent = line; sub(/[^ ].*$/, "", indent)
                name = line; sub(/^ *function /, "", name); sub(/[ (].*$/, "", name)
                rest = line; sub(/^[^)]*\) */, "", rest)
                line = indent name ":" (rest == "" ? "" : " " rest)
                converted++
            }
            connections = $0 ~ /^ *Connections *\{/
            for (i = 1; i <= length($0); i++) {
                ch = substr($0, i, 1)
                if (ch == "{") { top++; kind[top] = connections ? "c" : "o"; connections = 0 }
                else if (ch == "}" && top > 0) top--
            }
            print line
        }
    '
}

# The original pages in the form the patch reads, and a working copy of them.
# Both are made again when the firmware has other pages.
qt5_import() {
    import_dir="$1"
    rm -rf "$STOCK_DIR.new"
    for rel in $QT5_VENDOR_FILES; do
        if [ ! -s "$import_dir/$rel" ]; then
            printf 'Missing Qt 5 display file: %s\n' "$rel" >&2
            return 1
        fi
        mkdir -p "$(dirname "$STOCK_DIR.new/$rel")"
        qt5_normalize < "$import_dir/$rel" > "$STOCK_DIR.new/$rel"
        if ! head -n 1 "$STOCK_DIR.new/$rel" | grep -qx 'import QtQuick 1.1'; then
            rm -rf "$STOCK_DIR.new"
            printf 'Unsupported Qt 5 display file: %s\n' "$rel" >&2
            qt5_unsupported display_file_unsupported
            return 1
        fi
    done
    for rel in $QT5_VENDOR_FILES; do
        if ! cmp -s "$STOCK_DIR.new/$rel" "$STOCK_DIR/$rel"; then
            rm -rf "$GUI_DIR" "$STOCK_DIR"
            mv "$STOCK_DIR.new" "$STOCK_DIR"
            break
        fi
    done
    rm -rf "$STOCK_DIR.new"
    if [ ! -d "$GUI_DIR" ]; then
        mkdir -p "$(dirname "$GUI_DIR")"
        cp -r "$STOCK_DIR" "$GUI_DIR"
        QT5_GUI_NEW=1
    fi
}

qt5_prepare() {
    # An agent before 4.0.0 kept these on the data partition.
    rm -rf "$QT5_AGENT_DIR/display-qt5" "$QT5_AGENT_DIR/display-qt5.rcc" "$QT5_AGENT_DIR/display-qt5.rcc.failed"
    qt5_extracted="$STAGING_DIR/vendor"
    trap cleanup_staging EXIT
    rm -rf "$qt5_extracted"
    mkdir -p "$STAGING_DIR"
    qt5_result="$("$AGENT_BIN" --display-qt5 extract "$qt5_extracted" $QT5_VENDOR_FILES 2>/dev/null || true)"
    case "$qt5_result" in
        *'"ok":true'*) ;;
        *)
            printf 'Cannot read the display files of this firmware: %s\n' "$qt5_result" >&2
            case "$qt5_result" in
                *'"display_program_unknown"'*) qt5_unsupported display_program_unknown ;;
                *'"display_resource_missing"'*) qt5_unsupported display_resource_missing ;;
            esac
            return 1
            ;;
    esac
    QT5_GUI_NEW=0
    if ! qt5_import "$qt5_extracted"; then
        cleanup_staging
        return 1
    fi
    # The display program's own files: the originals of the kept pages.
    for rel in $QT5_VENDOR_FILES; do
        if ! cmp -s "$qt5_extracted/$rel" "$QT5_VENDOR_DIR/$rel"; then
            rm -rf "$QT5_VENDOR_DIR" && cp -r "$qt5_extracted" "$QT5_VENDOR_DIR" || return 1
            break
        fi
    done
    # A new working copy shows what the display has shown since the start;
    # none when the firmware or the agent's pages are other ones now, or
    # while the patches are held: the display shows its original pages then.
    if [ "$QT5_GUI_NEW" = "1" ] && ! patches_held; then
        "$AGENT_BIN" --display-qt5 kept "$QT5_VENDOR_DIR" "$GUI_DIR" >/dev/null 2>&1 || true
    fi
    cleanup_staging
}

qt5_unsupported() {
    mkdir -p "$QT5_ROOT"
    printf '%s\n' "$1" > "$QT5_UNSUPPORTED"
}

# The vendor start script (or the Qt 5 one made from it), restarting the
# display in place on the agent's request: GUI_AGAIN holds "wait" while the
# agent stops the display and "go" once it may start again. Without "go"
# within two minutes it ends as the vendor's does. It waits in the background,
# so the vendor's traps run at once, and starts again as it was started: the
# station's display check (gui_peer.c) knows the script by that command line
# and by the file it has open. It starts through env, as bash, the station's
# /bin/sh, would make the path absolute on an exec of the script itself.
# Fails for a start script of another form.
wrapper_text() {
    wrapper_at="$(page_positions "$1" BtClass_qws)" || return 1
    awk -v pid="$GUI_LOOP_PID" -v again="$GUI_AGAIN" -v extra="${2:-}" -v touch="$TOUCH_LIB" \
        -v lib="${QT5_OVERLAY_LIB:-}" -v rcc="${QT5_RCC:-}" -v errlog="${QT5_LOG:-}" -v bootid="${QT5_BOOT_ID:-}" \
        -v uptime="${QT5_UPTIME:-}" -v at="$wrapper_at" "$AT_BEGIN"'
        NR == 1 {
            print
            print "# c300x-gui-again: the display restarts in place on the agent\047s request"
            print "echo $$ > \047" pid "\047"
            print "c300x_again() {"
            print "    c300x_wait=0"
            print "    while [ -e \047" again "\047 ] && [ \"$(cat \047" again "\047 2>/dev/null)\" != go ] && [ $c300x_wait -lt 120 ]; do"
            print "        sleep 1 &"
            print "        wait $!"
            print "        c300x_wait=$((c300x_wait + 1))"
            print "    done"
            print "    [ \"$(cat \047" again "\047 2>/dev/null)\" = go ] || { rm -f \047" again "\047; return 0; }"
            print "    rm -f \047" again "\047"
            print "    exec /usr/bin/env \"$0\""
            print "}"
            next
        }
        extra == "touch" && kind[FNR] == "start" {
            print "# c300x-swipe-threshold: a touch that moves less than 16 pixels is a tap"
            print "LD_PRELOAD=\047" touch "\047\"${LD_PRELOAD:+ $LD_PRELOAD}\" " $0
            next
        }
        extra == "qt5" && kind[FNR] == "start" {
            print "# c300x-qrc-overlay: display pages of the Home Assistant integration"
            print "c300x_boot=$(cat \047" bootid "\047 2>/dev/null)"
            print "if [ -f \047" lib "\047 ] && [ -f \047" rcc "\047 ] && { [ ! -e \047" rcc ".failed\047 ] || [ \"$(cat \047" rcc ".failed\047 2>/dev/null)\" != \"$c300x_boot\" ]; }; then"
            print "    c300x_start="
            print "    read c300x_start c300x_idle 2>/dev/null < \047" uptime "\047"
            print "    rm -f \047" errlog ".rc\047 \047" errlog ".fifo\047"
            print "    c300x_err=/dev/null"
            print "    if mkfifo -m 600 \047" errlog ".fifo\047 2>/dev/null; then"
            print "        c300x_err=\047" errlog ".fifo\047"
            print "        ( sh -c \047head -c 65536 > \"$0\"; exec cat > /dev/null\047 \047" errlog "\047 < \"$c300x_err\" > /dev/null 2>&1 & )"
            print "    fi"
            print "    { LD_PRELOAD=\047" lib "\047 C300X_QRC_OVERLAY=\047" rcc "\047 QML_DISABLE_DISK_CACHE=1 C300X_QRC_FAILED_ID=\"$c300x_boot\" ./bin/gui/BtClass 2> \"$c300x_err\"; echo $? > \047" errlog ".rc\047; } &"
            print "    wait $!"
            print "    c300x_rc=$(cat \047" errlog ".rc\047 2>/dev/null || echo 0)"
            print "    case $c300x_rc in 0|137|138|140|143) c300x_again; exit $c300x_rc ;; esac"
            print "    c300x_now="
            print "    read c300x_now c300x_idle 2>/dev/null < \047" uptime "\047"
            print "    c300x_start=${c300x_start%%.*} c300x_now=${c300x_now%%.*}"
            print "    case $c300x_start:$c300x_now in"
            print "        *[!0-9:]*|:*|*:) ;;"
            print "        *) [ $((c300x_now - c300x_start)) -lt 60 ] || exit $c300x_rc ;;"
            print "    esac"
            print "    printf \047%s\\n\047 \"$c300x_boot\" > \047" rcc ".failed\047"
            print "fi"
        }
        { print }
        kind[FNR] == "wait" { print "c300x_again" }
    ' "$1"
}

# Firmware 1.7.x and 2.0.x: the start script that restarts in place belongs to
# the display patch. 1: none is wanted, or the vendor's has another form.
qt4_wrapper_wanted() {
    [ -n "$(find "$1" -type f)" ] && [ -f "$(qt5_stock_wrapper)" ] || return 1
    wrapper_extra=
    [ ! -f "$1/HomeAssistant.qml" ] || wrapper_extra=touch
    wrapper_text "$(qt5_stock_wrapper)" "$wrapper_extra" > "$STAGING_DIR/wrapper"
}

qt4_touch_wanted() {
    qt4_wrapper_wanted "$1" && grep -q -F "$TOUCH_LIB" "$STAGING_DIR/wrapper"
}

# The start script laid over preloads the library when the patch wants it,
# and the library is the agent's. One that is not restarts the display.
qt4_touch_current() {
    if qt4_touch_wanted "$1"; then
        grep -q -F "$TOUCH_LIB" "$GUI_WRAPPER" 2>/dev/null \
            && "$AGENT_BIN" --display-touch library "$STAGING_DIR/touch.so" >/dev/null 2>&1 \
            && cmp -s "$STAGING_DIR/touch.so" "$TOUCH_LIB"
    else
        ! grep -q -F c300x-swipe-threshold "$GUI_WRAPPER" 2>/dev/null
    fi
}

qt4_wrapper_current() {
    if qt4_wrapper_wanted "$1"; then
        cmp -s "$STAGING_DIR/wrapper" "$GUI_WRAPPER"
    else
        [ ! -f "$GUI_WRAPPER" ] || cmp -s "$(qt5_stock_wrapper)" "$GUI_WRAPPER"
    fi
}

# Only with a restart of the display: a running start script keeps the file
# it opened, and the station's display check wants the one laid over.
qt4_write_wrapper() {
    if qt4_touch_wanted "$1" && ! "$AGENT_BIN" --display-touch library "$TOUCH_LIB" >/dev/null 2>&1; then
        printf 'Cannot write the display swipe threshold library: %s\n' "$TOUCH_LIB" >&2
        return 1
    fi
    if qt4_wrapper_current "$1"; then
        return 0
    fi
    if qt4_wrapper_wanted "$1"; then
        "$AGENT_BIN" --overlay put "$GUI_WRAPPER" "$STAGING_DIR/wrapper"
    else
        "$AGENT_BIN" --overlay drop "$GUI_WRAPPER"
    fi
}

# The station's own start script: in place, or beside the one laid over it.
qt5_stock_wrapper() {
    "$AGENT_BIN" --overlay stock "$GUI_WRAPPER" 2>/dev/null
}

qt5_wrapper_supported() {
    if ! qt5_original_wrapper_valid "$(qt5_stock_wrapper)"; then
        printf 'Unsupported display start script: %s\n' "$GUI_WRAPPER" >&2
        qt5_unsupported display_wrapper_unknown
        return 1
    fi
}

# The copy in RAM is gone after a start: made again before an action reads it.
qt5_view() {
    if [ "$QT5_DISPLAY" = "1" ] && [ ! -d "$GUI_DIR" ]; then
        sh "$0" qt5-prepare >/dev/null 2>&1 || true
    fi
}

qt5_prepare_or_report() {
    [ "$QT5_DISPLAY" = "1" ] || return 0
    rm -f "$QT5_UNSUPPORTED"
    if sh "$0" qt5-prepare >&2; then
        return 0
    fi
    [ -s "$QT5_UNSUPPORTED" ] || return 1
    json_status | sed 's/^{"ok":true/{"ok":false,"error":"display_unsupported"/'
    exit 0
}

# The restart worker and the Qt 5 preparation are no actions on firmware 1.7.x
# and 2.0.x. qt5-import stays: it only copies display files into GUI_DIR.
qt5_only_action() {
    [ "$QT5_DISPLAY" = "1" ] && return 0
    printf '{"ok":false,"available":false,"state":"invalid_action"}\n'
    exit 2
}

qt5_boot_id() {
    cat "$QT5_BOOT_ID" 2>/dev/null || true
}

qt5_failed_now() {
    if [ ! -e "$QT5_RCC.failed" ]; then
        return 1
    fi
    if [ ! -f "$QT5_RCC.failed" ]; then
        return 0
    fi
    [ "$(cat "$QT5_RCC.failed" 2>/dev/null)" = "$(qt5_boot_id)" ]
}

qt5_mark_failed() {
    mkdir -p "$(dirname "$QT5_RCC")" && qt5_boot_id > "$QT5_RCC.failed"
}

qt5_retry_action() {
    case "$ACTION" in
        apply|core-apply|star-suppress|star-default|media-user-label-apply) return 0 ;;
    esac
    return 1
}

qt5_overlay_state() {
    if qt5_failed_now; then
        printf 'failed\n'
    elif [ -s "$QT5_RCC" ] && [ -s "$QT5_OVERLAY_LIB" ] && [ -x "$GUI_WRAPPER" ] \
        && grep -q 'c300x-qrc-overlay' "$GUI_WRAPPER" 2>/dev/null; then
        printf 'active\n'
    elif [ -e "$QT5_RCC" ] || [ -e "$QT5_OVERLAY_LIB" ] \
        || grep -q 'c300x-qrc-overlay' "$GUI_WRAPPER" 2>/dev/null; then
        printf 'incomplete\n'
    else
        printf 'off\n'
    fi
}

# The vendor start script with the overlay ahead of the plain start. A display
# that ends with an error within a minute of starting with the overlay marks it
# failed for this boot and starts as shipped. The minute is counted on the
# uptime clock, which a time set at boot or by NTP does not move.
# Its error output, where Qt reports QML errors, goes through a FIFO to a log
# of at most 64 KB. The reader is no child of the start script: the fallback
# waits for the display program alone, not for every process that inherited
# its error output.
qt5_loop_wrapper_text() {
    wrapper_text "$(qt5_stock_wrapper)" qt5
}

qt5_original_wrapper_valid() {
    [ -x "$1" ] || return 1
    qt5_wrapper_result="$("$AGENT_BIN" --display-qt5 wrapper-check "$1" 2>/dev/null)" || return 1
    case "$qt5_wrapper_result" in
        *'"ok":true'*) return 0 ;;
        *) return 1 ;;
    esac
}

qt5_patch_files() {
    qt5_files=
    for rel in $MANAGED_FILES; do
        [ ! -f "$1/$rel" ] || qt5_files="$qt5_files $rel"
    done
}

# The files of a patch, back in Qt 5 form, as the display's resource file.
qt5_pack_resources() {
    qt5_patch_files "$1"
    qt5_result="$("$AGENT_BIN" --display-qt5 pack "$1" "$2" $qt5_files 2>/dev/null || true)"
    case "$qt5_result" in
        *'"ok":true'*) ;;
        *)
            printf 'Cannot write the display resource file: %s\n' "$qt5_result" >&2
            return 1
            ;;
    esac
}

# Kept as their changes to the display program's files and the agent's pages;
# the resource file in RAM is made from them.
qt5_keep_pages() {
    qt5_patch_files "$1"
    qt5_result="$("$AGENT_BIN" --display-qt5 keep "$QT5_VENDOR_DIR" "$1" "$QT5_RCC" $qt5_files 2>/dev/null || true)"
    case "$qt5_result" in
        *'"ok":true'*) ;;
        *)
            printf 'Cannot keep the display pages: %s\n' "$qt5_result" >&2
            return 1
            ;;
    esac
}

qt5_write_overlay() {
    qt5_result="$("$AGENT_BIN" --display-qt5 overlay "$1" 2>/dev/null || true)"
    case "$qt5_result" in
        *'"ok":true'*) ;;
        *)
            printf 'Cannot write the display preload library: %s\n' "$qt5_result" >&2
            return 1
            ;;
    esac
}

# What the display loads is made from these pages and not switched off.
qt5_current() {
    if [ -z "$(find "$1" -type f)" ]; then
        [ "$(qt5_overlay_state)" = "off" ] && [ ! -e "$QT5_RCC.failed" ]
        return
    fi
    if qt5_retry_action && qt5_failed_now; then
        return 1
    fi
    qt5_pack_resources "$1" "$STAGING_DIR/check.rcc" \
        && qt5_write_overlay "$STAGING_DIR/check.so" \
        && qt5_loop_wrapper_text > "$STAGING_DIR/check.sh" \
        && cmp -s "$STAGING_DIR/check.rcc" "$QT5_RCC" \
        && cmp -s "$STAGING_DIR/check.so" "$QT5_OVERLAY_LIB" \
        && cmp -s "$STAGING_DIR/check.sh" "$GUI_WRAPPER"
}

# Every file is replaced whole. The overlay counts as failed meanwhile, so a
# display that starts now starts as shipped.
qt5_write_patch() {
    qt5_mark_failed || return 1
    if [ -z "$(find "$1" -type f)" ]; then
        "$AGENT_BIN" --overlay drop "$GUI_WRAPPER" && qt5_keep_pages "$1" && rm -rf "$GUI_DIR" "$GUI_DIR.new" \
            && rm -f "$QT5_OVERLAY_LIB" "$QT5_RCC.failed"
        return
    fi
    rm -rf "$GUI_DIR.new" && cp -r "$STOCK_DIR" "$GUI_DIR.new" && cp -r "$1/." "$GUI_DIR.new/" \
        && rm -rf "$GUI_DIR" && mv "$GUI_DIR.new" "$GUI_DIR" || return 1
    qt5_keep_pages "$1" \
        && qt5_write_overlay "$QT5_OVERLAY_LIB" \
        && qt5_loop_wrapper_text > "$STAGING_DIR/wrapper" \
        && "$AGENT_BIN" --overlay put "$GUI_WRAPPER" "$STAGING_DIR/wrapper" || return 1
    [ "$QT5_KEEP_FAILED" = "1" ] || rm -f "$QT5_RCC.failed"
}

cleanup_staging() {
    rm -rf "$STAGING_DIR"
}

# A run the agent had to SIGKILL at its job deadline could not remove its
# staged files, and /tmp is in RAM. A later write removes those of runs that
# have ended; a run still going keeps its own. A PID another program got
# since then counts as ended.
# After three starts that never got the display running the station starts
# without the patches and keeps them off (overlay.h).
patches_held() {
    case "$("$AGENT_BIN" --overlay status 2>/dev/null)" in
        *'"held":true'*) return 0 ;;
    esac
    return 1
}

remove_ended_staging() {
    [ -z "${C300X_QML_STAGING_DIR:-}" ] || return 0
    for ended_dir in "${TMPDIR:-/tmp}"/c300x-qml-patch.*; do
        ended_pid="${ended_dir##*.}"
        case "$ended_pid" in ""|*[!0-9]*) continue ;; esac
        if [ "$ended_pid" != "$$" ] && ! script_running "$ended_pid"; then
            rm -rf "$ended_dir"
        fi
    done
}

# The files of the patch that is laid over now: those that are not the station's.
current_patch() {
    mkdir -p "$1"
    for rel in $MANAGED_FILES; do
        if [ ! -f "$GUI_DIR/$rel" ] || cmp -s "$STOCK_DIR/$rel" "$GUI_DIR/$rel" 2>/dev/null; then
            continue
        fi
        mkdir -p "$(dirname "$1/$rel")"
        cp -p "$GUI_DIR/$rel" "$1/$rel"
    done
}

# An action changes a copy of the patch; publish_patch lays it over at once.
begin_patch() {
    cleanup_staging
    trap cleanup_staging EXIT
    current_patch "$STAGING_DIR/previous"
    cp -r "$STAGING_DIR/previous" "$STAGING_DIR/next"
    PATCH_OUTPUT_DIR="$STAGING_DIR/next"
    case "$ACTION" in
        apply|restore)
            # Do not refresh pages of the outgoing profile, even on a downgrade.
            remove_from_patch $FEATURE_PATCH_FILES
            ;;
    esac
    # The pages the patch adds are the agent's as it has them now: an agent
    # update may have replaced them since they were laid over.
    for rel in $MANAGED_FILES; do
        if [ -f "$PATCH_OUTPUT_DIR/$rel" ] && [ ! -f "$STOCK_DIR/$rel" ]; then
            copy_generated_file "$rel" || return 1
        fi
    done
}

remove_from_patch() {
    for rel do
        rm -f "$PATCH_OUTPUT_DIR/$rel"
    done
}

count_changed_files() {
    changed_count=0
    for rel in $MANAGED_FILES; do
        wanted="$STAGING_DIR/next/$rel"
        active="$STAGING_DIR/previous/$rel"
        # A page that came out as it is in the firmware is no patch.
        ! cmp -s "$wanted" "$STOCK_DIR/$rel" 2>/dev/null || rm -f "$wanted"
        if [ -f "$wanted" ] || [ -f "$active" ]; then
            cmp -s "$wanted" "$active" 2>/dev/null || changed_count=$((changed_count + 1))
        fi
    done
}

display_current() {
    if [ "$QT5_DISPLAY" = "1" ]; then
        qt5_current "$STAGING_DIR/next"
    else
        # Rebuild an existing overlay with per-file links even when the
        # pages themselves are unchanged. The picker needs regular files.
        for background in "$GUI_DIR"/images/background/*; do
            [ ! -L "$background" ] || return 1
        done
        qt4_touch_current "$STAGING_DIR/next"
    fi
}

write_patch() {
    if [ "$QT5_DISPLAY" = "1" ]; then
        gui_writing_begin
        write_rc=0
        qt5_write_patch "$1" || write_rc=1
        gui_writing_end
        return "$write_rc"
    fi
    "$AGENT_BIN" --overlay put-tree "$GUI_DIR" "$1" && qt4_write_wrapper "$1"
}

# Pages from before that the agent has no more, after an update, are kept
# nowhere: the station's own pages then, which always start.
original_pages() {
    printf 'The display files from before are gone with an agent update; the original pages are back\n' >&2
    if [ "$QT5_DISPLAY" = "1" ]; then
        mkdir -p "$STAGING_DIR/none" && write_patch "$STAGING_DIR/none"
    else
        "$AGENT_BIN" --overlay drop "$GUI_DIR"
    fi
}

write_previous() {
    QT5_KEEP_FAILED="$QT5_WAS_FAILED"
    previous_rc=0
    if ! write_patch "$STAGING_DIR/previous"; then
        printf 'The display files from before could not be laid over again\n' >&2
        original_pages || return 1
        previous_rc=1
    fi
    if [ "$RELOAD_STARTED" = "1" ] && ! reload_gui; then
        printf 'The display files from before are back, but the display did not restart\n' >&2
    fi
    return "$previous_rc"
}

# The agent's SIGTERM at the job deadline: what is not confirmed goes back.
# 130 tells the agent that the display is as it was before.
abort_write() {
    trap : HUP INT TERM
    WRITE_ABORTED=1
    write_rc=131
    if write_previous; then
        write_rc=130
    fi
    rm -f "$WRITE_NOTE"
    exit "$write_rc"
}

publish_patch() {
    count_changed_files
    if display_current && [ "$changed_count" = "0" ]; then
        cleanup_staging
        return 0
    fi
    QT5_WAS_FAILED=0
    QT5_KEEP_FAILED=0
    if [ "$QT5_DISPLAY" = "1" ] && qt5_failed_now; then
        QT5_WAS_FAILED=1
        qt5_retry_action || QT5_KEEP_FAILED=1
    fi
    RELOAD_STARTED=0
    trap abort_write HUP INT TERM
    printf '%s %s\n' "$$" "$QT5_KEEP_FAILED" > "$WRITE_NOTE"
    if ! write_patch "$STAGING_DIR/next"; then
        write_previous || true
        rm -f "$WRITE_NOTE"
        return 1
    fi
    RELOAD_STARTED=1
    if ! reload_gui; then
        GUI_RELOAD_FAILED=1
        write_previous || true
    fi
    # The first patch laid over the display files moves the original ones aside.
    [ "$QT5_DISPLAY" = "1" ] || find_stock_pages
    trap 'exit 131' HUP INT TERM
    rm -f "$WRITE_NOTE"
    cleanup_staging
}

# A write that was killed leaves its note. What it laid over is whole; only
# the display may still show the files from before, or not run at all.
recover_write() {
    [ -f "$WRITE_NOTE" ] || return 0
    read -r write_pid QT5_KEEP_FAILED < "$WRITE_NOTE" || return 0
    ! script_running "$write_pid" || return 0
    if [ "$QT5_DISPLAY" = "1" ]; then
        # Killed between the two steps that replace the folder: it is whole.
        if [ ! -d "$GUI_DIR" ] && [ -d "$GUI_DIR.new" ]; then
            mv "$GUI_DIR.new" "$GUI_DIR"
        fi
        begin_patch
        write_patch "$STAGING_DIR/next" || return 1
        cleanup_staging
    fi
    reload_gui || return 1
    rm -f "$WRITE_NOTE"
}

core_pages() {
    patch_event_manager
    copy_generated_file "C300XRingerControl.qml"
    copy_generated_file "js/c300x_ringer.js"
}

feature_pages() {
    patch_home_page
    patch_memo_page
    patch_general_settings
    for copy_rel in $GENERATED_FEATURE_FILES; do
        if profile_needs_file "$copy_rel"; then
            copy_generated_file "$copy_rel"
        fi
    done
    patch_main_app
}

# The label of an earlier version is made again along with the other pages.
renew_media_user_label() {
    if media_user_label_partial_present && ! media_user_label_current; then
        patch_call_block_popup
    fi
}

station_ui_port() {
    port=${C300X_QML_UI_PORT-}
    if [ -z "$port" ]; then
        # Direct installs are not children of the running agent. Ask the native
        # config parser for its effective listener, never copy config into QML.
        config="${AGENT_BIN%/*}/config.json"
        if [ -f "$config" ]; then
            diagnosis="$("$AGENT_BIN" --config "$config" --diagnose-startup)" || return 1
            port="$(printf '%s\n' "$diagnosis" | sed -n 's/^    "ui_port": \([0-9][0-9]*\),$/\1/p')"
        else
            port=8090
        fi
    fi
    case "$port" in ""|0*|*[!0-9]*) echo "Invalid station UI port" >&2; return 1 ;; esac
    [ "${#port}" -le 5 ] && [ "$port" -le 65535 ] || return 1
    printf '%s\n' "$port"
}

patch_main_app() {
    output_dir="$PATCH_OUTPUT_DIR"
    main_app="$output_dir/MainApp.qml"
    source_main_app="$STOCK_DIR/MainApp.qml"
    temp_file="$output_dir/MainApp.qml.tmp.$$"
    stock_page "MainApp.qml"
    mkdir -p "$output_dir"
    cp -p "$source_main_app" "$main_app"
    ui_port="$(station_ui_port)"
    awk -v port="$ui_port" -v mode="$DISPLAY_MODE" -v at="$PAGE_AT" "$AT_BEGIN"'
        kind[FNR] == "imports" {
            print
            print "import \"js/c300x_ha.js\" as C300XPreferencesApi"
            print "import \"js/c300x_i18n.js\" as C300XPreferencesText"
            next
        }
        mode != "app" && kind[FNR] == "memo_page" {
            print
            if (mode == "qml") print "            alarmPage,"
            print "            haPage,"
            next
        }
        mode != "app" && kind[FNR] == "settings_loader" {
            if (mode == "qml") {
                print "    PageLoader {"
                print "        id: alarmPage"
                print "        sourceUrl: \"Alarm.qml\""
                print "    }"
                print ""
            }
            print "    PageLoader {"
            print "        id: haPage"
            print "        sourceUrl: \"" (mode == "qml" ? "HomeAssistant.qml" : "C300XRenderer.qml") "\""
            print "    }"
            print ""
            print
            next
        }
        kind[FNR] == "root" {
            print
            print "    C300XAlerts {"
            print "        id: c300xAlerts"
            print "        anchors.fill: parent"
            print "        panelLaunch: true"
            if (mode == "renderer") {
                print "        onPanelRequested: {"
                print "            c300xDisplayPreferences.rendererAlarm = false"
                print "            c300xAlerts.showAllowedSmartHome()"
                print "        }"
            } else print "        onPanelRequested: homePage.c300xOpenPanel(true)"
            print "        z: 1000"
            print "        property variant activePage: tabView.current"
            print "        onActivePageChanged: userInteraction()"
            allowed = mode == "app" ? "activePage !== homePage" : "(activePage !== homePage && activePage !== haPage)"
            print "        blocked: typeof eventManager === \"undefined\" || eventManager.c300xCallActive === undefined || eventManager.c300xCallActive || eventManager.c300xRinging || !global.guiReadyToReceiveCalls || " allowed
            print "    }"
            print "    Item {"
            print "        id: c300xDisplayPreferences"
            if (mode != "qml") print "        property string c300xDisplayMode: \"" mode "\""
            if (mode == "renderer") print "        property bool rendererAlarm: false"
            print "        property string uiBaseUrl: \"http://127.0.0.1:" port "\""
            print "        property bool feedbackEnabled: true"
            print "        property string bridgeProblem: \"\""
            print "        property bool bridgeShown: true"
            print "        property bool openIntegration: false"
            print "        property bool ready: false"
            print "        property bool busy: false"
            print "        property bool stopped: false"
            print "        property bool touchToneEnabled: global.beepEnabled"
            print "        property bool applyingTouchTone: false"
            print "        property bool touchToneReportAgain: false"
            print "        property alias touchToneRetry: c300xTouchToneRetry"
            print "        property alias touchToneReportDeadline: c300xTouchToneDeadline"
            print "        function setTouchTone(value) { global.beepEnabled = value }"
            print "        onTouchToneEnabledChanged: if (!applyingTouchTone && !stopped) c300xTouchToneReport.restart()"
            print "        property string errorKey: \"\""
            print "        property string label: C300XPreferencesText.text(trsl.language, errorKey || \"ha_feedback_colors\") + trsl.empty"
            print "        property alias deadline: c300xPreferencesDeadline"
            print "        function load() { C300XPreferencesApi.loadDisplayPreferences(c300xDisplayPreferences) }"
            print "        function setFeedbackEnabled(value) { C300XPreferencesApi.saveDisplayPreferences(c300xDisplayPreferences, value) }"
            print "        Timer {"
            print "            id: c300xPreferencesDeadline"
            print "            interval: 5000"
            print "            repeat: false"
            print "            onTriggered: C300XPreferencesApi.cancelDisplayPreferences(c300xDisplayPreferences)"
            print "        }"
            print "        Timer {"
            print "            id: c300xTouchToneRetry"
            print "            interval: 30000"
            print "            onTriggered: C300XPreferencesApi.watchTouchTone(c300xDisplayPreferences)"
            print "        }"
            print "        Timer {"
            print "            id: c300xTouchToneReport"
            print "            interval: 0"
            print "            onTriggered: C300XPreferencesApi.reportTouchTone(c300xDisplayPreferences)"
            print "        }"
            print "        Timer {"
            print "            id: c300xTouchToneDeadline"
            print "            interval: 5000"
            print "            onTriggered: C300XPreferencesApi.retryTouchTone(c300xDisplayPreferences)"
            print "        }"
            print "        Component.onCompleted: { load(); C300XPreferencesApi.watchTouchTone(c300xDisplayPreferences) }"
            print "        Component.onDestruction: {"
            print "            stopped = true"
            print "            C300XPreferencesApi.cancelDisplayPreferences(c300xDisplayPreferences)"
            print "            C300XPreferencesApi.stopTouchTone(c300xDisplayPreferences)"
            print "        }"
            print "    }"
            next
        }
        { print }
    ' "$source_main_app" > "$temp_file"
    mv "$temp_file" "$main_app"
}

# A C100X has no Display patch and its display program cannot be restarted:
# everything but the status is refused there or when the markers disagree.
action_refused() {
    [ "$ACTION" = "status" ] && return 1
    [ "$DEVICE_DISPLAY" = "qt5_ondisk" ] || [ "$DEVICE_MODEL_CHECK" = "mismatch" ]
}

if action_refused; then
    printf '{"ok":false,"available":false,"state":"unsupported_display"}\n'
    exit 3
fi

GUI_RELOAD_FAILED=0
case "$ACTION" in
    apply|core-apply|star-suppress|star-default|media-user-label-apply|restore|core-restore|media-user-label-restore)
        # A write could not be laid over and would fall back to the original
        # pages: the kept patch stays for the start that lays it over again.
        if patches_held; then
            printf 'The station runs without the integration'"'"'s changes; the display changes wait until it starts with them again\n' >&2
            exit 1
        fi
        if [ -z "$STOCK_DIR" ]; then
            printf 'The original display files cannot be read\n' >&2
            exit 1
        fi
        remove_ended_staging
        trap 'exit 130' HUP INT TERM
        ;;
esac
case "$ACTION" in
    status|recover|restore|core-restore|media-user-label-restore) qt5_view ;;
esac

case "$ACTION" in
    status)
        json_status
        ;;
    recover)
        # The agent runs this at every start and reads no answer. Only the
        # Qt 5 status does something: it takes up a waiting restart.
        trap abort_reload HUP INT TERM
        recover_write || true
        trap - HUP INT TERM
        if [ "$QT5_DISPLAY" = "1" ]; then
            json_status
        else
            printf '{"ok":true,"available":true}\n'
        fi
        ;;
    apply)
        qt5_prepare_or_report
        DISPLAY_MODE="${C300X_QML_DISPLAY_MODE-$(installed_display_mode)}"
        case "$DISPLAY_MODE" in
            qml|app|renderer) ;;
            *) echo "Invalid display mode" >&2; exit 1 ;;
        esac
        begin_patch
        core_pages
        feature_pages
        renew_media_user_label
        publish_patch
        json_write_status
        ;;
    core-apply|star-suppress|star-default)
        qt5_prepare_or_report
        begin_patch
        core_pages
        renew_media_user_label
        publish_patch
        json_write_status
        ;;
    media-user-label-apply)
        qt5_prepare_or_report
        begin_patch
        patch_call_block_popup
        publish_patch
        json_write_status
        ;;
    restore)
        begin_patch
        publish_patch
        json_write_status
        ;;
    core-restore)
        begin_patch
        remove_from_patch $CORE_PATCH_FILES
        publish_patch
        json_write_status
        ;;
    media-user-label-restore)
        begin_patch
        remove_from_patch $MEDIA_USER_LABEL_FILES
        publish_patch
        json_write_status
        ;;
    reload)
        trap abort_reload HUP INT TERM
        reload_gui
        trap - HUP INT TERM
        json_status
        ;;
    gui-worker)
        qt5_only_action
        gui_worker
        ;;
    qt5-import)
        qt5_import "${2:?}"
        json_status
        ;;
    qt5-prepare)
        qt5_only_action
        qt5_prepare
        qt5_wrapper_supported
        ;;
    *)
        printf '{"ok":false,"available":false,"state":"invalid_action"}\n'
        exit 2
        ;;
esac
