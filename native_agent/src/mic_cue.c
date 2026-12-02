#include "mic_cue.h"
#include "announce_file.h"
#include "json_util.h"

#include <stdio.h>
#include <string.h>
#include <unistd.h>

int c300x_mic_cue_supported(void)
{
    char config[256];

    snprintf(config, sizeof(config), "%s/BEEP.cr",
        c300x_announce_path("C300X_ZL_CONFIG_DIR", "/home/bticino/microsemi"));
    return access(c300x_announce_path("C300X_APLAY", "/usr/bin/aplay"), X_OK) == 0
        && access(c300x_announce_path("C300X_MIC_CUE_FILE", "/home/bticino/ringtones/beep.wav"), R_OK) == 0
        && access(config, R_OK) == 0;
}

int c300x_mic_cue_request(const char *body, int *cue)
{
    const char *value;

    *cue = 0;
    /* The body is the request's own buffer, bounded and ended, and empty or a
     * JSON object: the server has refused any other. */
    return !c300x_json_find_member(body, body + strlen(body), "cue", &value)
        || c300x_json_bool_field(body, "cue", cue);
}
