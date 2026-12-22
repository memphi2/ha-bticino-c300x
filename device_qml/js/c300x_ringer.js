// Deliberately not a shared library: each QML control owns its request.
// Qt4 QVariant conversion would discard the XHR wrapper and its methods.
var pendingRequest = null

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

function syncRingSlider(settings, percent) {
    if (!settings) return true
    if (settings.objectName !== "pageBackgroundSettings") return false
    var loader = null
    for (var i = 0; i < settings.children.length; ++i) {
        var child = settings.children[i]
        if (child._pageName !== "RingtoneChoice" ||
                !/(^|\/)Components\/Settings\/RingtoneChoice\.qml$/.test(String(child.sourceUrl))) continue
        if (loader) return false
        loader = child
    }
    if (!loader) return false
    if (!loader.item) return true
    var slider = null
    var items = loader.item.children
    for (var j = 0; j < items.length; ++j) {
        if (typeof items[j].volumePercentage !== "number" || typeof items[j].startPreview !== "function") continue
        if (slider) return false
        slider = items[j]
    }
    if (!slider) return false
    if (slider.volumePercentage !== percent) slider.volumePercentage = percent
    return slider.volumePercentage === percent
}

// Run only on an explicit request, against the stock video page's current call.
function pictureReply(command, source) {
    var result = "&picture_id=" + command.id
    if (!source || !source.callInProgress) return result
    var key = command.picture
    if (key !== "read") {
        var value = command.value
        if (typeof value !== "number" || value < 0 || value > 100 || value % 10 !== 0)
            return result
        if (key === "brightness") source.brightness = value
        else if (key === "contrast") source.contrast = value
        else if (key === "saturation") source.color = value
        else return result
    }
    return result + "&brightness=" + source.brightness + "&contrast=" + source.contrast +
        "&saturation=" + source.color
}

function currentRequest() {
    return pendingRequest
}

function setRequest(request) {
    pendingRequest = request
}

function abort() {
    var request = pendingRequest
    pendingRequest = null
    if (request) {
        request.onreadystatechange = function() {}
        request.abort()
    }
}
