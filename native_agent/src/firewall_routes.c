#include "firewall_routes.h"

#include "detached_command.h"
#include "firewall_file.h"
#include "http_auth.h"
#include "http_util.h"
#include "json_util.h"
#include "string_util.h"
#include "video_rtsp.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define C300X_FIREWALL_BEGIN "# c300x-native-agent firewall begin"
#define C300X_FIREWALL_END "# c300x-native-agent firewall end"
#define C300X_IPV6_FIREWALL_BEGIN "# c300x-native-agent ipv6 firewall begin"
#define C300X_IPV6_FIREWALL_END "# c300x-native-agent ipv6 firewall end"

struct firewall_workspace {
    char current[C300X_FIREWALL_BUFFER_SIZE];
    char base[C300X_FIREWALL_BUFFER_SIZE];
    char original_backup[C300X_FIREWALL_BUFFER_SIZE];
    char desired[C300X_FIREWALL_BUFFER_SIZE];
};

static const char *family_path(const struct c300x_firewall_family *family, const struct c300x_config *config)
{
    return (const char *)config + family->path;
}

static const char *family_backup_path(const struct c300x_firewall_family *family, const struct c300x_config *config)
{
    return (const char *)config + family->backup_path;
}

static int family_enabled(const struct c300x_firewall_family *family, const struct c300x_config *config)
{
    int enabled;

    memcpy(&enabled, (const char *)config + family->enabled, sizeof(enabled));
    return enabled;
}

static int family_supported(const struct c300x_firewall_family *family, const struct c300x_config *config)
{
    return (
        maintenance_auth_available(config)
        && family_enabled(family, config)
    );
}


static int firewall_block_bounds_for(
    const char *content,
    const char *begin_marker,
    const char *end_marker,
    const char **block_start,
    const char **block_end
)
{
    const char *begin = strstr(content, begin_marker);
    const char *end;
    const char *line_end;

    if (block_start != NULL) {
        *block_start = NULL;
    }
    if (block_end != NULL) {
        *block_end = NULL;
    }
    if (begin == NULL) {
        return 0;
    }
    end = strstr(begin, end_marker);
    if (end == NULL) {
        return -1;
    }
    while (begin > content && begin[-1] != '\n') {
        begin--;
    }
    line_end = strchr(end, '\n');
    if (line_end == NULL) {
        line_end = end + strlen(end);
    } else {
        line_end++;
    }
    if (block_start != NULL) {
        *block_start = begin;
    }
    if (block_end != NULL) {
        *block_end = line_end;
    }
    return 1;
}

static int firewall_remove_block_for(
    const char *content,
    const char *begin_marker,
    const char *end_marker,
    char *out,
    size_t out_len
)
{
    const char *start;
    const char *end;
    size_t prefix_len;

    if (firewall_block_bounds_for(content, begin_marker, end_marker, &start, &end) < 0) {
        return 0;
    }
    if (start == NULL || end == NULL) {
        if (strlen(content) >= out_len) {
            return 0;
        }
        c300x_copy_string(out, out_len, content);
        return 1;
    }
    prefix_len = (size_t)(start - content);
    if (prefix_len + strlen(end) >= out_len) {
        return 0;
    }
    memcpy(out, content, prefix_len);
    memcpy(out + prefix_len, end, strlen(end) + 1);
    while (out[0] != '\0' && strlen(out) > 1 && out[strlen(out) - 1] == '\n' && out[strlen(out) - 2] == '\n') {
        out[strlen(out) - 1] = '\0';
    }
    return 1;
}

static int firewall_remove_all_managed_blocks(
    const char *content,
    char *out,
    size_t out_len
)
{
    char *without_ipv4 = calloc(1, C300X_FIREWALL_BUFFER_SIZE);
    int ok;

    if (without_ipv4 == NULL) {
        return 0;
    }
    ok = firewall_remove_block_for(
        content,
        C300X_FIREWALL_BEGIN,
        C300X_FIREWALL_END,
        without_ipv4,
        C300X_FIREWALL_BUFFER_SIZE
    );
    if (!ok) {
        free(without_ipv4);
        return 0;
    }
    ok = firewall_remove_block_for(
        without_ipv4,
        C300X_IPV6_FIREWALL_BEGIN,
        C300X_IPV6_FIREWALL_END,
        out,
        out_len
    );
    free(without_ipv4);
    return ok;
}

static int firewall_build_managed_content(
    const struct c300x_config *config,
    const char *base,
    char *out,
    size_t out_len
)
{
    const char *separator = "";
    size_t used = 0;

    if (base[0] != '\0' && base[strlen(base) - 1] != '\n') {
        separator = "\n\n";
    } else if (base[0] != '\0') {
        separator = "\n";
    }
    if (!c300x_appendf(
        out,
        out_len,
        &used,
        "%s%s"
        "%s\n"
        "# Managed by c300x-native-agent. Opens the configured API and media ports.\n"
        "if command -v iptables >/dev/null 2>&1; then\n"
        "    if ! iptables -C INPUT -p tcp --dport %u -j ACCEPT 2>/dev/null; then\n"
        "        iptables -A INPUT -p tcp --dport %u -j ACCEPT\n"
        "    fi\n",
        base,
        separator,
        C300X_FIREWALL_BEGIN,
        config->api_port,
        config->api_port
    )) {
        return 0;
    }
    if (config->video_enabled) {
        if (!c300x_appendf(
            out,
            out_len,
            &used,
            "    if ! iptables -C INPUT -p tcp --dport %u -j ACCEPT 2>/dev/null; then\n"
            "        iptables -A INPUT -p tcp --dport %u -j ACCEPT\n"
            "    fi\n"
            "    if ! iptables -C INPUT -p udp --dport %u -j ACCEPT 2>/dev/null; then\n"
            "        iptables -A INPUT -p udp --dport %u -j ACCEPT\n"
            "    fi\n",
            config->video_rtsp_port,
            config->video_rtsp_port,
            C300X_TALKBACK_RTP_PORT,
            C300X_TALKBACK_RTP_PORT
        )) {
            return 0;
        }
    }
    return c300x_appendf(
        out,
        out_len,
        &used,
        "fi\n"
        "%s\n",
        C300X_FIREWALL_END
    );
}

static int firewall_build_ipv6_managed_content(
    const struct c300x_config *config,
    const char *base,
    char *out,
    size_t out_len
)
{
    const char *separator = "";
    size_t used = 0;

    if (base[0] != '\0' && base[strlen(base) - 1] != '\n') {
        separator = "\n\n";
    } else if (base[0] != '\0') {
        separator = "\n";
    }
    if (!c300x_appendf(
        out,
        out_len,
        &used,
        "%s%s"
        "%s\n"
        "# Managed by c300x-native-agent. Opens IPv6 ICMP and configured API/media ports.\n"
        "if command -v ip6tables >/dev/null 2>&1; then\n"
        "    if ! ip6tables -C INPUT -p ipv6-icmp -j ACCEPT 2>/dev/null; then\n"
        "        ip6tables -I INPUT 1 -p ipv6-icmp -j ACCEPT\n"
        "    fi\n"
        "    if ! ip6tables -C INPUT -p tcp --dport %u -j ACCEPT 2>/dev/null; then\n"
        "        ip6tables -I INPUT 1 -p tcp --dport %u -j ACCEPT\n"
        "    fi\n"
        "    if ! ip6tables -C INPUT -p tcp --sport %u -j ACCEPT 2>/dev/null; then\n"
        "        ip6tables -I INPUT 1 -p tcp --sport %u -j ACCEPT\n"
        "    fi\n",
        base,
        separator,
        C300X_IPV6_FIREWALL_BEGIN,
        config->api_port,
        config->api_port,
        config->api_port,
        config->api_port
    )) {
        return 0;
    }
    if (config->video_enabled) {
        if (!c300x_appendf(
            out,
            out_len,
            &used,
            "    if ! ip6tables -C INPUT -p tcp --dport %u -j ACCEPT 2>/dev/null; then\n"
            "        ip6tables -I INPUT 1 -p tcp --dport %u -j ACCEPT\n"
            "    fi\n"
            "    if ! ip6tables -C INPUT -p udp --dport %u -j ACCEPT 2>/dev/null; then\n"
            "        ip6tables -I INPUT 1 -p udp --dport %u -j ACCEPT\n"
            "    fi\n",
            config->video_rtsp_port,
            config->video_rtsp_port,
            C300X_TALKBACK_RTP_PORT,
            C300X_TALKBACK_RTP_PORT
        )) {
            return 0;
        }
    }
    return c300x_appendf(
        out,
        out_len,
        &used,
        "fi\n"
        "%s\n",
        C300X_IPV6_FIREWALL_END
    );
}

static int firewall_apply_runtime_rules(const struct c300x_config *config)
{
    char command[1024];

    if (config->video_enabled) {
        snprintf(
            command,
            sizeof(command),
            "PATH=${C300X_FIREWALL_RUNTIME_PATH:-/sbin:/usr/sbin:/bin:/usr/bin}; export PATH; "
            "if command -v iptables >/dev/null 2>&1; then "
            "iptables -C INPUT -p tcp --dport %u -j ACCEPT 2>/dev/null || iptables -A INPUT -p tcp --dport %u -j ACCEPT; "
            "iptables -C INPUT -p tcp --dport %u -j ACCEPT 2>/dev/null || iptables -A INPUT -p tcp --dport %u -j ACCEPT; "
            "iptables -C INPUT -p udp --dport %u -j ACCEPT 2>/dev/null || iptables -A INPUT -p udp --dport %u -j ACCEPT; "
            "fi",
            config->api_port,
            config->api_port,
            config->video_rtsp_port,
            config->video_rtsp_port,
            C300X_TALKBACK_RTP_PORT,
            C300X_TALKBACK_RTP_PORT
        );
    } else {
        snprintf(
            command,
            sizeof(command),
            "PATH=${C300X_FIREWALL_RUNTIME_PATH:-/sbin:/usr/sbin:/bin:/usr/bin}; export PATH; "
            "if command -v iptables >/dev/null 2>&1; then "
            "iptables -C INPUT -p tcp --dport %u -j ACCEPT 2>/dev/null || iptables -A INPUT -p tcp --dport %u -j ACCEPT; "
            "fi",
            config->api_port,
            config->api_port
        );
    }
    return c300x_run_shell_command(command);
}

static int ipv6_firewall_apply_runtime_rules(const struct c300x_config *config)
{
    char command[1280];

    if (config->video_enabled) {
        snprintf(
            command,
            sizeof(command),
            "PATH=${C300X_FIREWALL_RUNTIME_PATH:-/sbin:/usr/sbin:/bin:/usr/bin}; export PATH; "
            "if command -v ip6tables >/dev/null 2>&1; then "
            "ip6tables -C INPUT -p ipv6-icmp -j ACCEPT 2>/dev/null || ip6tables -I INPUT 1 -p ipv6-icmp -j ACCEPT; "
            "ip6tables -C INPUT -p tcp --dport %u -j ACCEPT 2>/dev/null || ip6tables -I INPUT 1 -p tcp --dport %u -j ACCEPT; "
            "ip6tables -C INPUT -p tcp --sport %u -j ACCEPT 2>/dev/null || ip6tables -I INPUT 1 -p tcp --sport %u -j ACCEPT; "
            "ip6tables -C INPUT -p tcp --dport %u -j ACCEPT 2>/dev/null || ip6tables -I INPUT 1 -p tcp --dport %u -j ACCEPT; "
            "ip6tables -C INPUT -p udp --dport %u -j ACCEPT 2>/dev/null || ip6tables -I INPUT 1 -p udp --dport %u -j ACCEPT; "
            "fi",
            config->api_port,
            config->api_port,
            config->api_port,
            config->api_port,
            config->video_rtsp_port,
            config->video_rtsp_port,
            C300X_TALKBACK_RTP_PORT,
            C300X_TALKBACK_RTP_PORT
        );
    } else {
        snprintf(
            command,
            sizeof(command),
            "PATH=${C300X_FIREWALL_RUNTIME_PATH:-/sbin:/usr/sbin:/bin:/usr/bin}; export PATH; "
            "if command -v ip6tables >/dev/null 2>&1; then "
            "ip6tables -C INPUT -p ipv6-icmp -j ACCEPT 2>/dev/null || ip6tables -I INPUT 1 -p ipv6-icmp -j ACCEPT; "
            "ip6tables -C INPUT -p tcp --dport %u -j ACCEPT 2>/dev/null || ip6tables -I INPUT 1 -p tcp --dport %u -j ACCEPT; "
            "ip6tables -C INPUT -p tcp --sport %u -j ACCEPT 2>/dev/null || ip6tables -I INPUT 1 -p tcp --sport %u -j ACCEPT; "
            "fi",
            config->api_port,
            config->api_port,
            config->api_port,
            config->api_port
        );
    }
    return c300x_run_shell_command(command);
}

static const char *firewall_state_for_content(
    const struct c300x_firewall_family *family,
    const char *content,
    int exists
)
{
    int block_state;

    if (!exists) {
        return "missing";
    }
    block_state = firewall_block_bounds_for(content, family->begin_marker, family->end_marker, NULL, NULL);
    if (block_state > 0) {
        return "patched";
    }
    if (block_state < 0 || strstr(content, family->end_marker) != NULL) {
        return "partial";
    }
    return "original";
}

static void send_firewall_status_body(
    int client_fd,
    const struct c300x_config *config,
    const struct c300x_firewall_family *family,
    const char *state,
    int exists,
    int changed_files
)
{
    const char *path = family_path(family, config);
    const char *backup_path = family_backup_path(family, config);
    char path_json[C300X_JSON_QUOTED_LEN(C300X_MAX_PATH_LEN)];
    char backup_path_json[C300X_JSON_QUOTED_LEN(C300X_MAX_PATH_LEN)];
    char family_json[C300X_JSON_QUOTED_LEN(8)];
    char changed_json[32] = "";
    char body[4096];

    c300x_json_string(family->name, family_json, sizeof(family_json));
    c300x_json_string(path, path_json, sizeof(path_json));
    c300x_json_string(
        backup_path,
        backup_path_json,
        sizeof(backup_path_json)
    );
    if (changed_files >= 0) {
        snprintf(changed_json, sizeof(changed_json), ",\"changed_files\":%d", changed_files);
    }
    snprintf(
        body,
        sizeof(body),
        "{\"ok\":true,\"available\":true,\"state\":\"%s\",\"patched\":%s,"
        "\"family\":%s,\"exists\":%s,\"backup_available\":%s,"
        "\"api_port\":%u,\"rtsp_port\":%u,\"talkback_rtp_port\":%u,\"media_ports_enabled\":%s,"
        "\"path\":%s,\"backup_path\":%s%s}\n",
        state,
        strcmp(state, "patched") == 0 ? "true" : strcmp(state, "partial") == 0 ? "null" : "false",
        family_json,
        exists ? "true" : "false",
        c300x_firewall_backup_available(backup_path) ? "true" : "false",
        config->api_port,
        config->video_rtsp_port,
        C300X_TALKBACK_RTP_PORT,
        config->video_enabled ? "true" : "false",
        path_json,
        backup_path_json,
        changed_json
    );
    c300x_http_send_json(client_fd, 200, "OK", body);
}

static void handle_firewall_status(
    const struct c300x_firewall_family *family,
    int client_fd,
    const struct c300x_config *config,
    const struct request *request
)
{
    char *current = calloc(1, C300X_FIREWALL_BUFFER_SIZE);
    int exists = 0;

    if (current == NULL) {
        c300x_http_send_json(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"out_of_memory\"}\n");
        return;
    }
    if (!maintenance_authorized(config, request)) {
        c300x_http_send_json(client_fd, 403, "Forbidden", "{\"ok\":false,\"error\":\"maintenance_unauthorized\"}\n");
        free(current);
        return;
    }
    if (!family_supported(family, config)) {
        c300x_http_send_json(client_fd, 404, "Not Found", "{\"ok\":false,\"error\":\"maintenance_disabled\"}\n");
        free(current);
        return;
    }
    if (!c300x_firewall_read_file(family_path(family, config), current, C300X_FIREWALL_BUFFER_SIZE, &exists)) {
        c300x_http_send_json(client_fd, 502, "Bad Gateway", "{\"ok\":false,\"error\":\"firewall_status_failed\"}\n");
        free(current);
        return;
    }
    send_firewall_status_body(
        client_fd,
        config,
        family,
        firewall_state_for_content(family, current, exists),
        exists,
        -1
    );
    free(current);
}

int c300x_firewall_apply(
    const struct c300x_firewall_family *family,
    const struct c300x_config *config,
    int *exists,
    int *changed_files,
    char *state,
    size_t state_len
)
{
    const char *path = family_path(family, config);
    const char *backup_path = family_backup_path(family, config);
    struct firewall_workspace *workspace = calloc(1, sizeof(*workspace));
    int current_exists = 0;
    int backup_written = 0;

    if (workspace == NULL) {
        return 0;
    }
    if (!c300x_firewall_read_file(path, workspace->current, sizeof(workspace->current), &current_exists)) {
        free(workspace);
        return 0;
    }
    if (!current_exists) {
        snprintf(state, state_len, "%s", "missing");
        free(workspace);
        return 0;
    }
    if (firewall_block_bounds_for(workspace->current, family->begin_marker, family->end_marker, NULL, NULL) < 0) {
        snprintf(state, state_len, "%s", "partial");
        free(workspace);
        return 0;
    }
    if (!firewall_remove_block_for(
        workspace->current,
        family->begin_marker,
        family->end_marker,
        workspace->base,
        sizeof(workspace->base)
    )) {
        free(workspace);
        return 0;
    }
    if (!firewall_remove_all_managed_blocks(workspace->current, workspace->original_backup, sizeof(workspace->original_backup))) {
        free(workspace);
        return 0;
    }
    if (!family->build_content(config, workspace->base, workspace->desired, sizeof(workspace->desired))) {
        free(workspace);
        return 0;
    }
    if (strcmp(workspace->current, workspace->desired) == 0 && c300x_firewall_backup_available(backup_path)) {
        if (exists != NULL) {
            *exists = current_exists;
        }
        if (changed_files != NULL) {
            *changed_files = 0;
        }
        if (!family->apply_runtime_rules(config)) {
            snprintf(state, state_len, "%s", "runtime_apply_failed");
            free(workspace);
            return 0;
        }
        snprintf(state, state_len, "%s", "patched");
        free(workspace);
        return 1;
    }
    if (!c300x_firewall_install(path, backup_path, workspace->original_backup,
            workspace->current, workspace->desired, &backup_written)) {
        free(workspace);
        return 0;
    }
    if (exists != NULL) {
        *exists = 1;
    }
    if (changed_files != NULL) {
        *changed_files = backup_written;
    }
    if (!family->apply_runtime_rules(config)) {
        /* No boot script with rules iptables just refused. */
        if (strcmp(workspace->current, workspace->desired) != 0 && c300x_firewall_remount(path, "rw")) {
            (void)c300x_firewall_write_file(path, workspace->current, 0755);
            (void)c300x_firewall_remount(path, "ro");
        }
        snprintf(state, state_len, "%s", "runtime_apply_failed");
        free(workspace);
        return 0;
    }
    snprintf(state, state_len, "%s", "patched");
    free(workspace);
    return 1;
}

int c300x_firewall_restore(
    const struct c300x_firewall_family *family,
    const struct c300x_config *config,
    int *exists,
    int *changed_files,
    char *state,
    size_t state_len
)
{
    const char *path = family_path(family, config);
    const char *backup_path = family_backup_path(family, config);
    struct firewall_workspace *workspace = calloc(1, sizeof(*workspace));
    int current_exists = 0;
    int target_written = 0;

    if (workspace == NULL) {
        return 0;
    }
    if (!c300x_firewall_read_file(path, workspace->current, sizeof(workspace->current), &current_exists)) {
        free(workspace);
        return 0;
    }
    if (firewall_block_bounds_for(workspace->current, family->begin_marker, family->end_marker, NULL, NULL) < 0) {
        snprintf(state, state_len, "%s", "partial");
        free(workspace);
        return 0;
    }
    if (!firewall_remove_block_for(
        workspace->current,
        family->begin_marker,
        family->end_marker,
        workspace->desired,
        sizeof(workspace->desired)
    )) {
        free(workspace);
        return 0;
    }
    c300x_firewall_use_matching_backup(backup_path, workspace->desired, sizeof(workspace->desired));
    if (workspace->desired[0] == '\0' && c300x_firewall_backup_available(backup_path)) {
        int backup_exists = 0;
        if (!c300x_firewall_read_file(
            backup_path,
            workspace->desired,
            sizeof(workspace->desired),
            &backup_exists
        ) || !backup_exists) {
            free(workspace);
            return 0;
        }
    }
    if (strcmp(workspace->current, workspace->desired) == 0) {
        if (exists != NULL) {
            *exists = current_exists;
        }
        if (changed_files != NULL) {
            *changed_files = 0;
        }
        snprintf(state, state_len, "%s", firewall_state_for_content(family, workspace->current, current_exists));
        free(workspace);
        return 1;
    }
    (void)c300x_firewall_remount(path, "rw");
    if (workspace->desired[0] == '\0' && !c300x_firewall_backup_available(backup_path)) {
        if (unlink(path) != 0 && errno != ENOENT) {
            (void)c300x_firewall_remount(path, "ro");
            free(workspace);
            return 0;
        }
    } else if (!c300x_firewall_write_file(path, workspace->desired, 0755)) {
        (void)c300x_firewall_remount(path, "ro");
        free(workspace);
        return 0;
    }
    target_written = 1;
    (void)c300x_firewall_remount(path, "ro");
    if (exists != NULL) {
        *exists = workspace->desired[0] != '\0' || c300x_firewall_backup_available(backup_path);
    }
    if (changed_files != NULL) {
        *changed_files = target_written;
    }
    snprintf(state, state_len, "%s", workspace->desired[0] == '\0' ? "missing" : "original");
    free(workspace);
    return 1;
}

static int reapply_after_update(
    const struct c300x_firewall_family *family,
    const struct c300x_config *config,
    int patch_changed,
    struct agent_update_change_summary *summary
)
{
    char state[32] = "unknown";
    char *current;
    int exists = 0;
    int changed_files = 0;
    int active = 0;

    if (!patch_changed || !family_enabled(family, config)) {
        return 1;
    }
    current = malloc(C300X_FIREWALL_BUFFER_SIZE);
    if (current == NULL) {
        return 1;
    }
    if (c300x_firewall_read_file(family_path(family, config), current, C300X_FIREWALL_BUFFER_SIZE, &exists)) {
        active = strcmp(firewall_state_for_content(family, current, exists), "patched") == 0;
    }
    free(current);
    if (!active) {
        return 1;
    }
    if (!c300x_firewall_apply(family, config, &exists, &changed_files, state, sizeof(state))) {
        return 0;
    }
    summary->changed_files += changed_files;
    return 1;
}

int c300x_firewall_reapply_after_update(
    const struct c300x_config *config,
    struct agent_update_change_summary *summary
)
{
    if (summary == NULL) {
        return 1;
    }
    return reapply_after_update(&c300x_firewall_ipv4, config, summary->firewall_patch_changed, summary)
        && reapply_after_update(&c300x_firewall_ipv6, config, summary->ipv6_firewall_patch_changed, summary);
}

static void handle_firewall_action(
    const struct c300x_firewall_family *family,
    struct c300x_http_maintenance *owner,
    int client_fd,
    const struct c300x_config *config,
    const struct request *request,
    const char *action,
    const char *confirmation
)
{
    char state[32] = "unknown";
    int exists = 0;
    int changed_files = 0;
    int ok;

    if (!maintenance_authorized(config, request)) {
        c300x_http_send_json(client_fd, 403, "Forbidden", "{\"ok\":false,\"error\":\"maintenance_unauthorized\"}\n");
        return;
    }
    if (!family_supported(family, config)) {
        c300x_http_send_json(client_fd, 404, "Not Found", "{\"ok\":false,\"error\":\"maintenance_disabled\"}\n");
        return;
    }
    if (!confirm_matches(request, confirmation)) {
        c300x_http_send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"maintenance_confirmation_required\"}\n");
        return;
    }
    ok = strcmp(action, "apply") == 0
        ? c300x_firewall_apply(family, config, &exists, &changed_files, state, sizeof(state))
        : c300x_firewall_restore(family, config, &exists, &changed_files, state, sizeof(state));
    if (!ok) {
        if (strcmp(state, "partial") == 0) {
            c300x_http_send_json(client_fd, 409, "Conflict", "{\"ok\":false,\"error\":\"firewall_partial_patch\"}\n");
            return;
        }
        c300x_http_send_json(client_fd, 502, "Bad Gateway", "{\"ok\":false,\"error\":\"firewall_action_failed\"}\n");
        return;
    }
    if (changed_files > 0) {
        owner->record_write(owner->write_context, family->write_class, action);
    }
    send_firewall_status_body(client_fd, config, family, state, exists, changed_files);
}

const struct c300x_firewall_family c300x_firewall_ipv4 = {
    .name = "ipv4",
    .write_class = "firewall",
    .status_route = "/api/v1/maintenance/firewall",
    .apply_route = "/api/v1/maintenance/firewall/actions/apply",
    .restore_route = "/api/v1/maintenance/firewall/actions/restore",
    .apply_confirmation = "apply_firewall",
    .restore_confirmation = "restore_firewall",
    .begin_marker = C300X_FIREWALL_BEGIN,
    .end_marker = C300X_FIREWALL_END,
    .enabled = offsetof(struct c300x_config, maintenance_firewall_enabled),
    .path = offsetof(struct c300x_config, maintenance_firewall_path),
    .backup_path = offsetof(struct c300x_config, maintenance_firewall_backup_path),
    .build_content = firewall_build_managed_content,
    .apply_runtime_rules = firewall_apply_runtime_rules,
};

const struct c300x_firewall_family c300x_firewall_ipv6 = {
    .name = "ipv6",
    .write_class = "ipv6_firewall",
    .status_route = "/api/v1/maintenance/ipv6-firewall",
    .apply_route = "/api/v1/maintenance/ipv6-firewall/actions/apply",
    .restore_route = "/api/v1/maintenance/ipv6-firewall/actions/restore",
    .apply_confirmation = "apply_ipv6_firewall",
    .restore_confirmation = "restore_ipv6_firewall",
    .begin_marker = C300X_IPV6_FIREWALL_BEGIN,
    .end_marker = C300X_IPV6_FIREWALL_END,
    .enabled = offsetof(struct c300x_config, maintenance_ipv6_firewall_enabled),
    .path = offsetof(struct c300x_config, maintenance_ipv6_firewall_path),
    .backup_path = offsetof(struct c300x_config, maintenance_ipv6_firewall_backup_path),
    .build_content = firewall_build_ipv6_managed_content,
    .apply_runtime_rules = ipv6_firewall_apply_runtime_rules,
};

static int family_route(
    const struct c300x_firewall_family *family,
    struct c300x_http_maintenance *owner,
    int client_fd,
    const struct c300x_config *config,
    const struct request *request
)
{
    if (strcmp(request->method, "GET") == 0 && strcmp(request->path, family->status_route) == 0) {
        handle_firewall_status(family, client_fd, config, request);
        return 1;
    }
    if (strcmp(request->method, "POST") == 0 && strcmp(request->path, family->apply_route) == 0) {
        handle_firewall_action(family, owner, client_fd, config, request, "apply", family->apply_confirmation);
        return 1;
    }
    if (strcmp(request->method, "POST") == 0 && strcmp(request->path, family->restore_route) == 0) {
        handle_firewall_action(family, owner, client_fd, config, request, "restore", family->restore_confirmation);
        return 1;
    }
    return 0;
}

int c300x_firewall_route(
    struct c300x_http_maintenance *owner,
    int client_fd,
    const struct c300x_config *config,
    const struct request *request
)
{
    return family_route(&c300x_firewall_ipv4, owner, client_fd, config, request)
        || family_route(&c300x_firewall_ipv6, owner, client_fd, config, request);
}
