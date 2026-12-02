/* Prints, for the station the build's paths describe, the answer to every
 * question the agent's modules ask about the model or the firmware, one
 * "name=answer" per line. tests/test_native_device_questions.py runs it on
 * every kind of station and compares with the pinned answers; it also reads
 * each ASK line: the file named there has to contain the expression, as often
 * as the number says, so the answers are those of the agent's own code. */
#include "../src/c300x_agent.h"
#include "../src/camera_catalog.h"
#include "../src/device_detect.h"
#include "../src/firmware_version.h"
#include "../src/picture_source.h"

#include <stdio.h>
#include <string.h>

#define ASK(name, file, times, expression) printf("%s=%d\n", name, (int)(expression))
#define ASK_TEXT(name, file, times, expression) printf("%s=%s\n", name, (expression))

#define C300X_MDNS_SERVICE "_bticino-c300x-agent._tcp.local"
#define C100X_MDNS_SERVICE "_bticino-c100x-agent._tcp.local"

static int shared_sound_device(void)
{
    return c300x_device_display_kind() == C300X_DISPLAY_QT5_RCC;
}

int main(void)
{
    static const char *const models[] = {"C300X", "C100X", "F454", NULL};
    static const char *const firmwares[] = {"1.5.8", "1.5.9", "1.7.19", "1.7.5", "2.0.2", "3.0.6", "3.0.5", "", NULL};
    struct c300x_device_profile profile = c300x_device_profile();
    char version[C300X_MAX_VERSION_LEN];

    resolve_device_firmware(NULL, version, sizeof(version));

    ASK("announce.leftover_restored", "announce.c", 1,
        c300x_device_model() == C300X_DEVICE_MODEL_C300X && c300x_device_identity_allows_writes());
    ASK("announce.recovery_and_play_refused", "announce.c", 2,
        c300x_device_model() != C300X_DEVICE_MODEL_C300X || !c300x_device_identity_allows_writes());
    ASK("announce.supported", "announce_file.c", 1,
        c300x_device_model() == C300X_DEVICE_MODEL_C300X && c300x_device_identity_allows_writes());
    ASK("audio_chip.supported", "audio_chip.c", 1,
        c300x_device_model() == C300X_DEVICE_MODEL_C300X && c300x_device_identity_allows_writes());
    ASK("mic_capture.known_device", "mic_capture_device.c", 1,
        c300x_device_model() == C300X_DEVICE_MODEL_C300X && c300x_device_identity_allows_writes()
        && (c300x_device_display_kind() == C300X_DISPLAY_QT4_ONDISK || shared_sound_device()));
    ASK("mic_capture.shared_sound_device", "mic_capture_device.c", 1,
        c300x_device_display_kind() == C300X_DISPLAY_QT5_RCC);
    ASK("display_alerts.sound_supported", "display_alerts.c", 1,
        c300x_device_model() != C300X_DEVICE_MODEL_C100X
        && c300x_device_identity_allows_writes());
    ASK("audio_codec.apply_restore_and_boot_blocked", "audio_codec.c", 3,
        c300x_device_model() == C300X_DEVICE_MODEL_C100X);
    ASK("answering.refused_for_model", "answering_scope.c", 1,
        c300x_device_model() == C300X_DEVICE_MODEL_C100X);
    ASK("agent_update.adapter_left_out", "agent_update.c", 3,
        c300x_device_model() != C300X_DEVICE_MODEL_C100X);
    ASK("c100x_gui_presence.refused", "c100x_gui_presence.c", 1,
        c300x_device_model() != C300X_DEVICE_MODEL_C100X);
    ASK("c100x_activation.off", "c100x_activation.c", 1,
        profile.model != C300X_DEVICE_MODEL_C100X || profile.model_check == C300X_MODEL_CHECK_MISMATCH);
    ASK_TEXT("mdns.default_name", "mdns.c", 1,
        c300x_device_model() == C300X_DEVICE_MODEL_C100X ? "BTicino C100X" : "BTicino C300X");
    ASK_TEXT("mdns.service", "mdns.c", 1,
        c300x_device_model() == C300X_DEVICE_MODEL_C100X ? C100X_MDNS_SERVICE : C300X_MDNS_SERVICE);
    ASK_TEXT("mdns.model_text", "mdns.c", 1,
        c300x_device_model() == C300X_DEVICE_MODEL_C100X ? "model=C100X" : "model=C300X");
    ASK_TEXT("picture_worker.model", "picture_worker.c", 1,
        c300x_device_model_name(c300x_device_model()));
    ASK("floor_bell.off_for_identity", "floor_bell.c", 1,
        profile.model_check != C300X_MODEL_CHECK_OK);
    ASK("floor_bell.c300x_key", "floor_bell.c", 1,
        profile.model == C300X_DEVICE_MODEL_C300X && (!strcmp(version, "1.7.19")
        || !strcmp(version, "2.0.2") || !strcmp(version, "3.0.6")));
    ASK("floor_bell.c100x_key", "floor_bell.c", 1,
        profile.model == C300X_DEVICE_MODEL_C100X && !strcmp(version, "1.5.8"));
    printf("camera_catalog.firmware_supported=%d\n", c300x_camera_firmware_supported());
    printf("picture_source.station=%d\n",
        picture_source_supported(c300x_device_model_name(c300x_device_model()), version));

    /* What device_detect.c itself answers. */
    printf("device.model=%s\n", c300x_device_model_name(c300x_device_model()));
    printf("device.model_check=%s\n", c300x_device_model_check_name(profile.model_check));
    printf("device.display=%s\n", c300x_display_kind_name(c300x_device_display_kind()));
    printf("device.identity_allows_writes=%d\n", c300x_device_identity_allows_writes());
    printf("device.camera_resolution_fixed=%d\n", c300x_device_camera_resolution_fixed());
    printf("device.camera_has_dual_quality=%d\n", c300x_device_camera_has_dual_quality());
    printf("device.sip_user=%s\n", c300x_device_sip_user());
    printf("device.display_files_patchable=%d\n", c300x_device_display_files_patchable());
    printf("device.display_features=%d\n", c300x_device_display_features());
    printf("device.display_restartable=%d\n", c300x_device_display_restartable());
    printf("device.memo_led_known=%d\n", c300x_device_memo_led_known());
    printf("device.firmware=%s\n", version);

    /* The questions that take the names as arguments, for every pair. */
    for (size_t model = 0; model < sizeof(models) / sizeof(models[0]); model++) {
        for (size_t firmware = 0; firmware < sizeof(firmwares) / sizeof(firmwares[0]); firmware++) {
            printf("picture_source.supported(%s,%s)=%d\n", models[model] ? models[model] : "NULL",
                firmwares[firmware] ? firmwares[firmware] : "NULL",
                picture_source_supported(models[model], firmwares[firmware]));
        }
    }
    for (size_t firmware = 0; firmwares[firmware] != NULL; firmware++) {
        const char *family = "unknown";
        strcpy(version, firmwares[firmware]);
        if (strncmp(version, "1.5.", 4) == 0) family = "1.5.x"; /* ASK self_test.c 1 */
        if (strncmp(version, "1.7.", 4) == 0) family = "1.7.x"; /* ASK self_test.c 1 */
        if (strncmp(version, "2.0.", 4) == 0) family = "2.0.x"; /* ASK self_test.c 1 */
        if (strncmp(version, "3.0.", 4) == 0) family = "3.0.x"; /* ASK self_test.c 1 */
        printf("self_test.firmware_family(%s)=%s\n", version, family);
    }
    return 0;
}
