.pragma library

function callLevels(audio, outdoor, indoor, command) {
    var result = command ? "&call_id=" + command.id : ""
    function level(key, type) {
        if (typeof type !== "number" || type < 0 || outdoor === indoor) return ""
        try {
            var value = audio.getVolume(type)
            if (!valid(value)) return ""
            if (command && command.call_volume === key && validStep(command.value) &&
                    command.muted === undefined && command.volume === undefined) {
                audio.setVolume(type, command.value * 10)
                value = audio.getVolume(type)
            }
            return valid(value) ? "&" + key + "=" + (value / 10) : ""
        } catch (error) { return "" }
    }
    function validStep(value) {
        return typeof value === "number" && value >= 0 && value <= 10 && value % 1 === 0
    }
    function valid(value) {
        return typeof value === "number" && validStep(value / 10)
    }
    return result + level("outdoor_call_volume", outdoor) + level("indoor_call_volume", indoor)
}

function create(owner) {
    var pending = null
    var lastId = ""
    function stop() {
        var request = pending
        pending = null
        if (request) { request.onreadystatechange = function() {}; request.abort() }
    }
    function start(completed, muted, volume, callCommand) {
        if (pending || owner.stopped || !owner.running || owner.blocked) return
        var request = new XMLHttpRequest()
        pending = request
        request.onreadystatechange = function() {
            if (request.readyState !== 4 || pending !== request) return
            pending = null
            if (owner.stopped || !owner.running || owner.blocked) return
            try {
                var data = request.status === 200 && request.responseText.length <= 1024
                    ? JSON.parse(request.responseText) : null
                if (data && data.ok === true && typeof data.id === "string" && /^[0-9a-f]{32}$/.test(data.id)
                    && data.id !== lastId && typeof data.expires === "number"
                    && isFinite(data.expires) && Date.now() < data.expires) {
                    if (typeof data.call_volume === "string") {
                        lastId = data.id
                        start(null, null, null, data)
                        return
                    }
                    var hasMute = typeof data.muted === "boolean"
                    var hasVolume = typeof data.volume === "number" && data.volume >= 0
                        && data.volume <= 10 && data.volume % 1 === 0
                    if ((!hasMute && !hasVolume) || (!hasMute && data.muted !== undefined)
                        || (!hasVolume && data.volume !== undefined)) { owner.reconnectRinger(); return }
                    lastId = data.id
                    var readMute = hasMute ? owner.setMuted(data.muted) : undefined
                    var applyVolume = hasVolume && (!hasMute || readMute === data.muted)
                    start(data.id, readMute, applyVolume ? owner.setRingVolume(data.volume) : undefined)
                    return
                }
            } catch (error) {}
            owner.reconnectRinger()
        }
        try {
            var url = owner.uiBaseUrl + "/ui/ringer/next?volume_sync=" + (owner.ringVolumeType >= 0 ? "1" : "0")
            url += callLevels(owner.vendor && owner.vendor.audioState, owner.outdoorVolumeType,
                              owner.indoorVolumeType, callCommand)
            if (completed) url += "&completed=" + completed
            if (completed && typeof muted === "boolean") url += "&muted=" + (muted ? "1" : "0")
            if (completed && typeof volume === "number") url += "&volume=" + volume
            request.open("GET", url, true)
            request.setRequestHeader("X-C300X-GUI", "ringer-v1")
            request.send()
        } catch (error) {
            stop()
            owner.reconnectRinger()
        }
    }
    return {start: start, stop: stop}
}
