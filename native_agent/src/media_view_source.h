#ifndef C300X_MEDIA_VIEW_SOURCE_H
#define C300X_MEDIA_VIEW_SOURCE_H

#include <stddef.h>

#include "c300x_agent.h"
#include "video_rtsp.h"

/* The running view as status JSON: null when no view runs that a connection
 * could join, else {"source":<path>,"fixed":<bool>}. source is the fixed
 * path (/outdoor-units/<id>/video, /cameras/<id>/video) whose connection
 * joins the view, null when none or more than one does (never a guess);
 * fixed: a fixed path owns the view; station_joins: a station-path start
 * joins it and only listens rather than ending it.
 * Returns 0 when out is too small (it then holds null). */
int c300x_view_source_json(const struct c300x_config *config, const struct c300x_video_status *status,
                           char *out, size_t out_len);

#endif
