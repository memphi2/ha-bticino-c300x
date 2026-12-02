#ifndef C300X_VIEW_START_FAILURE_H
#define C300X_VIEW_START_FAILURE_H

#include <stddef.h>

struct c300x_config;
struct c300x_video;

/* The outdoor unit at the dialed address did not answer the station's view
 * request: bt_answering_machine sends *8*4#1<own>*<DEVADDR>## for the
 * INVITE, waits 1.9 s for the unit and then declines the INVITE with 481.
 * The code's detail is the address, with '_' for '#'. */
#define C300X_VIEW_UNIT_NO_ANSWER "view_unit_no_answer"

/* Who started the view: the station path (/doorbell, an activation) or a
 * fixed unit or camera path. Each keeps the failure of its own last start
 * until a start of its own succeeds: the other's success says nothing about
 * it, and the video's error code is cleared by every started session. */
enum c300x_view_start_path { C300X_VIEW_START_STATION, C300X_VIEW_START_FIXED, C300X_VIEW_START_PATHS };

/* The SIP setup of a station-path start failed. reason is send_sip_setup's
 * (register_403, answer_486, answer_timeout, ...), target what the start
 * dialed (an address or a camera key). Sets the video's error code. */
void c300x_view_start_sip_failed(struct c300x_video *video, const char *reason, const char *target);
/* A station-path start failed after its SIP setup; code becomes the video's
 * error code. */
void c300x_view_start_failed(struct c300x_video *video, const char *code, const char *target);
/* A fixed path's start failed; code is its PLAY's reject reason, address
 * what its dialog dialed. */
void c300x_view_start_fixed_failed(const char *code, const char *address);
/* A start succeeded; address is the outdoor unit its dialog dialed, "" for a camera. */
void c300x_view_start_ok(enum c300x_view_start_path path, const char *address);

/* Members of the video status' bridge object, without braces:
 * "station_dial" (the address a station-path start dials now, null without
 * one), "station_default" (the default unit's address), "station_fallback"
 * (the unit dialed instead of a default that did not answer, else null)
 * and "last_start_failure". */
#define C300X_VIEW_START_JSON_SIZE 640
int c300x_view_start_json(const struct c300x_config *config, char *out, size_t out_len);

#endif
