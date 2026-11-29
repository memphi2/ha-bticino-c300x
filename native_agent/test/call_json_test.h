#ifndef CALL_JSON_TEST_H
#define CALL_JSON_TEST_H

#include <assert.h>
#include <string.h>

#include "../src/json_util.h"

static void expect_call_hangup(const char *json, const char *id, int expected)
{
    const char *array, *end = json + strlen(json);
    assert(c300x_json_find_member(json, end, "calls", &array) == 1 && *array == '[');
    for (const char *item = array + 1; *item == '{';) {
        const char *after = c300x_json_skip_value(item, end);
        char object[512], call_id[64];
        int allowed;

        assert(after != NULL && (size_t)(after - item) < sizeof(object));
        memcpy(object, item, (size_t)(after - item));
        object[after - item] = '\0';
        assert(c300x_json_string_field_checked(object, "call_id", call_id, sizeof(call_id)) == 1);
        if (strcmp(call_id, id) == 0) {
            assert(c300x_json_bool_field(object, "can_hangup", &allowed) == 1 && allowed == expected);
            return;
        }
        item = *after == ',' ? after + 1 : after;
    }
    assert(!"Call id missing from snapshot");
}

#endif
