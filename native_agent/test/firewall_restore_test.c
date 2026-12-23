/* The block goes behind the vendor script and comes off without a trace. */
#include <assert.h>
#include "../src/firewall_file.h"
#include "../src/firewall_routes.h"
#include "../src/overlay.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static char g_dir[512];

static void path_in(char *out, size_t len, const char *name)
{
    assert(snprintf(out, len, "%s/%s", g_dir, name) < (int)len);
}

static void put(const char *path, const char *content)
{
    FILE *file = fopen(path, "wb");
    assert(file != NULL);
    assert(fputs(content, file) >= 0);
    assert(fclose(file) == 0);
}

static void expect(const char *path, const char *content)
{
    static char data[C300X_FIREWALL_BUFFER_SIZE];
    int exists = 0;
    assert(c300x_firewall_read_file(path, data, sizeof(data), &exists) && exists);
    if (strcmp(data, content) != 0) {
        fprintf(stderr, "got [%s] want [%s]\n", data, content);
        assert(0);
    }
}

/* The vendor's mode stays (it was chmod 0755); a script whose rules
 * iptables refuses at once is not left behind for the next boot. */
static void apply_tests(struct c300x_config *config, const char *vendor)
{
    static char want[C300X_FIREWALL_BUFFER_SIZE];
    char tools[600], tool[640], state[64];
    struct stat info;
    int exists = 0, changed = 0;

    put(config->maintenance_firewall_path, vendor);
    assert(chmod(config->maintenance_firewall_path, 0500) == 0);
    path_in(tools, sizeof(tools), "tools");
    assert(mkdir(tools, 0700) == 0);
    assert(snprintf(tool, sizeof(tool), "%s/iptables", tools) < (int)sizeof(tool));
    put(tool, "#!/bin/sh\nexit 0\n");
    assert(chmod(tool, 0700) == 0);
    assert(setenv("C300X_FIREWALL_RUNTIME_PATH", tools, 1) == 0);
    assert(c300x_firewall_apply(&c300x_firewall_ipv4, config, &exists, &changed, state, sizeof(state)) && changed == 1);
    assert(stat(config->maintenance_firewall_path, &info) == 0 && (info.st_mode & 07777) == 0500);
    assert(c300x_firewall_ipv4.build_content(config, vendor, want, sizeof(want)));
    expect(config->maintenance_firewall_path, want);
    /* Another port: made from the original again, one block only. */
    config->api_port = 8081;
    assert(c300x_firewall_ipv4.build_content(config, vendor, want, sizeof(want)));
    assert(c300x_firewall_apply(&c300x_firewall_ipv4, config, &exists, &changed, state, sizeof(state)) && changed == 1);
    expect(config->maintenance_firewall_path, want);
    assert(c300x_firewall_apply(&c300x_firewall_ipv4, config, &exists, &changed, state, sizeof(state)) && changed == 0);
    assert(c300x_firewall_restore(&c300x_firewall_ipv4, config, &exists, &changed, state, sizeof(state)));
    expect(config->maintenance_firewall_path, vendor);
    assert(stat(config->maintenance_firewall_path, &info) == 0 && (info.st_mode & 07777) == 0500);

    put(tool, "#!/bin/sh\nexit 1\n");
    assert(!c300x_firewall_apply(&c300x_firewall_ipv4, config, &exists, &changed, state, sizeof(state)));
    assert(strcmp(state, "runtime_apply_failed") == 0);
    expect(config->maintenance_firewall_path, vendor);
    assert(stat(config->maintenance_firewall_path, &info) == 0 && (info.st_mode & 07777) == 0500);
    assert(!c300x_overlay_kept(config->maintenance_firewall_path));
}

/* The start of the agent adds the rules of a block that is kept, laid over
 * or held back, and of no other. */
static void start_tests(struct c300x_config *config)
{
    char tool[640], log[640], held[640], state[64], script[1400];
    int exists = 0, changed = 0;

    path_in(tool, sizeof(tool), "tools/iptables");
    path_in(log, sizeof(log), "start-rules");
    path_in(held, sizeof(held), "store/held");
    snprintf(script, sizeof(script), "#!/bin/sh\n[ \"$1\" = -C ] && exit 1\necho \"$*\" >> %s\n", log);
    put(tool, script);
    config->maintenance_firewall_enabled = 1;
    c300x_firewall_start(config);
    assert(unlink(log) == -1 && errno == ENOENT);
    assert(c300x_firewall_apply(&c300x_firewall_ipv4, config, &exists, &changed, state, sizeof(state)));
    for (int round = 0; round < 2; round++) {
        assert(unlink(log) == 0);
        c300x_firewall_start(config);
        expect(log, "-A INPUT -p tcp --dport 8081 -j ACCEPT\n");
        put(held, "3\n");
    }
    assert(unlink(log) == 0);
    config->maintenance_firewall_enabled = 0;
    c300x_firewall_start(config);
    assert(unlink(log) == -1 && errno == ENOENT);
}

int main(int argc, char **argv)
{
    static struct c300x_config config;
    static char block[C300X_FIREWALL_BUFFER_SIZE];
    static char inserted6[C300X_FIREWALL_BUFFER_SIZE];
    const char *vendor = "#!/bin/sh\niptables -P INPUT DROP\n\n";

    assert(argc == 2 || argc == 3);
    snprintf(g_dir, sizeof(g_dir), "%s", argv[1]);
    path_in(config.maintenance_firewall_path, sizeof(config.maintenance_firewall_path), "iptables");
    path_in(config.maintenance_ipv6_firewall_path, sizeof(config.maintenance_ipv6_firewall_path), "iptables6");
    config.api_port = 8080;
    if (argc == 3) {
        config.video_enabled = strcmp(argv[2], "enabled") == 0;
        config.video_rtsp_port = 7654;
        /* Only the fixture's command stubs are on the runtime rule PATH. */
        assert(setenv("C300X_FIREWALL_RUNTIME_PATH", g_dir, 1) == 0);
        assert(c300x_firewall_ipv4.build_content(&config, "", block, sizeof(block)));
        assert(c300x_firewall_ipv6.build_content(&config, "", inserted6, sizeof(inserted6)));
        fputs(block, stdout);
        fputs(inserted6, stdout);
        assert(c300x_firewall_ipv4.apply_runtime_rules(&config));
        assert(c300x_firewall_ipv6.apply_runtime_rules(&config));
        return 0;
    }

    assert(setenv("C300X_OVERLAY_EMULATE", "1", 1) == 0);
    path_in(block, sizeof(block), "run");
    assert(setenv("C300X_OVERLAY_RUN", block, 1) == 0);
    path_in(block, sizeof(block), "store");
    assert(setenv("C300X_OVERLAY_STORE", block, 1) == 0);
    apply_tests(&config, vendor);
    start_tests(&config);
    return 0;
}
