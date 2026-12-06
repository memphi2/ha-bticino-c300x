#ifndef C300X_OUTDOOR_UNITS_H
#define C300X_OUTDOOR_UNITS_H

#include <stddef.h>

#include "station_archive.h"

struct c300x_door_contacts;
struct c300x_config;
void c300x_unit_state_path(const struct c300x_config *config, const char *name, char *out, size_t out_len);

#define C300X_MAX_OUTDOOR_UNITS 16
#define C300X_UNIT_PATH_LEN 256

/* One outdoor unit. where is the caller frame's address (20#2), also the
 * DEVADDR of its on-demand video, action_where the plain address its lock
 * is found by (20), id the where with '_' for '#'. Strings, never numbers. */
struct c300x_outdoor_unit {
    char id[C300X_UNIT_WHERE_LEN];
    char where[C300X_UNIT_WHERE_LEN];
    char action_where[C300X_UNIT_WHERE_LEN];
    char lock_where[C300X_UNIT_WHERE_LEN];
    char name[C300X_UNIT_NAME_LEN];
    char source[8]; /* archive, default, seen */
    int video;      /* 1 a camera, 0 audio only, -1 unknown: unit_media.h */
    int omitted_sibling; /* the archive has another where at this action_where outside the table */
};

struct c300x_outdoor_units {
    struct c300x_outdoor_unit items[C300X_MAX_OUTDOOR_UNITS];
    int count;
    int default_index;
    int loaded;
    /* Vetoes only: observed addresses outside the unit table. Never published or persisted. */
    char omitted_seen[C300X_MAX_OUTDOOR_UNITS][C300X_UNIT_WHERE_LEN];
    int omitted_count; /* -1 when even these addresses could not all be retained */
    char archive[12]; /* ok, empty, missing, unreadable */
};

void c300x_unit_id_from_where(const char *where, char *out, size_t out_len);
void c300x_unit_action_where(const char *where, char *out, size_t out_len);

/* Pure: the units of the parsed station files. Seen units of units survive. */
void c300x_outdoor_units_build(struct c300x_outdoor_units *units, const struct c300x_station_archive *station,
                               const char *archive_state, const char *fallback_devaddr);
/* Reads the station files; seen units stay. */
void c300x_outdoor_units_load(struct c300x_outdoor_units *units, const char *archive_path,
                              const char *conf_path, const char *fallback_devaddr);
int c300x_outdoor_units_find_id(const struct c300x_outdoor_units *units, const char *id);
int c300x_outdoor_units_find_lock(const struct c300x_outdoor_units *units, const char *address);
/* Non-mutating: a qualified caller must match exactly, a plain one must be unique. */
int c300x_outdoor_units_unique_caller(const struct c300x_outdoor_units *units, const char *where);
int c300x_outdoor_unit_viewable(const struct c300x_outdoor_units *units, int index);
int c300x_outdoor_unit_stream_supported(const struct c300x_outdoor_units *units, int index, int video_enabled);
/* The unit a caller or view frame names, by its full or its plain address;
 * a new one is added as seen. *changed is set when the units changed.
 * -1 for an invalid where or a full table. */
int c300x_outdoor_units_note_caller(struct c300x_outdoor_units *units, const char *where, int *changed);
/* The seen units, kept across agent restarts. */
int c300x_outdoor_units_save_seen(const struct c300x_outdoor_units *units, const char *path);
void c300x_outdoor_units_load_seen(struct c300x_outdoor_units *units, const char *path);
const struct c300x_outdoor_unit *c300x_outdoor_units_default(const struct c300x_outdoor_units *units);
/* Worst case: every unit with a name of escaped characters and a door. */
#define C300X_OUTDOOR_UNITS_JSON_SIZE (C300X_MAX_OUTDOOR_UNITS * 720 + 128)
/* doors may be NULL: no unit has a door contact. */
int c300x_outdoor_units_json(const struct c300x_outdoor_units *units, const struct c300x_door_contacts *doors,
                             long long now, int video_enabled, int default_stream_allowed, char *out, size_t out_len);

#endif
