.pragma library

function create(owner) {
    var pending = null
    var lastId = ""
    function stop() {
        var request = pending
        pending = null
        if (request) { request.onreadystatechange = function() {}; request.abort() }
    }
    function start(completed, muted, volume) {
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
            var url = "http://127.0.0.1:8090/ui/ringer/next?volume_sync=" + (owner.ringVolumeType >= 0 ? "1" : "0")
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
