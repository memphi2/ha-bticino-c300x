#ifndef C300X_TOUCH_PSK_H
#define C300X_TOUCH_PSK_H
int c300x_touch_target(const char *url);
int c300x_touch_post(const char *url, const char *identity, const char *psk, const char *body, int same_peer,
    int refusable);
void c300x_touch_disconnect(void);
#endif
