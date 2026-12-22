#include "http_maintenance.h"
#include "json_parse.h"
#include "json_util.h"

#include <string.h>

const char *c300x_qml_script_action(const char *action, const char *body, struct c300x_qml_options *options)
{
    const char *member = NULL;
    if (!strcmp(action, "apply")) {
        const char *end = body + strlen(body);
        char *mode = options->display_mode;
        /* The HTTP router has already validated the JSON document. */
        int present = c300x_json_unique_member(body, end, "display_mode", &member);
        if (present < 0) return NULL;
        if (present) {
            if (!c300x_json_decode_string(member, end, mode, sizeof(options->display_mode), NULL))
                return NULL;
            if (strcmp(mode, "qml") && strcmp(mode, "app") && strcmp(mode, "renderer"))
                return NULL;
        }
        (void)c300x_json_bool_field(body, "dynamic_homepage", &options->dynamic_homepage);
        (void)c300x_json_bool_field(body, "dynamicHomepage", &options->dynamic_homepage);
    } else if (!strcmp(action, "core-apply") &&
               c300x_json_find_member(body, body + strlen(body), "suppress_star", &member)) {
        int suppress;
        if (!c300x_json_bool_field(body, "suppress_star", &suppress))
            return NULL;
        return suppress ? "star-suppress" : "star-default";
    }
    return action;
}
