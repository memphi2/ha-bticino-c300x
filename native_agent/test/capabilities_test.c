#include "../src/capabilities.h"
#include "../src/device_detect.h"

#include <assert.h>
#include <stdio.h>
#include <string.h>

/* The station the agent runs on: the model the context names. */
static const char *station_model = "C100X";
enum c300x_device_model __wrap_c300x_device_model(void)
{
    return strcmp(station_model, "C100X") == 0 ? C300X_DEVICE_MODEL_C100X : C300X_DEVICE_MODEL_C300X;
}

/* A build without a pinned panel program: "no-panel" as the second argument. */
static int no_panel;
const char *__real_c300x_panel_pinned_sha256(void);
const char *__wrap_c300x_panel_pinned_sha256(void)
{
    return no_panel ? NULL : __real_c300x_panel_pinned_sha256();
}

int main(int argc, char **argv)
{
    struct c300x_config config = {0};
    struct c300x_capabilities_context context = {
        .device_id = "synthetic-id",
        .device_model = "C100X",
        .display_kind = "qt5_ondisk",
        .model_check = "ok",
        .board = "BTicino SHARK board (Dig-D/Car-C) \"x\"",
        .device_firmware = "1.7.19\"test",
        .bundle_hash = "",
        /* The address the agent resolved, not the configured "0" below. */
        .stair_light_address = "11",
        .activations_count = 3,
        .ringer_min_volume = 0,
        .ringer_max_volume = 10,
        .ringer_volume_step = 1,
        .video_resolution_ring = 1,
    };
    char body[32768];
    char short_body[16];
    if (argc >= 2) context.device_model = station_model = argv[1];
    no_panel = argc == 3 && strcmp(argv[2], "no-panel") == 0;
    strcpy(config.video_rtsp_video_path, "/doorbell\"video");
    strcpy(config.video_rtsp_path, "/audio");
    strcpy(config.video_rtsp_recorder_path, "/recorder");
    strcpy(config.lock_id, "front");
    strcpy(config.lock_name, "Front \"door\"\\entry");
    strcpy(config.stair_light_default_address, "0");
    config.video_enabled = 1;
    strcpy(config.api_token, "snapshot-test");
    config.activations_enabled = 1;
    config.answering_machine_messages_enabled = 1;
    config.answering_machine_messages_watch = 1;
    config.memos_enabled = 1;
    config.memos_watch = 1;
    config.system_metrics_enabled = 1;
    config.system_metrics_watch = 1;
    config.system_metrics_sample_interval_seconds = 30;
    config.system_metrics_heartbeat_seconds = 600;
    config.system_metrics_change_percent = 5;
    config.maintenance_ssh_start_enabled = 1;
    config.maintenance_reboot_enabled = 1;
    config.maintenance_agent_remove_enabled = 1;
    config.maintenance_gui_reload_enabled = 1;
    config.maintenance_firewall_enabled = 1;
    config.maintenance_ipv6_firewall_enabled = 1;
    config.maintenance_qml_patch_enabled = 1;
    config.display_bridge_enabled = 1;

    assert(!c300x_capabilities_json(&config, &context, NULL, 0));
    assert(!c300x_capabilities_json(&config, &context, short_body, sizeof(short_body)));
    assert(short_body[sizeof(short_body) - 1] == '\0');
    for (int maintenance = 0; maintenance <= 1; maintenance++) {
        context.maintenance_supported = maintenance;
        context.memo_led_present = !maintenance;
        context.ipv6_firewall_hook = maintenance;
        context.https_callbacks = maintenance;
        context.takeover_pending = maintenance;
        for (int pcmu = 0; pcmu <= 1; pcmu++) {
            context.device_codec_pcmu = pcmu;
            assert(c300x_capabilities_json(&config, &context, body, sizeof(body)));
            fputs(body, stdout);
        }
    }
    config.video_enabled = 0;
    config.activations_enabled = 0;
    config.answering_machine_messages_enabled = 0;
    config.memos_enabled = 0;
    config.system_metrics_enabled = 0;
    context.announcements_supported = 1;
    context.mic_capture = 1;
    assert(c300x_capabilities_json(&config, &context, body, sizeof(body)));
    fputs(body, stdout);
    context.display_features = 1;
    assert(c300x_capabilities_json(&config, &context, body, sizeof(body)));
    fputs(body, stdout);
    context.c100x = ",\"c100x_display\":{\"supported\":true}";
    assert(c300x_capabilities_json(&config, &context, body, sizeof(body)));
    fputs(body, stdout);
    config.video_enabled = 1;
    config.api_token[0] = '\0';
    assert(c300x_capabilities_json(&config, &context, body, sizeof(body)));
    fputs(body, stdout);
    return 0;
}
