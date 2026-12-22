#include "camera_update.h"

#include "camera_files.h"
#include "media_geometry_patch.h"

#include <stdlib.h>
#include <string.h>

static int same_text(const char *path, const char *original)
{
    char *now = c300x_camera_file_text(path);
    int same = now != NULL && strcmp(now, original) == 0;
    free(now);
    return same;
}

static int restore_text(const char *path, const char *original)
{
    const char *error;
    return same_text(path, original)
        || (c300x_camera_file_put(path, original, &error) && same_text(path, original));
}

int c300x_camera_update(int low, const struct c300x_camera_values *before,
    const struct c300x_camera_values *after, int geometry_before, int geometry_after,
    const char *settings, const char *crop, const char **error)
{
    char *old_settings = c300x_camera_file_text(settings);
    char *old_crop = low ? NULL : c300x_camera_file_text(crop);
    int geometry_change = !low && geometry_before != geometry_after;
    int ok = 0;
    struct c300x_camera_values saved;

    *error = "read_failed";
    if (old_settings == NULL || (!low && old_crop == NULL)) goto done;
    ok = c300x_camera_files_write(low, before, after, settings, crop, error)
        && (!geometry_change || c300x_media_geometry_apply(geometry_after, error));
    if (ok) {
        *error = "target_state_mismatch";
        ok = c300x_camera_files_read(low, settings, crop, &saved)
            && memcmp(&saved, after, sizeof(saved)) == 0
            && (!geometry_change || (int)c300x_media_geometry_state(NULL) == geometry_after);
    }
    if (!ok) {
        /* The exact text from before this request, not the original. */
        const char *failure = *error;
        int restored = restore_text(settings, old_settings);
        if (!low) restored = restore_text(crop, old_crop) && restored;
        if (geometry_change && (int)c300x_media_geometry_state(NULL) != geometry_before)
            restored = c300x_media_geometry_apply(geometry_before, error) && restored;
        *error = restored ? failure : "rollback_failed";
    }
done:
    free(old_settings);
    free(old_crop);
    if (ok) *error = "";
    return ok;
}
