#ifndef C300X_HTTP_SCOPED_SNAPSHOT_H
#define C300X_HTTP_SCOPED_SNAPSHOT_H

struct c300x_config;
struct request;

/* Main API authorization has already been checked. */
int c300x_http_scoped_snapshot(int fd, const struct c300x_config *config, const struct request *request);

#endif
