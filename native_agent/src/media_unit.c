#include "media_unit.h"

#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "station_archive.h"

static pthread_mutex_t unit_mutex = PTHREAD_MUTEX_INITIALIZER;
static char requested[C300X_MEDIA_TARGET_LEN];
static char session[C300X_MEDIA_TARGET_LEN];

int c300x_media_devaddr_valid(const char *devaddr)
{
    char *end;
    long number;

    if (devaddr == NULL || !c300x_unit_where_valid(devaddr) || devaddr[0] != '2'
        || devaddr[1] < '0' || devaddr[1] > '9' || strlen(devaddr) >= C300X_MEDIA_DEVADDR_LEN) {
        return 0;
    }
    /* bt_answering_machine's rule: the unit's address after the leading 2
     * (the device type) is below 96. */
    number = strtol(devaddr + 1, &end, 10);
    return (*end == '\0' || *end == '#') && number < 96;
}

int c300x_media_target_decode(const char *key, char *where, size_t len)
{
    if (!key) return -1;
    int tvcc = strncmp(key, "tvcc_", 5) == 0;
    int vde = strncmp(key, "vde_camera_", 11) == 0;
    const char *s = key + (tvcc ? 5 : vde ? 11 : 0);
    if (strlen(s) >= len) return -1;
    snprintf(where, len, "%s", s);
    if (tvcc || vde) {
        if (strchr(s, '#')) return -1;
        for (char *p = where; *p; p++) if (*p == '_') *p = '#';
    }
    return c300x_media_devaddr_valid(where) ? tvcc : -1;
}

int c300x_media_camera_selected(void)
{
    pthread_mutex_lock(&unit_mutex);
    int camera = strncmp(requested, "tvcc_", 5) == 0 || strncmp(requested, "vde_camera_", 11) == 0
        || strncmp(session, "tvcc_", 5) == 0 || strncmp(session, "vde_camera_", 11) == 0;
    pthread_mutex_unlock(&unit_mutex);
    return camera;
}

static const char *pick(const char *devaddr, const char *fallback)
{
    char where[C300X_MEDIA_DEVADDR_LEN];
    return c300x_media_target_decode(devaddr, where, sizeof(where)) >= 0 ? devaddr
        : c300x_media_devaddr_valid(fallback) ? fallback : "20";
}

int c300x_media_unit_request(const char *devaddr, const char *fallback, char *out, size_t out_len)
{
    pthread_mutex_lock(&unit_mutex);
    /* PLAY can start between HTTP validation and worker execution. A
     * named request must never stop or overwrite another session. */
    if (devaddr && strchr(devaddr, '_') && ((session[0] && strcmp(session, devaddr))
        || (requested[0] && strcmp(requested, devaddr)))) {
        pthread_mutex_unlock(&unit_mutex);
        return 0;
    }
    snprintf(requested, sizeof(requested), "%s", pick(devaddr, fallback));
    snprintf(out, out_len, "%s", requested);
    pthread_mutex_unlock(&unit_mutex);
    return 1;
}

void c300x_media_unit_begin(const char *fallback, char *out, size_t out_len)
{
    pthread_mutex_lock(&unit_mutex);
    snprintf(session, sizeof(session), "%s", pick(requested, fallback));
    snprintf(out, out_len, "%s", session);
    pthread_mutex_unlock(&unit_mutex);
}

void c300x_media_unit_end(void)
{
    pthread_mutex_lock(&unit_mutex);
    if (strcmp(session, requested) == 0) requested[0] = '\0';
    session[0] = '\0';
    pthread_mutex_unlock(&unit_mutex);
}

int c300x_media_unit_claim(const char *exact)
{
    char where[C300X_MEDIA_DEVADDR_LEN];
    if (c300x_media_target_decode(exact, where, sizeof(where)) < 0) return 0;
    pthread_mutex_lock(&unit_mutex);
    int ok = !session[0] && (!requested[0] || !strcmp(requested, exact));
    /* Only the session: what the station path asks for stays its own. */
    if (ok) snprintf(session, sizeof(session), "%s", exact);
    pthread_mutex_unlock(&unit_mutex);
    return ok;
}

int c300x_media_unit_selected(char *out, size_t out_len)
{
    pthread_mutex_lock(&unit_mutex);
    snprintf(out, out_len, "%s", session[0] ? session : requested);
    pthread_mutex_unlock(&unit_mutex);
    return out[0] != '\0';
}

void c300x_media_unit_forget(void)
{
    pthread_mutex_lock(&unit_mutex);
    requested[0] = '\0';
    pthread_mutex_unlock(&unit_mutex);
}

void c300x_media_unit_station(const char *fallback, char *out, size_t out_len)
{
    pthread_mutex_lock(&unit_mutex);
    snprintf(out, out_len, "%s", pick(requested, fallback));
    pthread_mutex_unlock(&unit_mutex);
}

int c300x_media_unit_other(const char *devaddr)
{
    int other;

    pthread_mutex_lock(&unit_mutex);
    other = session[0] != '\0' && strcmp(session, devaddr) != 0;
    pthread_mutex_unlock(&unit_mutex);
    return other;
}

int c300x_media_unit_station_start(const char *fallback, char *out, size_t out_len)
{
    pthread_mutex_lock(&unit_mutex);
    int keeps = -1;
    if (session[0] || requested[0]) {
        const char *target = pick(requested, fallback);
        snprintf(out, out_len, "%s", target);
        keeps = !session[0] || !strcmp(session, target);
    }
    pthread_mutex_unlock(&unit_mutex);
    return keeps;
}
