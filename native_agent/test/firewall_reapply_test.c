/* After an agent update the firewall blocks are written again: each family
 * only when its own patch changed, its switch is on and its block is in the
 * boot script. firewall_reapply_test DIR */
#include <assert.h>
#include "../src/firewall_file.h"
#include "../src/firewall_routes.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#define VENDOR "#!/bin/sh\niptables -P INPUT DROP\n"

static struct c300x_config g_config;
static char g_old[2][C300X_FIREWALL_BUFFER_SIZE];
static char g_new[2][C300X_FIREWALL_BUFFER_SIZE];

static const struct c300x_firewall_family *family(int ipv6)
{
    return ipv6 ? &c300x_firewall_ipv6 : &c300x_firewall_ipv4;
}

static char *script(int ipv6)
{
    return ipv6 ? g_config.maintenance_ipv6_firewall_path : g_config.maintenance_firewall_path;
}

static void put(const char *path, const char *content, int mode)
{
    FILE *file = fopen(path, "wb");
    assert(file != NULL);
    assert(fputs(content, file) >= 0);
    assert(fchmod(fileno(file), (mode_t)mode) == 0);
    assert(fclose(file) == 0);
}

/* 1 when the family's script holds the block for the current ports, 0 when
 * it still holds the old one, 2 when it is the plain vendor script. */
static int written(int ipv6)
{
    static char data[C300X_FIREWALL_BUFFER_SIZE];
    int exists = 0;

    assert(c300x_firewall_read_file(script(ipv6), data, sizeof(data), &exists) && exists);
    if (strcmp(data, g_new[ipv6]) == 0) {
        return 1;
    }
    if (strcmp(data, g_old[ipv6]) == 0) {
        return 0;
    }
    assert(strcmp(data, VENDOR) == 0);
    return 2;
}

static void check(int enabled4, int enabled6, int changed4, int changed6, int want4, int want6)
{
    struct agent_update_change_summary summary;

    memset(&summary, 0, sizeof(summary));
    for (int ipv6 = 0; ipv6 < 2; ipv6++) {
        put(script(ipv6), g_old[ipv6], 0755);
    }
    g_config.maintenance_firewall_enabled = enabled4;
    g_config.maintenance_ipv6_firewall_enabled = enabled6;
    summary.firewall_patch_changed = changed4;
    summary.ipv6_firewall_patch_changed = changed6;
    assert(c300x_firewall_reapply_after_update(&g_config, &summary));
    if (written(0) != want4 || written(1) != want6) {
        fprintf(stderr, "enabled %d/%d changed %d/%d: IPv4 written %d, IPv6 written %d, want %d/%d\n",
                enabled4, enabled6, changed4, changed6, written(0), written(1), want4, want6);
        exit(1);
    }
    assert((summary.changed_files > 0) == (want4 || want6));
}

int main(int argc, char **argv)
{
    char tool[600];

    assert(argc == 2);
    assert(snprintf(g_config.maintenance_firewall_path, sizeof(g_config.maintenance_firewall_path),
                    "%s/iptables", argv[1]) < (int)sizeof(g_config.maintenance_firewall_path));
    assert(snprintf(g_config.maintenance_firewall_backup_path, sizeof(g_config.maintenance_firewall_backup_path),
                    "%s/iptables.orig", argv[1]) < (int)sizeof(g_config.maintenance_firewall_backup_path));
    assert(snprintf(g_config.maintenance_ipv6_firewall_path, sizeof(g_config.maintenance_ipv6_firewall_path),
                    "%s/ip6tables", argv[1]) < (int)sizeof(g_config.maintenance_ipv6_firewall_path));
    assert(snprintf(g_config.maintenance_ipv6_firewall_backup_path,
                    sizeof(g_config.maintenance_ipv6_firewall_backup_path), "%s/ip6tables.orig", argv[1])
           < (int)sizeof(g_config.maintenance_ipv6_firewall_backup_path));
    /* The kernel tables are the stand-ins' business: every rule is taken. */
    assert(snprintf(tool, sizeof(tool), "%s/tools", argv[1]) < (int)sizeof(tool));
    assert(mkdir(tool, 0700) == 0);
    assert(setenv("C300X_FIREWALL_RUNTIME_PATH", tool, 1) == 0);
    assert(snprintf(tool, sizeof(tool), "%s/tools/iptables", argv[1]) < (int)sizeof(tool));
    put(tool, "#!/bin/sh\nexit 0\n", 0700);
    assert(snprintf(tool, sizeof(tool), "%s/tools/ip6tables", argv[1]) < (int)sizeof(tool));
    put(tool, "#!/bin/sh\nexit 0\n", 0700);

    /* The blocks the old agent wrote, and those of the new one, which
     * allows another port. */
    g_config.api_port = 8080;
    for (int ipv6 = 0; ipv6 < 2; ipv6++) {
        assert(family(ipv6)->build_content(&g_config, VENDOR, g_old[ipv6], sizeof(g_old[ipv6])));
        put(ipv6 ? g_config.maintenance_ipv6_firewall_backup_path : g_config.maintenance_firewall_backup_path,
            VENDOR, 0644);
    }
    g_config.api_port = 8081;
    for (int ipv6 = 0; ipv6 < 2; ipv6++) {
        assert(family(ipv6)->build_content(&g_config, VENDOR, g_new[ipv6], sizeof(g_new[ipv6])));
        assert(strcmp(g_old[ipv6], g_new[ipv6]) != 0);
    }

    /* enabled IPv4/IPv6, patch changed IPv4/IPv6, rewritten IPv4/IPv6 */
    check(1, 0, 1, 1, 1, 0);
    check(0, 1, 1, 1, 0, 1);
    check(1, 1, 1, 1, 1, 1);
    check(1, 1, 1, 0, 1, 0);
    check(1, 1, 0, 1, 0, 1);
    check(1, 1, 0, 0, 0, 0);
    check(0, 0, 1, 1, 0, 0);

    /* A family whose block was taken out stays the vendor's script. */
    put(g_config.maintenance_firewall_path, VENDOR, 0755);
    put(g_config.maintenance_ipv6_firewall_path, g_old[1], 0755);
    g_config.maintenance_firewall_enabled = 1;
    g_config.maintenance_ipv6_firewall_enabled = 1;
    {
        struct agent_update_change_summary summary;
        memset(&summary, 0, sizeof(summary));
        summary.firewall_patch_changed = 1;
        summary.ipv6_firewall_patch_changed = 1;
        assert(c300x_firewall_reapply_after_update(&g_config, &summary));
    }
    assert(written(0) == 2 && written(1) == 1);
    puts("ok");
    return 0;
}
