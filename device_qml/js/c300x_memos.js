.pragma library

var BASE_URL = "http://127.0.0.1:8090"
var connections = []
var notificationGeneration = 0

function useBaseUrl(url) {
    if (typeof url === "string" && /^http:\/\/127\.0\.0\.1:[0-9]{1,5}$/.test(url)) BASE_URL = url
}

function syncMemoModel(pageItem, textMemoType, callback) {
    useBaseUrl(pageItem.uiBaseUrl)
    syncMemoObjectModel(pageItem.model, textMemoType, callback)
}

function syncMemoObjectModel(model, textMemoType, callback) {
    getJson("/ui/memos", function(data) {
        syncObjectModel(model, data, textMemoType)
        if (callback) {
            callback(true, data)
        }
    }, function() {
        if (callback) {
            callback(false, null)
        }
    })
}

function syncHomeNotifications(pageItem, callback) {
    if (pageItem) useBaseUrl(pageItem.uiBaseUrl)
    var generation = ++notificationGeneration
    var pending = 2
    var success = true

    function current() {
        return pageItem && generation === notificationGeneration
    }

    function done(ok) {
        success = success && ok
        pending--
        if (pending === 0 && callback && current()) callback(success)
    }

    getJson("/ui/answering-machine/messages", function(data) {
        if (current()) pageItem.externalUnreadMessages = unreadCountFromData(data)
        done(true)
    }, function() {
        if (current()) pageItem.externalUnreadMessages = -1
        done(false)
    })
    getJson("/ui/memos", function(data) {
        if (current()) pageItem.externalUnreadMemos = unreadCountFromData(data)
        done(true)
    }, function() {
        if (current()) pageItem.externalUnreadMemos = -1
        done(false)
    })
}

function cancelHomeNotifications() {
    notificationGeneration += 1
}

function unreadCountFromData(data) {
    if (!data || data.ok === false || data.available === false || typeof data.unread !== "number") {
        return -1
    }
    return data.unread
}

function syncObjectModel(model, data, textMemoType) {
    if (!model || !model.binder || !data || data.ok !== true || data.available !== true) {
        return
    }
    var deleted = idSet(data.deleted)
    var known = memoSet(data.memos)
    for (var index = model.count - 1; index >= 0; index--) {
        var itemObject = model.binder.getObject(index)
        var key = memoObjectKey(itemObject, textMemoType)
        if (key !== "" && deleted[key] === true && known[key] !== true) {
            model.remove(itemObject)
        }
    }
}

function idSet(items) {
    var ids = {}
    if (!items || items.length === undefined) {
        return ids
    }
    for (var index = 0; index < items.length; index++) {
        if (typeof items[index] === "string") {
            ids[items[index]] = true
        }
    }
    return ids
}

function memoSet(items) {
    var known = {}
    if (!items || items.length === undefined) {
        return known
    }
    for (var index = 0; index < items.length; index++) {
        if (items[index] && items[index].id) {
            known[String(items[index].id)] = true
        }
    }
    return known
}

function memoObjectKey(itemObject, textMemoType) {
    if (!itemObject || itemObject.messageId === undefined) {
        return ""
    }
    var kind = itemObject.type === textMemoType ? "text" : "voice"
    return kind + "/memo_" + itemObject.messageId
}

function getJson(path, callback, errorCallback) {
    cleanupConnections()
    var xhr = new XMLHttpRequest()
    connections.push(xhr)
    xhr.startTime = Date.now()
    xhr.onreadystatechange = function() {
        if (xhr.readyState === 4) {
            removeConnection(xhr)
            if (xhr.status === 200) {
                try {
                    callback(JSON.parse(xhr.responseText))
                } catch (error) {
                    errorCallback("Invalid JSON")
                }
            } else {
                errorCallback("API error: " + xhr.status)
            }
        }
    }
    xhr.open("GET", BASE_URL + path)
    xhr.send()
}

function removeConnection(xhr) {
    var index = connections.length
    while (index--) {
        if (connections[index] === xhr) {
            connections.splice(index, 1)
            return
        }
    }
}

function cleanupConnections() {
    var pending = connections.slice(0)
    var index = pending.length
    while (index--) {
        var request = pending[index]
        if (Date.now() - request.startTime > 3000) {
            if (request.readyState < 4) request.abort()
            removeConnection(request)
        }
    }
}
