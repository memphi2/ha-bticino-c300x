#ifndef C300X_MEDIA_SIP_CONFIG_H
#define C300X_MEDIA_SIP_CONFIG_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

struct c300x_config;

bool c300x_sip_domain_from_config(
    const struct c300x_config *config,
    char *domain,
    size_t domain_len
);

bool c300x_sip_local_endpoint_from_config(
    const struct c300x_config *config,
    char *local_ip,
    size_t local_ip_len,
    uint16_t *local_port,
    const char **transport
);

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
);

#endif
