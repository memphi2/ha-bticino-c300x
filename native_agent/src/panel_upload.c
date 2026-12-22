#ifdef __arm__
#ifndef _LARGEFILE64_SOURCE
#define _LARGEFILE64_SOURCE 1
#endif
#endif
#include "panel_upload.h"
#include "file_stat.h"
#include "http_auth.h"
#include "http_util.h"
#include "livecam_player.h"
#include "panel_access.h"
#include "time_util.h"

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>

#define LINE "PUT /api/v1/panel/binary "

/* The body bytes that came with the head, until the route takes them. */
static struct {
    int fd;
    size_t len;
    unsigned char data[REQUEST_BUFFER_SIZE];
} early = {.fd = -1};

const char *c300x_panel_dir(void)
{
    return c300x_livecam_path("C300X_PANEL_DIR", "/var/volatile/c300x-panel");
}

static int path(char *out, size_t size, const char *name)
{
    int len = snprintf(out, size, "%s/%s", c300x_panel_dir(), name);
    return len > 0 && (size_t)len < size;
}

void c300x_panel_upload_init(struct c300x_panel_upload *upload)
{
    memset(upload, 0, sizeof(*upload));
    upload->fd = -1;
    upload->file = -1;
}

int c300x_panel_upload_head(int fd, char *buffer, size_t used)
{
    size_t head = 0;

    if (used < sizeof(LINE) - 1 || memcmp(buffer, LINE, sizeof(LINE) - 1) != 0) {
        return 0;
    }
    for (size_t i = 0; i + 4 <= used && head == 0; i++) {
        head = memcmp(buffer + i, "\r\n\r\n", 4) == 0 ? i + 4 : 0;
    }
    /* The head is text: anything else goes the usual way and is refused. */
    if (head == 0 || memchr(buffer, '\0', head) != NULL) {
        return 0;
    }
    early.fd = fd;
    early.len = used - head;
    memcpy(early.data, buffer + head, early.len);
    buffer[head] = '\0';
    return 1;
}

static int refuse(int fd, int status, const char *reason, const char *error)
{
    char body[96];

    snprintf(body, sizeof(body), "{\"ok\":false,\"error\":\"%s\"}\n", error);
    c300x_http_send_json(fd, status, reason, body);
    return 1;
}

int c300x_panel_normalize_sha256(char *text)
{
    for (size_t i = 0; text[i] != '\0'; i++) {
        text[i] = (char)(text[i] >= 'A' && text[i] <= 'F' ? text[i] - 'A' + 'a' : text[i]);
    }
    return strlen(text) == 64 && strspn(text, "0123456789abcdef") == 64;
}

/* Only a directory of the agent's own, which nobody else may change. */
static int own_dir(void)
{
    c300x_file_stat st;
    const char *dir = c300x_panel_dir();

    if (mkdir(dir, 0700) != 0 && errno != EEXIST) return 0;
    return c300x_link_stat(dir, &st) == 0 && S_ISDIR(st.st_mode) && st.st_uid == geteuid() && chmod(dir, 0700) == 0;
}

static int write_all(int file, const unsigned char *data, size_t len)
{
    while (len > 0) {
        ssize_t n = write(file, data, len);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return 0;
        data += n;
        len -= (size_t)n;
    }
    return 1;
}

int c300x_panel_upload_start(struct c300x_panel_upload *upload, int fd, const struct request *request)
{
    char sha[66], length[24], part[256];
    const char *pinned;
    char *end;
    long size;
    int mine = early.fd == fd;

    early.fd = -1;
    if (upload->fd >= 0) return refuse(fd, 409, "Conflict", "panel_upload_busy");
    if (!header_value(request, "x-c300x-sha256", sha, sizeof(sha)) || !c300x_panel_normalize_sha256(sha)) {
        return refuse(fd, 400, "Bad Request", "panel_invalid_sha256");
    }
    /* Only the program the build names, refused before a byte of the body. */
    pinned = c300x_panel_pinned_sha256();
    if (pinned == NULL || strcmp(sha, pinned) != 0) {
        return refuse(fd, 403, "Forbidden", "panel_digest_not_allowed");
    }
    if (header_value(request, "transfer-encoding", length, sizeof(length))
        || !header_value(request, "content-length", length, sizeof(length))
        || length[0] < '0' || length[0] > '9') {
        return refuse(fd, 411, "Length Required", "panel_length_required");
    }
    errno = 0;
    size = strtol(length, &end, 10);
    if (errno != 0 || *end != '\0' || size > C300X_PANEL_BINARY_MAX) {
        return refuse(fd, 413, "Payload Too Large", "panel_binary_too_large");
    }
    if (size <= 0 || !mine || (long)early.len > size) return refuse(fd, 400, "Bad Request", "panel_invalid_body");
    if (!own_dir() || !path(part, sizeof(part), ".panel.part")) {
        return refuse(fd, 500, "Internal Server Error", "panel_write_failed");
    }
    (void)unlink(part);
    upload->file = open(part, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0700);
    if (upload->file < 0 || !write_all(upload->file, early.data, early.len)) {
        c300x_panel_upload_close(upload);
        return refuse(fd, 500, "Internal Server Error", "panel_write_failed");
    }
    c300x_sha256_begin(&upload->digest);
    c300x_sha256_add(&upload->digest, early.data, early.len);
    memcpy(upload->expected, sha, sizeof(upload->expected));
    upload->remaining = size - (long)early.len;
    upload->deadline_ms = c300x_monotonic_ms() + C300X_PANEL_UPLOAD_IDLE_MS;
    upload->fd = fd;
    return 2;
}

int c300x_panel_upload_owns(const struct c300x_panel_upload *upload, int fd)
{
    return fd >= 0 && upload->fd == fd;
}

const char *c300x_panel_binary(struct c300x_panel_upload *upload)
{
    char program[256];
    c300x_file_stat st;

    if (!path(program, sizeof(program), "panel") || c300x_link_stat(program, &st) != 0 || !S_ISREG(st.st_mode)
        || st.st_size > C300X_PANEL_BINARY_MAX) {
        upload->known = 0;
        return NULL;
    }
    /* Once after the agent's start; an upload tells it from then on. */
    if (!upload->known) {
        upload->known = c300x_sha256_file_hex(program, upload->sha256, sizeof(upload->sha256));
    }
    return upload->known ? upload->sha256 : NULL;
}

int c300x_panel_upload_prepare(const struct c300x_panel_upload *upload, struct pollfd *fd)
{
    long long left = upload->deadline_ms - c300x_monotonic_ms();

    *fd = (struct pollfd){.fd = upload->remaining > 0 ? upload->fd : -1, .events = POLLIN};
    if (upload->fd < 0) return -1;
    return upload->remaining == 0 || left <= 0 ? 0 : left > 60000 ? 60000 : (int)left;
}

static void answer(struct c300x_panel_upload *upload, int status, const char *reason, const char *error)
{
    int fd = upload->fd;

    upload->fd = -1;
    c300x_panel_upload_close(upload);
    if (error != NULL) refuse(fd, status, reason, error);
    close_agent_socket(fd);
}

static void finish(struct c300x_panel_upload *upload)
{
    char got[65], part[256], program[256], body[112];
    int ok = path(part, sizeof(part), ".panel.part") && path(program, sizeof(program), "panel");

    if (!c300x_sha256_end_hex(&upload->digest, got, sizeof(got)) || strcmp(got, upload->expected) != 0) {
        answer(upload, 400, "Bad Request", "panel_sha256_mismatch");
        return;
    }
    ok = ok && fchmod(upload->file, 0700) == 0;
    ok = close(upload->file) == 0 && ok;
    upload->file = -1;
    if (!ok || rename(part, program) != 0) {
        answer(upload, 500, "Internal Server Error", "panel_write_failed");
        return;
    }
    memcpy(upload->sha256, got, sizeof(upload->sha256));
    upload->known = 1;
    snprintf(body, sizeof(body), "{\"ok\":true,\"sha256\":\"%s\"}\n", got);
    c300x_http_send_json(upload->fd, 200, "OK", body);
    answer(upload, 0, NULL, NULL);
}

void c300x_panel_upload_tick(struct c300x_panel_upload *upload, const struct pollfd *fd)
{
    unsigned char chunk[8192];

    if (upload->fd < 0) return;
    /* A bounded share of the loop for each turn. */
    for (int reads = 0; upload->remaining > 0 && fd->fd == upload->fd && (fd->revents != 0) && reads < 16; reads++) {
        size_t want = upload->remaining < (long)sizeof(chunk) ? (size_t)upload->remaining : sizeof(chunk);
        ssize_t n = recv(upload->fd, chunk, want, MSG_DONTWAIT);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) break;
        if (n <= 0) {
            answer(upload, 0, NULL, NULL); /* the client is gone */
            return;
        }
        if (!write_all(upload->file, chunk, (size_t)n)) {
            answer(upload, 500, "Internal Server Error", "panel_write_failed");
            return;
        }
        c300x_sha256_add(&upload->digest, chunk, (size_t)n);
        upload->remaining -= n;
        upload->deadline_ms = c300x_monotonic_ms() + C300X_PANEL_UPLOAD_IDLE_MS;
    }
    if (upload->remaining == 0) {
        finish(upload);
    } else if (c300x_monotonic_ms() >= upload->deadline_ms) {
        answer(upload, 408, "Request Timeout", "panel_upload_timeout");
    }
}

void c300x_panel_upload_close(struct c300x_panel_upload *upload)
{
    char part[256];

    if (upload->fd >= 0) close_agent_socket(upload->fd);
    upload->fd = -1;
    if (upload->file >= 0) {
        close(upload->file);
        if (path(part, sizeof(part), ".panel.part")) (void)unlink(part);
    }
    upload->file = -1;
    upload->remaining = 0;
}
