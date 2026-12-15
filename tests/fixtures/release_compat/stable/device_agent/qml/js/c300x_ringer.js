var pendingRequest = null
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
