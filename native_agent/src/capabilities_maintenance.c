#include "capabilities_maintenance.h"
#include "device_profile.h"

#include <stdio.h>
#include <string.h>

int c300x_capabilities_maintenance_json(const struct c300x_config *config,
    const struct c300x_capabilities_context *context, char *out, size_t out_len)
{
    int maintenance_supported = context->maintenance_supported;
    const char *maintenance = maintenance_supported ? "true" : "false";
    const char *qml_patch = maintenance_supported && config->maintenance_qml_patch_enabled ? "true" : "false";
    const char *ssh = maintenance_supported && config->maintenance_ssh_start_enabled ? "true" : "false";
    const char *firewall = maintenance_supported && config->maintenance_firewall_enabled ? "true" : "false";
    const char *firewall6 = maintenance_supported && config->maintenance_ipv6_firewall_enabled ? "true" : "false";
    int codec_apply_allowed = c300x_device_codec_switchable();
    int written = snprintf(out, out_len,
        "\"maintenance\":{\"supported\":%s,\"ssh_start\":%s,\"ssh_stop\":%s,\"ssh_status\":%s,\"reboot\":%s,\"agent_remove\":%s,\"agent_restart\":%s,\"agent_update\":%s,\"config_normalize\":%s,\"device_user_status\":%s,\"device_user_ensure\":%s,\"mqtt_status\":%s,\"mqtt_config\":%s,\"legacy_mqtt_status\":%s,\"legacy_mqtt_config\":%s,\"legacy_mqtt_migrate\":%s,\"gui_reload\":%s,\"firewall_status\":%s,\"firewall_apply\":%s,\"firewall_restore\":%s,\"ipv6_firewall_status\":%s,\"ipv6_firewall_apply\":%s,\"ipv6_firewall_restore\":%s,\"qml_status\":%s,\"qml_patch\":%s,\"qml_core_patch\":%s,\"qml_core_restore\":%s,\"qml_restore\":%s,\"audio_codec_status\":%s,\"audio_codec_apply\":%s,\"audio_codec_restore\":%s,\"video_resolution_live\":%s,\"video_resolution_ring\":%s,\"camera_quality\":%s%s%s},",
        maintenance,
        ssh, ssh, ssh,
        (maintenance_supported && config->maintenance_reboot_enabled) ? "true" : "false",
        (maintenance_supported && config->maintenance_agent_remove_enabled) ? "true" : "false",
        maintenance,
        maintenance,
        maintenance,
        maintenance,
        maintenance,
        maintenance,
        maintenance,
        maintenance,
        maintenance,
        maintenance,
        (maintenance_supported && config->maintenance_gui_reload_enabled) ? "true" : "false",
        firewall, firewall, firewall,
        firewall6, firewall6, firewall6,
        qml_patch,
        qml_patch,
        qml_patch,
        qml_patch,
        qml_patch,
        maintenance,
        (maintenance_supported && codec_apply_allowed) ? "true" : "false",
        /* Explicit recovery is checked against the managed backups by the core. */
        maintenance,
        (maintenance_supported && config->video_enabled && !context->camera_resolution_fixed) ? "true" : "false",
        (maintenance_supported && config->video_enabled && context->video_resolution_ring) ? "true" : "false",
        /* Firmware 3.0.x too: there it sets the low stream. */
        (maintenance_supported && config->video_enabled) ? "true" : "false",
        (maintenance_supported && config->video_enabled && context->camera_quality_dual)
            ? ",\"camera_quality_low\":true" : "",
        maintenance_supported && config->maintenance_reboot_enabled ? ",\"display_channel\":true" : "");

    return written >= 0 && (size_t)written < out_len;
}
