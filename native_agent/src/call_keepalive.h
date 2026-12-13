#ifndef C300X_CALL_KEEPALIVE_H
#define C300X_CALL_KEEPALIVE_H

#include <stddef.h>

#include "call_table.h"

struct c300x_config;

/* The station ends a conversation 60 s after the outdoor unit's last answer
 * frame (bt_vct TCONV; 1.7.19, 2.0.2, 3.0.6, C100X 1.5.8). The vendor's own
 * keep-alive (bt_answering_machine, conv_rearm) asks the unit for another
 * one with *8*67*<where>##, every 51 s in a call; it runs only with
 * LongSessionCall in the station's configuration, which no firmware sets.
 * The agent sends that frame for the conversations it holds itself. */
/* The longest conversation the agent keeps up: the one limit. */
#define C300X_CALL_KEEP_MAX_MS 180000
#define C300X_CALL_KEEP_STATION_MS 60000
#define C300X_CALL_KEEP_CALL_MS 51000
#define C300X_CALL_KEEP_FRAME_LEN (C300X_UNIT_WHERE_LEN + 16)

/* The call whose keep-alive frame is due now, with the frame to send; NULL
 * when none is. A frame goes only to a ring call that Home Assistant
 * answered on the agent's ring leg, while that leg is up, no hang-up runs
 * and the station reports a conversation, and only to the address the
 * call's caller frame named. A due time whose call does not qualify passes
 * without a frame. The last frame goes out one station timer before the
 * limit, so the station itself ends the call there. */
struct c300x_call *c300x_call_keepalive_take(struct c300x_calls *calls, const struct c300x_call_media *media,
                                             long long now, char *frame, size_t frame_len);
/* -1 while no call waits for a keep-alive. */
int c300x_call_keepalive_timeout_ms(const struct c300x_calls *calls, long long now);
/* Sends what is due on the OpenWebNet command channel; on the agent's loop. */
void c300x_call_keepalive_run(struct c300x_calls *calls, const struct c300x_call_media *media,
                              const struct c300x_config *config, long long now);

#endif
