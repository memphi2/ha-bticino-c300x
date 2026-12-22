#ifndef C300X_PANEL_UPLOAD_H
#define C300X_PANEL_UPLOAD_H

#include "http_request.h"
#include "sha256.h"

#include <poll.h>
#include <stddef.h>

/* The smart home panel's program, which Home Assistant sends to the station:
 * it lives in RAM only and is checked against its SHA-256 before it counts. */
#define C300X_PANEL_BINARY_MAX (4L * 1024 * 1024)
#define C300X_PANEL_UPLOAD_IDLE_MS 10000

int c300x_panel_normalize_sha256(char *text);

struct c300x_panel_upload {
    int fd;          /* the client's socket while the body comes in, else -1 */
    int file;        /* the part file it goes into */
    long remaining;
    long long deadline_ms;
    struct c300x_sha256 digest;
    char expected[65];
    char sha256[65]; /* the program in place, "" for none */
    int known;       /* sha256 is up to date with the directory */
};

/* The directory, or its stand-in from the agent's environment. */
const char *c300x_panel_dir(void);
void c300x_panel_upload_init(struct c300x_panel_upload *upload);
/* The request reader asks this for every buffer of an API client. For a
 * complete head of PUT /api/v1/panel/binary it keeps the body bytes read
 * with it, ends the buffer after the head and returns nonzero: the request
 * goes on without the body, which the upload reads itself. */
int c300x_panel_upload_head(int fd, char *buffer, size_t used);
/* Answers the request or takes the socket (then it returns 2). */
int c300x_panel_upload_start(struct c300x_panel_upload *upload, int fd, const struct request *request);
int c300x_panel_upload_owns(const struct c300x_panel_upload *upload, int fd);
/* The program's SHA-256 or NULL without one. */
const char *c300x_panel_binary(struct c300x_panel_upload *upload);
int c300x_panel_upload_prepare(const struct c300x_panel_upload *upload, struct pollfd *fd);
void c300x_panel_upload_tick(struct c300x_panel_upload *upload, const struct pollfd *fd);
void c300x_panel_upload_close(struct c300x_panel_upload *upload);

#endif
