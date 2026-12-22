import QtQuick 1.1
import BtClass 1.0
import "js/c300x_ringer.js" as Ringer

Item {
    id: control
    property string uiBaseUrl: ""
    property bool stopped: false

    function waitForCommand(completed, muted, pictureReply, volume, callCommand) {
        if (stopped || !uiBaseUrl || Ringer.currentRequest())
            return
        var request = new XMLHttpRequest()
        Ringer.setRequest(request)
        request.onreadystatechange = function() {
            if (request.readyState !== XMLHttpRequest.DONE || stopped || Ringer.currentRequest() !== request)
                return
            Ringer.setRequest(null)
            if (request.status === 200) {
                try {
                    var command = JSON.parse(request.responseText)
                    if (command.ok === true && typeof command.id === "string" &&
                            /^[0-9a-f]{32}$/.test(command.id) &&
                            typeof command.expires === "number" &&
                            new Date().getTime() < command.expires) {
                        if (typeof command.call_volume === "string") {
                            waitForCommand(null, null, null, null, command)
                            return
                        }
                        if (typeof command.picture === "string") {
                            var page = typeof videocallPage !== "undefined" && videocallPage.item
                            var source = page && page.callObj
                            waitForCommand(null, false, Ringer.pictureReply(command, source))
                            return
                        }
                        var hasMute = typeof command.muted === "boolean"
                        var hasVolume = typeof command.volume === "number" &&
                            command.volume >= 0 && command.volume <= 10 && command.volume % 1 === 0
                        if ((!hasMute && !hasVolume) || (!hasMute && command.muted !== undefined) ||
                                (!hasVolume && command.volume !== undefined)) { reconnect.start(); return }
                        var readVolume
                        var readMute
                        if (hasMute) {
                            if (command.muted)
                                global.audioState.enableState(AudioState.RingtoneMute)
                            else
                                global.audioState.disableState(AudioState.RingtoneMute)
                            readMute = global.audioState.isStateEnabled(AudioState.RingtoneMute)
                        }
                        if (hasVolume && (!hasMute || readMute === command.muted)) {
                            global.audioState.setVolume(AudioState.RingtoneVolume, command.volume * 10)
                            var percent = global.audioState.getVolume(AudioState.RingtoneVolume)
                            readVolume = typeof percent === "number" ? percent / 10 : -1
                            if (readVolume === command.volume && !Ringer.syncRingSlider(
                                    typeof settingsPage !== "undefined" && settingsPage.item, percent)) readVolume = -1
                        }
                        waitForCommand(command.id, readMute, null, readVolume)
                        return
                    }
                } catch (error) {}
            }
            reconnect.start()
        }
        var url = uiBaseUrl + "/ui/ringer/next?picture=1&volume_sync=1"
        url += Ringer.callLevels(global.audioState, AudioState.VdeCallVolume,
                                 AudioState.IntercomCallVolume, callCommand)
        if (pictureReply) url += pictureReply
        if (completed)
            url += "&completed=" + completed
        if (completed && typeof muted === "boolean") url += "&muted=" + (muted ? "1" : "0")
        if (completed && typeof volume === "number") url += "&volume=" + volume
        request.open("GET", url, true)
        request.setRequestHeader("X-C300X-GUI", "ringer-v1")
        request.send()
    }

    Timer {
        id: reconnect
        interval: 30000
        repeat: false
        onTriggered: control.waitForCommand()
    }

    Component.onCompleted: waitForCommand()
    Component.onDestruction: {
        stopped = true
        reconnect.stop()
        Ringer.abort()
    }
}
