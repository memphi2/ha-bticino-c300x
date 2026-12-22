/* Production core, CLI and HTTP route; the reboot is intercepted. */
#define main unused_agent_main
#include "../src/main.c"
#undef main
#include "../src/http_audio_codec.h"
#include "../src/http_util.h"
#include <assert.h>

static int writes, reboots, recorded;

int __real_c300x_overlay_put(const char *, const void *, size_t, char *, size_t);
int __wrap_c300x_overlay_put(const char *path, const void *data, size_t len, char *error, size_t error_len)
{
    writes++;
    return __real_c300x_overlay_put(path, data, len, error, error_len);
}

void c300x_http_send_json(int fd, int status, const char *reason, const char *body)
{
    (void)reason;
    assert(fd == 123);
    printf("%d\n%s", status, body);
}

void c300x_http_service_reboot(struct c300x_http_maintenance *owner, int fd,
    const struct c300x_config *config, c300x_schedule_command_fn schedule,
    c300x_reboot_reply_fn reply, void *context, void (*destroy)(void *))
{
    (void)owner; (void)config; (void)schedule;
    reboots++;
    reply(fd, 1, context);
    destroy(context);
}

static void record_write(void *context, const char *kind, const char *action)
{
    (void)context; (void)action;
    assert(strcmp(kind, "audio_codec") == 0);
    recorded++;
}

int main(int argc, char **argv)
{
    assert(argc == 4);
    int result = 0;
    if (strcmp(argv[1], "cli") == 0) {
        result = run_audio_codec_cli(argv[2]);
    } else {
        assert(strcmp(argv[1], "http") == 0);
        struct c300x_config config = {.api_no_auth = 1, .maintenance_enabled = 1,
            .maintenance_no_auth_allowed = 1, .maintenance_reboot_enabled = 1};
        struct c300x_http_maintenance owner = {.record_write = record_write};
        struct request request = {0};
        char body[128];
        if (strcmp(argv[2], "status") == 0) {
            strcpy(request.method, "GET");
            strcpy(request.path, "/api/v1/maintenance/audio-codec");
        } else {
            strcpy(request.method, "POST");
            snprintf(request.path, sizeof(request.path), "/api/v1/maintenance/audio-codec/actions/%s", argv[2]);
        }
        snprintf(body, sizeof(body), "{\"confirm\":\"%s_audio_codec_patch\",\"reboot\":true}", argv[2]);
        strcpy(request.body, body);
        assert(c300x_http_audio_codec_route(&owner, 123, &config, argv[3], &request, NULL));
    }
    fprintf(stderr, "{\"writes\":%d,\"reboots\":%d,\"recorded\":%d}\n",
        writes, reboots, recorded);
    return result;
}
