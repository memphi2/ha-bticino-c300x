#ifndef C300X_VIEW_START_FAILURE_H
#define C300X_VIEW_START_FAILURE_H

struct c300x_video;

/* The outdoor unit at the dialed address did not answer the station's view
 * request: bt_answering_machine sends *8*4#1<own>*<DEVADDR>## for the
 * INVITE, waits 1.9 s for the unit and then declines the INVITE with 481.
 * The code's detail is the address, with '_' for '#'. */
#define C300X_VIEW_UNIT_NO_ANSWER "view_unit_no_answer"

/* The SIP setup of a station-path start failed. reason is send_sip_setup's
 * (register_403, answer_486, answer_timeout, ...), target what the start
 * dialed (an address or a camera key). Sets the video's error code. */
void c300x_view_start_sip_failed(struct c300x_video *video, const char *reason, const char *target);

#endif
