#ifndef C300X_ANSWERING_SCOPE_H
#define C300X_ANSWERING_SCOPE_H

#include "c300x_agent.h"
#include "http_request.h"

#include <stddef.h>

#define C300X_ANSWERING_UNSUPPORTED_MODEL "answering_machine_unsupported_model"

/* The C100X offers no answering machine and no memos: it records no video
 * messages or voice memos and shows no text memos. One rule,
 * c300x_device_answering_machine(): capabilities report all of them
 * unsupported there, the agent watches none of their folders, and their
 * routes answer 409. */
int c300x_answering_capabilities_json(const struct c300x_config *config, char *out, size_t len);

/* On a C100X, answer 409 for the answering-machine, memo list, voice-memo
 * audio, text memo create and memo delete routes before any device I/O.
 * Returns 1 when it answered. */
int c300x_answering_route_refused(int client_fd, const struct request *request);

#endif
