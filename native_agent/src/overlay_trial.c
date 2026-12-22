#include "overlay_trial.h"

#include "device_file.h"
#include "file_io.h"
#include "overlay_store.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

/* The kept files of a trial beside the new patch:
 *   trial           target, the boot it was made in, the boot it runs in or
 *                   "-", and whether there was a patch before
 *   trial.previous  that patch
 *   trial.result    how the last one ended */
struct trial {
    char target[C300X_OVERLAY_NAME];
    char made_boot[64];
    char trial_boot[64];
    int previous;
};

static int fail(char *error, size_t error_len, const char *message)
{
    snprintf(error, error_len, "%s", message);
    return 0;
}

static int current_boot(char *out, size_t out_len)
{
    const char *path = getenv("C300X_OVERLAY_BOOT_ID");
    FILE *file = fopen(path != NULL ? path : "/proc/sys/kernel/random/boot_id", "re");
    int ok = file != NULL && fgets(out, (int)out_len, file) != NULL;

    if (file != NULL) {
        fclose(file);
    }
    if (ok) {
        out[strcspn(out, " \n")] = '\0';
    }
    return ok && out[0] != '\0';
}

static int read_trial(struct trial *trial)
{
    char path[C300X_OVERLAY_PATH], *text = NULL;
    size_t len;
    int ok = c300x_overlay_store_path("trial", path, sizeof(path)) && c300x_device_file_read(path, &text, &len, NULL)
        && sscanf(text, "%255s %63s %63s %d", trial->target, trial->made_boot, trial->trial_boot, &trial->previous) == 4;
    free(text);
    return ok;
}

static int write_store(const char *name, const char *text)
{
    char path[C300X_OVERLAY_PATH];
    return c300x_overlay_store_path(name, path, sizeof(path)) && mkdir_parent(path, 0755)
        && c300x_device_file_write(path, text, strlen(text));
}

static int write_trial(const struct trial *trial)
{
    char text[512];
    return snprintf(text, sizeof(text), "%s %s %s %d\n", trial->target, trial->made_boot, trial->trial_boot,
        trial->previous) < (int)sizeof(text) && write_store("trial", text);
}

static int remove_file(const char *path)
{
    return unlink(path) == 0 ? c300x_device_file_sync_parents(path) : errno == ENOENT;
}

static int remove_store(const char *name)
{
    char path[C300X_OVERLAY_PATH];
    return c300x_overlay_store_path(name, path, sizeof(path)) && remove_file(path);
}

/* The trial file goes last when the patch changes, so a step cut off here is
 * done again. */
static int finish(const char *result)
{
    return remove_store("trial") && remove_store("trial.previous") && write_store("trial.result", result);
}

static int withdraw(const struct trial *trial, const char *result)
{
    char previous[C300X_OVERLAY_PATH], path[C300X_OVERLAY_PATH];

    if (!c300x_overlay_store_path("trial.previous", previous, sizeof(previous))
        || !c300x_overlay_image_path(trial->target, path, sizeof(path))) {
        return 0;
    }
    /* Already moved by a step that was cut off: the patch is the one from before. */
    if (!trial->previous) {
        return remove_file(path) && finish(result);
    }
    return (rename(previous, path) == 0 || errno == ENOENT) && c300x_device_file_sync_parents(path) && finish(result);
}

int c300x_overlay_trial_begin(const char *target, char *error, size_t error_len)
{
    char previous[C300X_OVERLAY_PATH], path[C300X_OVERLAY_PATH];
    struct trial trial = {.trial_boot = "-"};

    if (read_trial(&trial)) {
        return fail(error, error_len, "overlay_trial_pending");
    }
    snprintf(trial.target, sizeof(trial.target), "%s", target);
    snprintf(trial.trial_boot, sizeof(trial.trial_boot), "-");
    if (!remove_store("trial.previous") || !c300x_overlay_store_path("trial.previous", previous, sizeof(previous))
        || !c300x_overlay_image_path(target, path, sizeof(path)) || !current_boot(trial.made_boot, sizeof(trial.made_boot))) {
        return fail(error, error_len, "overlay_store_failed");
    }
    trial.previous = link(path, previous) == 0;
    if ((!trial.previous && errno != ENOENT) || !write_trial(&trial)) {
        return fail(error, error_len, "overlay_store_failed");
    }
    return 1;
}

void c300x_overlay_trial_boot(void)
{
    struct trial trial;
    char boot[64];

    if (!read_trial(&trial) || !current_boot(boot, sizeof(boot)) || strcmp(boot, trial.made_boot) == 0
        || strcmp(boot, trial.trial_boot) == 0) {
        return;
    }
    if (strcmp(trial.trial_boot, "-") == 0) {
        snprintf(trial.trial_boot, sizeof(trial.trial_boot), "%s", boot);
        if (write_trial(&trial)) {
            return;
        }
    }
    fprintf(stderr, "overlay: the patch on trial was not confirmed and is taken back\n");
    (void)withdraw(&trial, "rolled_back");
}

int c300x_overlay_trial_waits(const char *target)
{
    struct trial trial;
    return read_trial(&trial) && strcmp(trial.trial_boot, "-") == 0 && strcmp(trial.target, target) == 0;
}

int c300x_overlay_trial_cli(int argc, char **argv, char *error, size_t error_len)
{
    struct trial trial = {.target = ""};
    int lock = c300x_overlay_lock();
    int pending = read_trial(&trial);
    int ok = 0;

    if (lock < 0) {
        return fail(error, error_len, "overlay_lock_failed");
    }
    if (argc == 1 && strcmp(argv[0], "trial") == 0) {
        char path[C300X_OVERLAY_PATH], *result = NULL;
        size_t len;
        if (c300x_overlay_store_path("trial.result", path, sizeof(path))) {
            (void)c300x_device_file_read(path, &result, &len, NULL);
        }
        printf("%s %s\n", !pending ? "none" : strcmp(trial.trial_boot, "-") == 0 ? "prepared" : "trial",
            result != NULL ? result : "");
        free(result);
        ok = 1;
    } else if (argc == 1 && strcmp(argv[0], "trial-confirm") == 0) {
        ok = pending && strcmp(trial.trial_boot, "-") != 0 && finish("confirmed");
    } else if (argc == 1 && strcmp(argv[0], "trial-withdraw") == 0) {
        ok = pending && withdraw(&trial, "interrupted");
    } else if (argc == 2 && strcmp(argv[0], "trial-forget") == 0) {
        char path[C300X_OVERLAY_PATH];
        /* Without the patch from before, a step cut off here leads to the original too. */
        ok = remove_store("trial.previous") && c300x_overlay_image_path(argv[1], path, sizeof(path))
            && remove_file(path) && finish("restored");
    }
    close(lock);
    return ok ? 1 : fail(error, error_len, pending ? "overlay_trial_failed" : "overlay_trial_none");
}
