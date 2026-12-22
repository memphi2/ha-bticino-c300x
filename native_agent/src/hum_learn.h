#ifndef C300X_HUM_LEARN_H
#define C300X_HUM_LEARN_H

#include <stddef.h>

struct c300x_video;

/* Learns the hum notch bank from the door station's sound: the worker drains
 * the tap (hum_tap.h) into the hum analysis (hum_analysis.h). With no
 * doorbell media running it starts a view of its own for the time and ends
 * it again. RAM only: nothing is written anywhere. */
#define C300X_HUM_LEARN_SECONDS_MIN 10
#define C300X_HUM_LEARN_SECONDS_MAX 30
#define C300X_HUM_LEARN_SECONDS_DEFAULT 20
#define C300X_HUM_LEARN_JSON_MAX 256

enum c300x_hum_learn_start {
    C300X_HUM_LEARN_STARTED,
    C300X_HUM_LEARN_BUSY,    /* a learning, a ring or a Home Call runs */
    C300X_HUM_LEARN_NO_THREAD,
};

enum c300x_hum_learn_start c300x_hum_learn_start(struct c300x_video *video, int seconds);
/* {"state":"idle|running|done|failed","error":..,"seconds":..,"result":..} */
size_t c300x_hum_learn_json(char *out, size_t out_len);
/* Ends a running learning and waits for its worker; before the video goes. */
void c300x_hum_learn_close(void);

#endif
