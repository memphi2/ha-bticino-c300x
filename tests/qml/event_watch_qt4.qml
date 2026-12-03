import QtQuick 1.1
import "../../device_qml/js/c300x_ha.js" as Api

Item {
    id: home
    property string uiBaseUrl: "http://127.0.0.1:18125"
    property alias eventRetryTimer: retry
    property variant seen: []
    Timer { id: retry; repeat: false; onTriggered: Api.retryEventWatch() }
    Item { id: other }
    function note(event) {
        var list = seen
        list.push(event.topic)
        seen = list
    }
    function check(ok, what) { if (!ok) throw new Error("event watch: " + what) }
    Component.onCompleted: {
        Api.startEventWatch(note, home, ["memos"])
        check(Api.baseUrl() === "http://127.0.0.1:18125", "the owner's port")
        var first = Api.eventRequest
        check(first !== null && Api.eventWatchActive(home), "started for its owner")
        check(!Api.eventWatchActive(other), "another page does not own it")
        Api.startEventWatch(note, home, ["memos"])
        check(Api.eventRequest === first, "a second start of the same page keeps the request")
        Api.stopEventWatch(other)
        check(Api.eventWatchActive(home), "another page cannot stop it")
        Api.failEventWatch(other)
        check(Api.eventRequest === first && !retry.running, "another page cannot fail it")
        Api.failEventWatch(home)
        check(seen.length === 1 && seen[0] === "connection.error", "the page is told")
        check(retry.running && retry.interval === 1000 && Api.eventRequest === null, "the page's timer retries")
        check(Api.eventWatchActive(home), "still the page's watch while it waits")
        Api.stopEventWatch(home)
        check(!retry.running && !Api.eventWatchActive(home) && !Api.eventWatching, "stopped with its timer")
        Api.startEventWatch(note, other, ["alarm"])
        Api.failEventWatch(other)
        check(!Api.eventWatching && seen.length === 2, "a page without a timer is told and restarts itself")
        console.log("QT4_EVENT_WATCH_PASS")
    }
}
