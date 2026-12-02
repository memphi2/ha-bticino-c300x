/* Reports what the config loader, the save routine and the comparison do, for
 * tests/test_native_config_golden.py to compare with the pinned answers.
 *
 * argv[1] is the working file. Each line on stdin is one case:
 *   <name> TAB <token of C300X_AGENT_TOKEN, or -> TAB <content>
 * with the content the file's text, "@hex:<bytes>", "@missing" (no file) or
 * "@nopath" (load without a path). A name that starts with "!" also prints
 * every member and the saved file, reads the saved file back and saves it a
 * second time; "!base" is kept for the comparisons, and the line "@sweep"
 * changes each member of it in turn. */
#include "../src/c300x_agent.h"

#include <inttypes.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define MEMBERS(X) \
    X(S, listen_host) \
    X(U, api_port) \
    X(U, ui_port) \
    X(I, allow_lan) \
    X(I, display_bridge_enabled) \
    X(I, display_feedback_enabled) \
    X(I, wifi_power_save) \
    X(S, config_path) \
    X(S, device_model) \
    X(S, station_id) \
    X(S, device_firmware) \
    X(I, home_assistant_request_timeout_ms) \
    X(S, api_token) \
    X(S, api_file_token) \
    X(I, api_token_from_env) \
    X(I, api_no_auth) \
    X(I, restart_required) \
    X(S, openwebnet_host) \
    X(U, openwebnet_port) \
    X(I, openwebnet_timeout_ms) \
    X(S, stair_light_default_address) \
    X(S, lock_id) \
    X(S, lock_name) \
    X(S, lock_address) \
    X(I, lock_release_delay_ms) \
    X(I, activations_enabled) \
    X(I, activations_auto_discover) \
    X(I, activations_count) \
    X(I, config_migrated) \
    X(I, maintenance_enabled) \
    X(I, maintenance_ssh_start_enabled) \
    X(I, maintenance_reboot_enabled) \
    X(I, maintenance_reboot_delay_ms) \
    X(I, maintenance_agent_remove_enabled) \
    X(S, maintenance_agent_remove_script) \
    X(I, maintenance_gui_reload_enabled) \
    X(S, maintenance_gui_reload_script) \
    X(I, maintenance_qml_patch_enabled) \
    X(S, maintenance_qml_patch_script) \
    X(I, maintenance_firewall_enabled) \
    X(I, maintenance_ipv6_firewall_enabled) \
    X(S, maintenance_firewall_path) \
    X(S, maintenance_firewall_backup_path) \
    X(S, maintenance_ipv6_firewall_path) \
    X(S, maintenance_ipv6_firewall_backup_path) \
    X(S, maintenance_admin_token) \
    X(I, maintenance_no_auth_allowed) \
    X(I, mdns_enabled) \
    X(S, mdns_name) \
    X(I, events_enabled) \
    X(S, events_group) \
    X(U, events_port) \
    X(I, callback_timeout_ms) \
    X(I, https_callbacks_enabled) \
    X(I, mqtt_enabled) \
    X(S, mqtt_host) \
    X(U, mqtt_port) \
    X(S, mqtt_username) \
    X(S, mqtt_password) \
    X(S, mqtt_client_id) \
    X(S, mqtt_command_host) \
    X(U, mqtt_command_port) \
    X(S, mqtt_command_topic) \
    X(S, mqtt_event_topic) \
    X(S, mqtt_json_event_topic) \
    X(S, mqtt_status_topic) \
    X(S, mqtt_availability_topic) \
    X(I, mqtt_qos) \
    X(I, mqtt_keepalive_seconds) \
    X(I, mqtt_reconnect_initial_seconds) \
    X(I, mqtt_reconnect_max_seconds) \
    X(I, video_enabled) \
    X(I, video_av_high_resolution) \
    X(I, video_av_ring_high_resolution) \
    X(U, video_rtsp_port) \
    X(U, video_rtp_port_start) \
    X(S, video_rtsp_path) \
    X(S, video_rtsp_video_path) \
    X(S, video_rtsp_recorder_path) \
    X(S, video_rtsp_username) \
    X(S, video_rtsp_password) \
    X(S, video_sip_domain) \
    X(S, video_sip_devaddr) \
    X(S, video_sip_local_ip) \
    X(U, video_sip_local_port) \
    X(I, video_sip_use_tcp) \
    X(I, answering_machine_messages_enabled) \
    X(S, answering_machine_messages_root) \
    X(I, answering_machine_messages_watch) \
    X(I, answering_machine_messages_max) \
    X(I, system_metrics_enabled) \
    X(I, system_metrics_watch) \
    X(I, system_metrics_sample_interval_seconds) \
    X(I, system_metrics_heartbeat_seconds) \
    X(I, system_metrics_change_percent) \
    X(I, memos_enabled) \
    X(S, memos_text_root) \
    X(S, memos_voice_root) \
    X(S, memos_records_dir) \
    X(I, memos_watch) \
    X(I, memos_max)

#define ACTIVATION_MEMBERS(X) \
    X(S, id) X(S, name) X(S, type) X(S, address_mode) X(S, address) \
    X(S, press_command) X(S, release_command) X(I, hold_ms)

static const char *working_path;
static uint64_t hash;
static int verbose;

static void hash_bytes(const void *data, size_t len)
{
    const unsigned char *bytes = data;
    for (size_t index = 0; index < len; index++) {
        hash = (hash ^ bytes[index]) * UINT64_C(1099511628211);
    }
}

static void hash_start(void)
{
    hash = UINT64_C(14695981039346656037);
}

/* One member: into the hash, and as a line when the case asks for it. The
 * working file's own name is not part of the answer. */
static void report(const char *name, int index, const char *member, const char *text)
{
    hash_bytes(name, strlen(name));
    hash_bytes(&index, sizeof(index));
    hash_bytes(member, strlen(member) + 1);
    hash_bytes(text, strlen(text) + 1);
    if (!verbose) {
        return;
    }
    if (index >= 0) {
        printf("D\t%s[%d].%s=", name, index, member);
    } else {
        printf("D\t%s=", member);
    }
    for (const unsigned char *ch = (const unsigned char *)text; *ch != '\0'; ch++) {
        if (*ch < 0x20 || *ch > 0x7e || *ch == '\\') {
            printf("\\x%02x", *ch);
        } else {
            putchar(*ch);
        }
    }
    putchar('\n');
}

static void report_number(const char *name, int index, const char *member, long value)
{
    char text[32];
    snprintf(text, sizeof(text), "%ld", value);
    report(name, index, member, text);
}

static void dump(const struct c300x_config *config)
{
    hash_start();
#define DUMP_S(member) report("", -1, #member, strcmp(#member, "config_path") == 0 \
        ? (strcmp(config->member, working_path) == 0 ? "<file>" : config->member) : config->member);
#define DUMP_I(member) report_number("", -1, #member, config->member);
#define DUMP_U(member) report_number("", -1, #member, config->member);
#define DUMP(kind, member) DUMP_##kind(member)
    MEMBERS(DUMP)
#undef DUMP_S
#undef DUMP_I
#undef DUMP_U
    for (int index = 0; index < C300X_MAX_ACTIVATIONS; index++) {
        const struct c300x_activation *item = &config->activations[index];
#define DUMP_S(member) report("activations", index, #member, item->member);
#define DUMP_I(member) report_number("activations", index, #member, item->member);
        ACTIVATION_MEMBERS(DUMP)
#undef DUMP_S
#undef DUMP_I
#undef DUMP
    }
}

static int write_working_file(const char *content)
{
    FILE *file;

    (void)unlink(working_path);
    if (strcmp(content, "@missing") == 0 || strcmp(content, "@nopath") == 0) {
        return 1;
    }
    file = fopen(working_path, "wb");
    if (file == NULL) {
        return 0;
    }
    if (strncmp(content, "@hex:", 5) == 0) {
        for (const char *ptr = content + 5; ptr[0] != '\0' && ptr[1] != '\0'; ptr += 2) {
            unsigned int byte = 0;
            if (sscanf(ptr, "%2x", &byte) != 1) {
                fclose(file);
                return 0;
            }
            fputc((int)byte, file);
        }
    } else {
        fputs(content, file);
    }
    return fclose(file) == 0;
}

/* The file's hash; with show, also its bytes as hex. 0 without a file. */
static uint64_t working_file_hash(int show)
{
    FILE *file = fopen(working_path, "rb");
    int ch;

    if (file == NULL) {
        return 0;
    }
    hash_start();
    if (show) {
        printf("F\t");
    }
    while ((ch = fgetc(file)) != EOF) {
        unsigned char byte = (unsigned char)ch;
        hash_bytes(&byte, 1);
        if (show) {
            printf("%02x", byte);
        }
    }
    if (show) {
        putchar('\n');
    }
    fclose(file);
    return hash;
}

static void sweep(const struct c300x_config *base, struct c300x_config *changed)
{
    unsigned char *bytes = (unsigned char *)changed;
    size_t noticed = 0;

#define SWEEP_S(owner, member) owner member[0] = owner member[0] == 'x' ? 'y' : 'x';
#define SWEEP_I(owner, member) owner member ^= 1;
#define SWEEP_U(owner, member) owner member ^= 1;
#define SWEEP(kind, member) \
    memcpy(changed, base, sizeof(*changed)); \
    SWEEP_##kind(changed->, member) \
    printf("E\t%s\t%d%d\n", #member, c300x_config_persisted_equal(base, changed), \
        c300x_config_persisted_equal(changed, base));
    MEMBERS(SWEEP)
#undef SWEEP
    for (int index = 0; index < C300X_MAX_ACTIVATIONS; index++) {
#define SWEEP(kind, member) \
        memcpy(changed, base, sizeof(*changed)); \
        SWEEP_##kind(changed->activations[index]., member) \
        printf("E\tactivations[%d].%s\t%d%d\n", index, #member, \
            c300x_config_persisted_equal(base, changed), c300x_config_persisted_equal(changed, base));
        ACTIVATION_MEMBERS(SWEEP)
#undef SWEEP
    }
    /* Every byte of the structure, so no member can be missing above. */
    hash_start();
    for (size_t offset = 0; offset < sizeof(*changed); offset++) {
        unsigned char differs;
        memcpy(changed, base, sizeof(*changed));
        bytes[offset] ^= 0x01;
        if (offset >= offsetof(struct c300x_config, activations_count)
            && offset < offsetof(struct c300x_config, activations_count) + sizeof(int)
            && (changed->activations_count < 0 || changed->activations_count > C300X_MAX_ACTIVATIONS)) {
            continue; /* a count outside the list is not a config */
        }
        differs = !c300x_config_persisted_equal(base, changed);
        hash_bytes(&differs, 1);
        noticed += differs;
    }
    printf("B\t%zu\t%016" PRIx64 "\n", noticed, hash);
}

int main(int argc, char **argv)
{
    struct c300x_config *config = calloc(1, sizeof(*config));
    struct c300x_config *again = calloc(1, sizeof(*again));
    struct c300x_config *base = calloc(1, sizeof(*base));
    size_t capacity = 4 * 1024 * 1024;
    char *line = malloc(capacity);
    int have_base = 0;

    if (argc != 2 || config == NULL || again == NULL || base == NULL || line == NULL) {
        return 2;
    }
    working_path = argv[1];
    while (fgets(line, (int)capacity, stdin) != NULL) {
        char error[C300X_MAX_ERROR_LEN] = "";
        char save_error[C300X_MAX_ERROR_LEN] = "";
        char *name = line;
        char *token;
        char *content;
        uint64_t dump_hash;
        uint64_t saved_hash = 0;
        int ok;
        int save_ok = -1;
        int changed = -1;
        int resave_changed = -1;
        int same_again = -1;

        line[strcspn(line, "\n")] = '\0';
        if (strcmp(line, "@sweep") == 0) {
            if (!have_base) {
                return 3;
            }
            sweep(base, again);
            continue;
        }
        token = strchr(name, '\t');
        content = token != NULL ? strchr(token + 1, '\t') : NULL;
        if (content == NULL) {
            return 4;
        }
        *token++ = '\0';
        *content++ = '\0';
        verbose = name[0] == '!';
        if (strcmp(token, "-") == 0) {
            unsetenv("C300X_AGENT_TOKEN");
        } else {
            setenv("C300X_AGENT_TOKEN", token, 1);
        }
        if (!write_working_file(content)) {
            return 5;
        }
        /* The loader starts from the defaults; make sure nothing else shows. */
        memset(config, 0x5a, sizeof(*config));
        ok = c300x_load_config(strcmp(content, "@nopath") == 0 ? NULL : working_path,
            config, error, sizeof(error));
        printf("C\t%s\n", name);
        dump(config);
        dump_hash = hash;
        if (ok && strcmp(content, "@nopath") != 0) {
            save_ok = c300x_save_config_if_changed(config, save_error, sizeof(save_error), &changed);
            saved_hash = working_file_hash(verbose);
            if (save_ok && verbose) {
                memset(again, 0x5a, sizeof(*again));
                same_again = c300x_load_config(working_path, again, error, sizeof(error))
                    && c300x_config_persisted_equal(config, again)
                    && c300x_config_persisted_equal(again, config);
                if (!c300x_save_config_if_changed(again, save_error, sizeof(save_error), &resave_changed)) {
                    resave_changed = -2;
                }
            }
        }
        if (strcmp(name, "!base") == 0) {
            if (!ok) {
                return 6;
            }
            memcpy(base, config, sizeof(*base));
            have_base = 1;
        }
        printf("R\t%d\t%s\t%016" PRIx64 "\t%d\t%d\t%s\t%016" PRIx64 "\t%d\t%d\t%d%d\n",
            ok, error, dump_hash, save_ok, changed, save_error, saved_hash, resave_changed, same_again,
            have_base ? c300x_config_persisted_equal(base, config) : -1,
            have_base ? c300x_config_persisted_equal(config, base) : -1);
    }
    free(line);
    free(base);
    free(again);
    free(config);
    return 0;
}
