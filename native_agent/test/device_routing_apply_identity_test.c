/* The target is always a temporary copy; the overlay only emulates its mounts. */
static const char *target_dir;
static char stock_1_7_19[65] = "605a808f1ed0c826c06bbf1eb4131b9198007a7ab822e7541a6666e79816c810";
#define C300X_DEVICE_PATCH_TARGET_DIR target_dir
#define C300X_DEVICE_PATCH_STOCK_SHA256 stock_1_7_19
#include "../src/device_routing.c"
/* A build with profiles of its own can switch a program made for the test. */
#ifdef C300X_DISPLAY_CHANNEL_TEST_PROFILES
#include "../src/display_channel.c"
#endif
#include <assert.h>

int main(int argc, char **argv)
{
    if (argc == 1) return getchar() == EOF ? 0 : 1;
    if (argc == 2 && !strcmp(argv[1], "name")) {
        puts(C300X_DEVICE_PATCH_TARGET_NAME);
        return 0;
    }
    assert(argc == 3 && getenv("C300X_OVERLAY_EMULATE") != NULL);
    target_dir = argv[1];
    /* A program that can run here takes the place of the station's. */
    if (getenv("TEST_STOCK_SHA256") != NULL) {
        snprintf(stock_1_7_19, sizeof(stock_1_7_19), "%s", getenv("TEST_STOCK_SHA256"));
    }
    struct c300x_device_routing_status status = {0};
    char error[128] = "";
    int ok;
    if (strcmp(argv[2], "status") == 0) {
        ok = c300x_device_routing_read_status(&status);
    } else if (strcmp(argv[2], "apply") == 0) {
        ok = c300x_device_routing_apply(&status, error, sizeof(error));
    } else if (!strcmp(argv[2], "channel-on") || !strcmp(argv[2], "channel-off")) {
        ok = c300x_device_channel_set(!strcmp(argv[2], "channel-on"), &status, error, sizeof(error));
    } else {
        assert(strcmp(argv[2], "restore") == 0);
        ok = c300x_device_routing_restore(&status, error, sizeof(error));
    }
    printf("ok=%d state=%s patched=%d error=%s running=%d channel=%s\n", ok, status.state, status.patched, error,
        status.running, c300x_device_channel_state(&status));
    return ok ? 0 : 1;
}
