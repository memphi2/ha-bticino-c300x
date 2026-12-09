#include "c300x_agent.h"
#include "audio_codec.h"
#include "audio_level.h"
#include "camera_quality.h"
#include "device_routing.h"
#include "device_user.h"
#include "device_detect.h"
#include "display_qt5.h"
#include "camera_running.h"
#include "display_touch.h"
#include "https_client.h"
#include "dashboard_touch.h"
#include "c100x_gui_response.h"
#include "media_geometry_patch.h"
#include "station_id.h"

#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void print_usage(const char *program)
{
    fprintf(
        stderr,
        "Usage: %s [--config PATH] [--check-config] [--diagnose-startup]"
        " [--audio-codec status|apply|restore] [--display-touch status|apply|restore]"
        " [--display-qt5 extract DIR REL...|pack ROOT OUT REL...|overlay PATH]"
        " [--restore-media-patches] [--version]\n"
        "       %s --c100x-gui-response MODE GENERATION PROBE < response.json\n",
        program, program
    );
}

static const char *json_bool(int value)
{
    return value ? "true" : "false";
}

/* Self-contained CLI for the native audio-codec patch (paths are
 * env-overridable, so this doubles as the offline test entrypoint). */
static int run_audio_codec_cli(const char *action)
{
    struct c300x_audio_codec_status status;
    char error[C300X_MAX_ERROR_LEN] = {0};
    int ok;

    if (strcmp(action, "status") == 0) {
        ok = c300x_audio_codec_read_status(&status);
    } else if (strcmp(action, "apply") == 0) {
        ok = c300x_audio_codec_apply(&status, error, sizeof(error));
    } else if (strcmp(action, "restore") == 0) {
        ok = c300x_audio_codec_restore(&status, error, sizeof(error));
    } else {
        fprintf(stderr, "fatal: invalid_arguments: --audio-codec needs status|apply|restore\n");
        return 2;
    }
    if (ok) {
        printf(
            "{\"ok\":true,\"state\":\"%s\",\"supported\":%s,\"backup_present\":%s,\"changed\":%s,"
            "\"root_writable\":%s,\"reboot_required\":%s}\n",
            status.state,
            json_bool(status.supported),
            json_bool(status.backup_present),
            json_bool(status.changed),
            json_bool(status.remount_ro_failed),
            json_bool(c300x_audio_codec_reboot_required(&status, NULL))
        );
        return 0;
    }
    printf("{\"ok\":false,\"error\":\"%s\"}\n", error[0] != '\0' ? error : "failed");
    return 1;
}

static void print_json_string(FILE *out, const char *value)
{
    const unsigned char *ptr = (const unsigned char *)(value != NULL ? value : "");

    fputc('"', out);
    for (; *ptr != '\0'; ptr++) {
        switch (*ptr) {
        case '"':
            fputs("\\\"", out);
            break;
        case '\\':
            fputs("\\\\", out);
            break;
        case '\n':
            fputs("\\n", out);
            break;
        case '\r':
            fputs("\\r", out);
            break;
        case '\t':
            fputs("\\t", out);
            break;
        default:
            if (*ptr < 0x20) {
                fprintf(out, "\\u%04x", (unsigned int)*ptr);
            } else {
                fputc((int)*ptr, out);
            }
            break;
        }
    }
    fputc('"', out);
}

static void print_startup_diagnosis(const struct c300x_config *config)
{
    puts("{");
    puts("  \"ok\": true,");
    printf("  \"agent_version\": ");
    print_json_string(stdout, C300X_NATIVE_AGENT_VERSION);
    puts(",");
    printf("  \"config_path\": ");
    print_json_string(stdout, config->config_path);
    puts(",");
    puts("  \"effective_config\": {");
    printf("    \"api_no_auth\": %s,\n", json_bool(config->api_no_auth));
    printf("    \"api_token_configured\": %s,\n", json_bool(config->api_token[0] != '\0'));
    printf("    \"api_token_from_env\": %s,\n", json_bool(config->api_token_from_env));
    printf("    \"listen_host\": ");
    print_json_string(stdout, config->listen_host);
    puts(",");
    printf("    \"api_port\": %u,\n", (unsigned int)config->api_port);
    printf("    \"ui_port\": %u,\n", (unsigned int)config->ui_port);
    printf("    \"allow_lan\": %s,\n", json_bool(config->allow_lan));
    printf("    \"events_udp_enabled\": %s,\n", json_bool(config->events_enabled));
    printf("    \"video_enabled\": %s,\n", json_bool(config->video_enabled));
    printf("    \"display_bridge_enabled\": %s,\n", json_bool(config->display_bridge_enabled));
    printf("    \"maintenance_enabled\": %s\n", json_bool(config->maintenance_enabled));
    puts("  },");
    puts("  \"startup_plan\": {");
    puts("    \"api_listener\": true,");
    puts("    \"ui_listener\": true,");
    printf("    \"udp_events\": %s,\n", json_bool(config->events_enabled));
    printf("    \"video_runtime\": %s,\n", json_bool(config->video_enabled));
    printf("    \"rtsp_bridge\": %s,\n", json_bool(config->video_enabled));
    printf("    \"ring_call_media\": %s,\n", json_bool(config->video_enabled));
    printf("    \"home_call_media\": %s\n", json_bool(config->video_enabled));
    puts("  },");
    puts("  \"side_effects\": {");
    puts("    \"opens_listeners\": false,");
    puts("    \"starts_media\": false,");
    puts("    \"writes_files\": false");
    puts("  }");
    puts("}");
}

int main(int argc, char **argv)
{
    if (argc >= 2 && !strcmp(argv[1], "--c100x-gui-response")) {
        if (argc != 5) return 2;
        return c100x_gui_response_cli(argv[2], argv[3], argv[4]);
    }
    const char *config_path = "config.json";
    int check_config = 0;
    int diagnose_startup = 0;
    int restore_media_patches = 0;
    const char *audio_codec_action = NULL;
    const char *display_touch_action = NULL;
    struct c300x_config config;
    char error[256] = {0};

    if (argc >= 2 && strcmp(argv[1], "--display-qt5") == 0) {
        return c300x_display_qt5_cli(argc - 2, argv + 2);
    }
    for (int index = 1; index < argc; index++) {
        if (strcmp(argv[index], "--config") == 0) {
            if (index + 1 >= argc) {
                fprintf(stderr, "fatal: invalid_arguments: --config requires a path\n");
                print_usage(argv[0]);
                return 2;
            }
            config_path = argv[++index];
        } else if (strcmp(argv[index], "--audio-codec") == 0) {
            if (index + 1 >= argc) {
                fprintf(stderr, "fatal: invalid_arguments: --audio-codec requires an action\n");
                print_usage(argv[0]);
                return 2;
            }
            audio_codec_action = argv[++index];
        } else if (strcmp(argv[index], "--display-touch") == 0) {
            if (index + 1 >= argc) {
                fprintf(stderr, "fatal: invalid_arguments: --display-touch requires an action\n");
                print_usage(argv[0]);
                return 2;
            }
            display_touch_action = argv[++index];
        } else if (strcmp(argv[index], "--restore-media-patches") == 0) {
            restore_media_patches = 1;
        } else if (strcmp(argv[index], "--check-config") == 0) {
            check_config = 1;
        } else if (strcmp(argv[index], "--diagnose-startup") == 0) {
            diagnose_startup = 1;
        } else if (strcmp(argv[index], "--version") == 0) {
            printf("%s\n", C300X_NATIVE_AGENT_VERSION);
            return 0;
        } else {
            fprintf(stderr, "fatal: invalid_arguments: unsupported option: %s\n", argv[index]);
            print_usage(argv[0]);
            return 2;
        }
    }

    if ((restore_media_patches
         || (audio_codec_action && strcmp(audio_codec_action, "status") != 0)
         || (display_touch_action && strcmp(display_touch_action, "status") != 0))
        && !c300x_device_identity_allows_writes()) {
        fprintf(stderr, "Device identity mismatch; no hardware maintenance performed\n");
        return 1;
    }

    if (restore_media_patches) {
        if (!c300x_device_user_remove_smartphone_route(error, sizeof(error))) {
            fprintf(stderr, "Failed to remove smartphone forwarding to HA: %s\n", error);
            return 1;
        }
        if (!c300x_device_routing_remove_patches(error, sizeof(error))) {
            fprintf(stderr, "Failed to restore device routing: %s\n", error);
            return 1;
        }
        if (!c300x_audio_codec_remove_patches(error, sizeof(error))) {
            fprintf(stderr, "Failed to restore media patches: %s\n", error);
            return 1;
        }
        if (!c300x_audio_level_remove_patches(error, sizeof(error))) {
            fprintf(stderr, "Failed to restore the audio state hook: %s\n", error);
            return 1;
        }
        const char *quality_error = "";
        if (!c300x_camera_quality_remove_patches(&quality_error)) {
            fprintf(stderr, "Failed to restore the camera quality: %s\n", quality_error);
            return 1;
        }
        int pending = c300x_media_geometry_state(NULL) == C300X_MEDIA_GEOMETRY_STOCK
            && c300x_camera_running_current_geometry() > C300X_MEDIA_GEOMETRY_STOCK;
        printf("{\"ok\":true,\"media_reboot_required\":%s}\n", json_bool(pending));
        return 0;
    }

    if (audio_codec_action != NULL) {
        return run_audio_codec_cli(audio_codec_action);
    }

    if (display_touch_action != NULL) {
        return c300x_display_touch_cli(display_touch_action);
    }

    if (!c300x_load_config(config_path, &config, error, sizeof(error))) {
        fprintf(stderr, "fatal: config_error: %s\n", error);
        return 2;
    }

    if (diagnose_startup) {
        print_startup_diagnosis(&config);
        return 0;
    }

    if (check_config) {
        printf("config ok\n");
        return 0;
    }

    const int new_station_id = config.station_id[0] == '\0';
    if (new_station_id && !c300x_station_id_create(config.station_id, sizeof(config.station_id))) {
        fprintf(stderr, "fatal: station_id_unavailable: wlan0 has no globally unique MAC address\n");
        return 1;
    }
    if (new_station_id || config.config_migrated) {
        int changed = 0;
        if (!c300x_save_config_if_changed(&config, error, sizeof(error), &changed)) {
            if (new_station_id) {
                fprintf(stderr, "fatal: station_id_not_saved: %s\n", error);
                return 1;
            }
            fprintf(stderr, "warning: config_migration_not_saved: %s\n", error);
        }
    }

    /* Patch subprocesses must use this listener, including custom --config paths. */
    char ui_port[6];
    snprintf(ui_port, sizeof(ui_port), "%u", (unsigned)config.ui_port);
    if (setenv("C300X_QML_UI_PORT", ui_port, 1) != 0) return 1;

    /* The device libcurl must initialize before workers, and only on opt-in. */
    c300x_https_init(config.https_callbacks_enabled);
    (void)signal(SIGPIPE, SIG_IGN);
    c300x_audio_level_start();
    int result = c300x_run(&config);
    c300x_dashboard_touch_close();
    return result;
}
