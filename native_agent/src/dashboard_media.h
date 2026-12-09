#ifndef C300X_DASHBOARD_MEDIA_H
#define C300X_DASHBOARD_MEDIA_H
#include "livecam.h"
struct request;
int c300x_dashboard_media_register(struct c300x_livecam *, const struct request *,const char **);
int c300x_dashboard_media_pair(struct c300x_dashboard_media *, const struct c300x_config *, const char *, const char *);
int c300x_dashboard_still(int, const struct c300x_dashboard_media *);
#endif
