#ifndef C300X_UNIT_MEDIA_H
#define C300X_UNIT_MEDIA_H

#include <stddef.h>

#include "outdoor_units.h"

/* Whether an outdoor unit has a camera. The station stores it nowhere: its
 * display and bt_answering_machine take it per call from the mode of the bus
 * frames (4 audio and video, 2 audio only) and accept a SIP view with video
 * only for mode 4. The agent keeps what it learned, per unit id, in the file
 * "outdoor-units-media" next to "outdoor-units-seen": one "<id> <0|1>" line
 * per unit. A unit without a line is unknown (-1). */
#define C300X_UNIT_MEDIA_FILE "outdoor-units-media"

int c300x_view_targets_station(const char *own, const char *target, size_t length);

/* 1 for a frame that tells a unit's media, with its where and *video:
 * a ring's caller frame *8*9#1#<4|2>*<where>##, and mode 2 in a view frame
 * of this station, own its internal unit (*8*1#5#2#<where>*<own>##). The
 * view frames of other indoor units and the caller frame of a view, which
 * names no indoor unit, tell nothing: another unit may view a unit with a
 * camera with audio only. Mode 4 of a view is what the station asked for,
 * not what the unit has. */
int c300x_unit_media_frame(const char *frame, const char *own, int *video, char *where, size_t where_len);
/* -1 unknown, 0 no camera, 1 a camera. */
int c300x_unit_media_get(const char *path, const char *unit);
/* Keeps video (0 or 1) for the unit; 1 when that changed the file. Safe from
 * any thread: the file is the only state. */
int c300x_unit_media_learn(const char *path, const char *unit, int video);
/* A confirmed caller's audio-only SIP leg can fill an unknown capability,
 * but cannot overrule an addressed frame or an answer to a fixed-unit view. */
int c300x_unit_media_learn_ring_audio(const char *path, const char *unit);
/* Sets every unit's video from the file. */
void c300x_unit_media_apply(struct c300x_outdoor_units *units, const char *path);
const char *c300x_unit_media_json(int video);

#endif
