#ifndef C300X_HTTP_PANEL_H
#define C300X_HTTP_PANEL_H

#include "http_request.h"
#include "livecam.h"

struct c300x_announce;
struct c300x_call_hub;
int c300x_panel_upgrade(const struct request *request, const char *protocol);
int c300x_http_panel_audio(struct c300x_announce *sound, const struct c300x_livecam *livecam,
    struct c300x_call_hub *calls, int fd, const struct request *request);
void c300x_panel_audio_tick(struct c300x_announce *sound, const struct c300x_panel *panel);

/* /api/v1/panel...: Home Assistant uploads the panel, switches it on and runs
 * a session. Nonzero: answered, or the panel has taken the socket (see
 * c300x_panel_owns). */
int c300x_http_panel_route(struct c300x_livecam *livecam, int fd, const struct request *request);
/* /ui/panel/...: the display asks for the panel and watches it. Loopback only. */
int c300x_http_panel_ui(struct c300x_livecam *livecam, int fd, const struct request *request, int loopback);

#endif
