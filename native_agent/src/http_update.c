#include "http_update.h"

#include "http_runtime.h"
#include "agent_update.h"
#include "detached_command.h"
#include "file_io.h"
#include "firewall_routes.h"
#include "http_auth.h"
#include "json_util.h"
#include "media_base64.h"
#include "root_mount.h"
#include "string_util.h"
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static int parse_file_mode(const char *value, mode_t fallback, mode_t *mode)
{
    char *endptr = NULL;
    long parsed;

    if (mode == NULL) {
        return 0;
    }
    if (value == NULL || value[0] == '\0') {
        *mode = fallback;
        return 1;
    }
    errno = 0;
    parsed = strtol(value, &endptr, 8);
    if (errno != 0 || endptr == value || *endptr != '\0' || parsed < 0 || parsed > 0777) {
        return 0;
    }
    *mode = (mode_t)parsed;
    return 1;
}

void handle_agent_update_status(
    int client_fd,
    const struct c300x_config *config,
    const struct request *request
)
{
    char bundle_hash[C300X_AGENT_BUNDLE_HASH_LEN];
    char agent_version[C300X_MAX_VERSION_LEN];
    char api_version[16];
    char bundle_hash_json[C300X_JSON_QUOTED_LEN(C300X_AGENT_BUNDLE_HASH_LEN)];
    char agent_version_json[C300X_JSON_QUOTED_LEN(C300X_MAX_VERSION_LEN)];
    char api_version_json[64];
    char stage_dir[C300X_MAX_PATH_LEN];
    int staged = 0;
    char body[2048];

    if (!maintenance_authorized(config, request)) {
        send_maintenance_unauthorized(client_fd);
        return;
    }
    (void)read_agent_bundle_metadata(
        config,
        bundle_hash,
        sizeof(bundle_hash),
        agent_version,
        sizeof(agent_version),
        api_version,
        sizeof(api_version)
    );
    if (agent_update_stage_dir(stage_dir, sizeof(stage_dir))) {
        staged = path_is_directory(stage_dir);
    }
    c300x_json_string(bundle_hash, bundle_hash_json, sizeof(bundle_hash_json));
    c300x_json_string(agent_version, agent_version_json, sizeof(agent_version_json));
    c300x_json_string(api_version, api_version_json, sizeof(api_version_json));
    snprintf(
        body,
        sizeof(body),
        "{\"ok\":true,\"supported\":true,\"version\":\"%s\",\"api_version\":\"1\",\"installed_bundle_hash\":%s,\"installed_agent_version\":%s,\"installed_bundle_api_version\":%s,\"staged\":%s}\n",
        C300X_NATIVE_AGENT_VERSION,
        bundle_hash_json,
        agent_version_json,
        api_version_json,
        staged ? "true" : "false"
    );
    send_json(client_fd, 200, "OK", body);
}

void handle_agent_update_prepare(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
)
{
    char bundle_hash[C300X_AGENT_BUNDLE_HASH_LEN];
    char agent_version[C300X_MAX_VERSION_LEN];
    char stage_dir[C300X_MAX_PATH_LEN];
    char bundle_hash_json[C300X_JSON_QUOTED_LEN(C300X_AGENT_BUNDLE_HASH_LEN)];
    char agent_version_json[C300X_JSON_QUOTED_LEN(C300X_MAX_VERSION_LEN)];
    char body[1024];
    size_t used = 0;

    if (!maintenance_authorized(config, request)) {
        send_maintenance_unauthorized(client_fd);
        return;
    }
    c300x_json_string_field(request->body, "bundle_hash", bundle_hash, sizeof(bundle_hash));
    c300x_json_string_field(request->body, "agent_version", agent_version, sizeof(agent_version));
    if (strncmp(bundle_hash, "sha256:", strlen("sha256:")) != 0 || agent_version[0] == '\0') {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_update_metadata\"}\n");
        return;
    }
    if (!agent_update_stage_dir(stage_dir, sizeof(stage_dir))) {
        send_json(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"invalid_agent_dir\"}\n");
        return;
    }
    if (!remove_tree(stage_dir) || !mkdir_p(stage_dir, 0700)) {
        send_json(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"stage_prepare_failed\"}\n");
        return;
    }
    record_agent_write(config, runtime, "agent_update", "prepare");
    c300x_json_string(bundle_hash, bundle_hash_json, sizeof(bundle_hash_json));
    c300x_json_string(agent_version, agent_version_json, sizeof(agent_version_json));
    if (!c300x_appendf(
        body,
        sizeof(body),
        &used,
        "{\"ok\":true,\"prepared\":true,\"bundle_hash\":%s,\"agent_version\":%s}\n",
        bundle_hash_json,
        agent_version_json
    )) {
        send_response_too_large(client_fd);
        return;
    }
    send_json(client_fd, 200, "OK", body);
}

/* A stage that failed is of no further use: each update prepares and uploads
 * again. It lies in RAM, so it goes with every outcome. */
static void drop_update_stage(void)
{
    char stage_dir[C300X_MAX_PATH_LEN];

    if (agent_update_stage_dir(stage_dir, sizeof(stage_dir))) {
        (void)remove_tree(stage_dir);
    }
}

void handle_agent_update_file(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
)
{
    struct agent_update_file_workspace {
        char bundle_path[C300X_MAX_PATH_LEN];
        char stage_path[C300X_MAX_PATH_LEN];
        char data_text[REQUEST_BUFFER_SIZE];
        unsigned char decoded[REQUEST_BUFFER_SIZE];
        char bundle_path_json[C300X_MAX_PATH_JSON_LEN];
        char body[2048];
    };
    struct agent_update_file_workspace *workspace;
    char sha256[65];
    char mode_text[8];
    size_t decoded_len = 0;
    mode_t mode;
    int offset = 0;
    int final = 0;

    if (!maintenance_authorized(config, request)) {
        send_maintenance_unauthorized(client_fd);
        return;
    }
    workspace = calloc(1, sizeof(*workspace));
    if (workspace == NULL) {
        send_json(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"out_of_memory\"}\n");
        return;
    }
    c300x_json_string_field(request->body, "path", workspace->bundle_path, sizeof(workspace->bundle_path));
    c300x_json_string_field(request->body, "sha256", sha256, sizeof(sha256));
    c300x_json_string_field(request->body, "mode", mode_text, sizeof(mode_text));
    c300x_json_string_field(request->body, "data", workspace->data_text, sizeof(workspace->data_text));
    (void)c300x_json_bool_field(request->body, "final", &final);
    if (
        !c300x_json_int_field(request->body, "offset", &offset)
        || !agent_update_stage_path(workspace->bundle_path, workspace->stage_path, sizeof(workspace->stage_path))
        || !parse_file_mode(mode_text, 0600, &mode)
    ) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_update_file\"}\n");
        free(workspace);
        return;
    }
    if (!c300x_media_base64_decode(C300X_BASE64_LENIENT, workspace->data_text, workspace->decoded,
            sizeof(workspace->decoded), &decoded_len)) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_update_data\"}\n");
        free(workspace);
        return;
    }
    if (!write_binary_chunk(workspace->stage_path, workspace->decoded, decoded_len, offset, mode)) {
        drop_update_stage();
        send_json(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"update_file_write_failed\"}\n");
        free(workspace);
        return;
    }
    record_agent_write(config, runtime, "agent_update", "upload_chunk");
    if (final && !sha256_hex_matches(workspace->stage_path, sha256)) {
        drop_update_stage();
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"update_file_hash_mismatch\"}\n");
        free(workspace);
        return;
    }
    c300x_json_string(workspace->bundle_path, workspace->bundle_path_json, sizeof(workspace->bundle_path_json));
    snprintf(
        workspace->body,
        sizeof(workspace->body),
        "{\"ok\":true,\"path\":%s,\"offset\":%d,\"bytes\":%zu,\"final\":%s}\n",
        workspace->bundle_path_json,
        offset,
        decoded_len,
        final ? "true" : "false"
    );
    send_json(client_fd, 200, "OK", workspace->body);
    free(workspace);
}

/* Every answer of an apply comes after the stage is gone: whoever reads it finds no stage left. */
static void answer_staged_update(int client_fd, int status, const char *reason, const char *body)
{
    drop_update_stage();
    send_json(client_fd, status, reason, body);
}

static void apply_staged_update(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
)
{
    struct agent_update_apply_workspace {
        char bundle_hash[C300X_AGENT_BUNDLE_HASH_LEN];
        char staged_bundle_hash[C300X_AGENT_BUNDLE_HASH_LEN];
        char staged_manifest[C300X_MAX_PATH_LEN];
        char installed_manifest_path[C300X_MAX_PATH_LEN];
        char installed_manifest[8192];
        char manifest[8192];
        char body[512];
    };
    struct agent_update_apply_workspace *workspace;
    int truncated = 0;
    int installed_truncated = 0;
    struct agent_update_change_summary summary;

    workspace = calloc(1, sizeof(*workspace));
    if (workspace == NULL) {
        answer_staged_update(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"out_of_memory\"}\n");
        return;
    }
    c300x_json_string_field(request->body, "bundle_hash", workspace->bundle_hash, sizeof(workspace->bundle_hash));
    if (strncmp(workspace->bundle_hash, "sha256:", strlen("sha256:")) != 0) {
        answer_staged_update(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_update_metadata\"}\n");
        free(workspace);
        return;
    }
    if (
        !agent_update_stage_path(
            "device_agent/bundle.json",
            workspace->staged_manifest,
            sizeof(workspace->staged_manifest)
        )
    ) {
        answer_staged_update(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"invalid_agent_dir\"}\n");
        free(workspace);
        return;
    }
    if (
        !read_bounded_text_file(
            workspace->staged_manifest,
            workspace->manifest,
            sizeof(workspace->manifest),
            &truncated
        )
        || truncated
    ) {
        answer_staged_update(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"update_manifest_missing\"}\n");
        free(workspace);
        return;
    }
    if (!agent_update_model_compatible(workspace->manifest)) {
        answer_staged_update(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"update_model_incompatible\"}\n");
        free(workspace);
        return;
    }
    c300x_json_string_field(
        workspace->manifest,
        "bundle_hash",
        workspace->staged_bundle_hash,
        sizeof(workspace->staged_bundle_hash)
    );
    if (
        !constant_time_equal(
            workspace->staged_bundle_hash,
            strlen(workspace->staged_bundle_hash),
            workspace->bundle_hash
        )
    ) {
        answer_staged_update(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"update_bundle_hash_mismatch\"}\n");
        free(workspace);
        return;
    }
    if (
        agent_bundle_manifest_path(
            config,
            workspace->installed_manifest_path,
            sizeof(workspace->installed_manifest_path)
        )
        && !read_bounded_text_file(
            workspace->installed_manifest_path,
            workspace->installed_manifest,
            sizeof(workspace->installed_manifest),
            &installed_truncated
        )
    ) {
        workspace->installed_manifest[0] = '\0';
    }
    if (installed_truncated) {
        workspace->installed_manifest[0] = '\0';
    }
    /* A root this agent left writable is no reason for root_already_writable. */
    c300x_root_close_left_open();
    if (!apply_agent_update_files(config, workspace->manifest, workspace->installed_manifest,
            &summary, c300x_firewall_reapply_after_update)) {
        int status = agent_update_error_status(summary.error);
        answer_staged_update(client_fd, status, status == 409 ? "Conflict" : "Internal Server Error", agent_update_error_json(summary.error));
        free(workspace);
        return;
    }
    record_agent_write(config, runtime, "agent_update", "apply");
    c100x_activation_payload_changed(&runtime->c100x_activation);
    if (summary.runtime_changed && !c300x_run_detached_command(C300X_AGENT_INIT_SCRIPT, "restart", 500)) {
        /* The new files are committed, but the old process is still running. */
        answer_staged_update(client_fd, 500, "Internal Server Error",
            "{\"ok\":false,\"error\":\"update_restart_failed\",\"runtime_changed\":true,\"restart_scheduled\":false}\n");
        free(workspace);
        return;
    }
    snprintf(
        workspace->body,
        sizeof(workspace->body),
        "{\"ok\":true,\"action\":\"agent_update\",\"restart_scheduled\":%s,\"changed_files\":%d,\"runtime_changed\":%s,\"qml_patch_changed\":%s,\"script_changed\":%s,\"firewall_patch_changed\":%s,\"ipv6_firewall_patch_changed\":%s,\"config_schema_changed\":%s,\"manifest_changed\":%s}\n",
        summary.runtime_changed ? "true" : "false",
        summary.changed_files,
        summary.runtime_changed ? "true" : "false",
        summary.qml_patch_changed ? "true" : "false",
        summary.script_changed ? "true" : "false",
        summary.firewall_patch_changed ? "true" : "false",
        summary.ipv6_firewall_patch_changed ? "true" : "false",
        summary.config_schema_changed ? "true" : "false",
        summary.manifest_changed ? "true" : "false"
    );
    answer_staged_update(
        client_fd,
        summary.runtime_changed ? 202 : 200,
        summary.runtime_changed ? "Accepted" : "OK",
        workspace->body
    );
    free(workspace);
}

void handle_agent_update_apply(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
)
{
    if (!maintenance_authorized(config, request)) {
        send_maintenance_unauthorized(client_fd);
        return;
    }
    if (!confirm_matches(request, "update_agent")) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"maintenance_confirmation_required\"}\n");
        return;
    }
    apply_staged_update(client_fd, config, runtime, request);
}

void handle_config_normalize(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
)
{
    char error[C300X_MAX_ERROR_LEN];
    char error_json[C300X_JSON_QUOTED_LEN(C300X_MAX_ERROR_LEN)];
    char body[2048];
    int changed = 0;

    if (!maintenance_authorized(config, request)) {
        send_maintenance_unauthorized(client_fd);
        return;
    }
    if (!confirm_matches(request, "normalize_config")) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"maintenance_confirmation_required\"}\n");
        return;
    }
    if (!c300x_normalize_config(config, error, sizeof(error), &changed)) {
        c300x_json_string(error, error_json, sizeof(error_json));
        snprintf(
            body,
            sizeof(body),
            "{\"ok\":false,\"error\":\"config_save_failed\",\"detail\":%s}\n",
            error_json
        );
        send_json(client_fd, 500, "Internal Server Error", body);
        return;
    }
    if (changed) {
        record_agent_write(config, runtime, "config", "normalize");
    }
    send_json(
        client_fd,
        200,
        "OK",
        changed
            ? "{\"ok\":true,\"action\":\"normalize_config\",\"changed\":true}\n"
            : "{\"ok\":true,\"action\":\"normalize_config\",\"changed\":false}\n"
    );
}
