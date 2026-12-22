#include "media_sip_config.h"

#include "c300x_agent.h"
#include "device_user.h"
#include "media_sip_dialog.h"

#include <stdio.h>
#include <string.h>

#define SIP_DOMAIN_FILE "/etc/flexisip/domain-registration.conf"

static bool copy_checked(char *out, size_t out_len, const char *value) {
    if (out == NULL || out_len == 0 || value == NULL) {
        return false;
    }
    if (snprintf(out, out_len, "%s", value) >= (int)out_len) {
        out[0] = '\0';
        return false;
    }
    return true;
}

static bool sip_string_is_safe(const char *value) {
    if (value == NULL || value[0] == '\0') {
        return false;
    }
    for (const char *ptr = value; *ptr != '\0'; ptr++) {
        if (*ptr == ' ' || *ptr == '\t' || *ptr == '\r' || *ptr == '\n' || *ptr == '<' || *ptr == '>') {
            return false;
        }
    }
    return true;
}

static bool read_sip_domain(char *domain, size_t domain_len) {
    FILE *fp = fopen(SIP_DOMAIN_FILE, "r");
    if (fp == NULL) {
        return false;
    }
    if (fgets(domain, (int)domain_len, fp) == NULL) {
        fclose(fp);
        return false;
    }
    fclose(fp);
    for (char *p = domain; *p != '\0'; p++) {
        if (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') {
            *p = '\0';
            break;
        }
    }
    return domain[0] != '\0';
}

bool c300x_sip_domain_from_config(
    const struct c300x_config *config,
    char *domain,
    size_t domain_len
) {
    if (config != NULL && config->video_sip_domain[0] != '\0') {
        return copy_checked(domain, domain_len, config->video_sip_domain) && sip_string_is_safe(domain);
    }
    return read_sip_domain(domain, domain_len);
}

bool c300x_sip_local_endpoint_from_config(
    const struct c300x_config *config,
    char *local_ip,
    size_t local_ip_len,
    uint16_t *local_port,
    const char **transport
) {
    const char *configured_ip = "127.0.0.1";
    uint16_t configured_port = C300X_MEDIA_SIP_DEFAULT_PORT;

    if (config != NULL && config->video_sip_local_ip[0] != '\0') {
        configured_ip = config->video_sip_local_ip;
    }
    if (strcmp(configured_ip, "localhost") == 0) {
        configured_ip = "127.0.0.1";
    }
    if (!copy_checked(local_ip, local_ip_len, configured_ip)) {
        return false;
    }
    if (config != NULL && config->video_sip_local_port != 0) {
        configured_port = config->video_sip_local_port;
    }
    if (local_port != NULL) {
        *local_port = configured_port;
    }
    if (transport != NULL) {
        *transport = (config == NULL || config->video_sip_use_tcp) ? "TCP" : "UDP";
    }
    return true;
}

bool c300x_media_identity_from_flexisip(
    const char *domain_hint,
    char *domain,
    size_t domain_len,
    char *from_user,
    size_t from_user_len,
    char *from_aor,
    size_t from_aor_len,
    char *to_aor,
    size_t to_aor_len
) {
    struct c300x_device_user_identity identity;

    if (!c300x_device_user_media_identity(domain_hint, &identity)) {
        return false;
    }
    return copy_checked(domain, domain_len, identity.domain)
        && copy_checked(from_user, from_user_len, identity.from_user)
        && copy_checked(from_aor, from_aor_len, identity.from_aor)
        && copy_checked(to_aor, to_aor_len, identity.to_aor);
}
