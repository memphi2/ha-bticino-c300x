/* Exercise persistence and kernel admission with no live module operations. */
#define _LARGEFILE64_SOURCE
#include <assert.h>
#include <stdarg.h>
#include "wlan_filter.c"

static int loads, unloads, fail_delete, left_loaded, registered = 1;
static const struct target *fixture;
static int index_of_fixture;
static const char *const versions[] = {"1.7.19", "2.0.2", "1.5.8"};

long __wrap_syscall(long number, ...)
{
    if (number == SYS_init_module) {
        if (left_loaded) { errno = EEXIST; return -1; }
        ++loads;
        return 0;
    }
    assert(number == SYS_delete_module);
    if (fail_delete) { errno = EBUSY; return -1; }
    left_loaded = 0;
    ++unloads;
    return 0;
}

FILE *__real_fopen(const char *, const char *);
FILE *__wrap_fopen(const char *path, const char *mode)
{
    if (strcmp(path, FILTER_SYS "/parameters/attached")) return __real_fopen(path, mode);
    return fmemopen(registered ? "Y" : "N", 1, "r");
}

int agent_base_dir(const struct c300x_config *config, char *out, size_t size)
{
    (void)config;
    return snprintf(out, size, ".") == 1;
}

struct c300x_device_profile c300x_device_profile(void)
{
    return (struct c300x_device_profile){.model = index_of_fixture == 2 ? C300X_DEVICE_MODEL_C100X : C300X_DEVICE_MODEL_C300X, .model_check = C300X_MODEL_CHECK_OK};
}

void c300x_device_declared_firmware(char *out, size_t size)
{
    snprintf(out, size, "%s", versions[index_of_fixture]);
}

int __wrap_uname(struct utsname *info)
{
    snprintf(info->release, sizeof(info->release), "%s", fixture->release);
    return 0;
}

int __wrap_c300x_sha256_file_hex(const char *path, char *out, size_t len)
{
    assert(!strcmp(path, "/proc/config.gz"));
    snprintf(out, len, "%s", fixture->config_hash);
    return 1;
}

int main(int argc, char **argv)
{
    assert(argc == 4);
    index_of_fixture = atoi(argv[1]);
    fixture = &targets[index_of_fixture];
    struct c300x_device_profile dev = c300x_device_profile();
    assert(current_target() == fixture);
    assert(!match(dev, "3.0.6", fixture->release, fixture->config_hash));
    assert(!match(dev, versions[index_of_fixture], "other", fixture->config_hash));
    assert(!match(dev, versions[index_of_fixture], fixture->release, "other"));
    struct c300x_device_profile other = dev;
    other.model = dev.model == C300X_DEVICE_MODEL_C300X ? C300X_DEVICE_MODEL_C100X : C300X_DEVICE_MODEL_C300X;
    assert(!match(other, versions[index_of_fixture], fixture->release, fixture->config_hash));
    dev.model_check = C300X_MODEL_CHECK_UNREAD;
    assert(!match(dev, versions[index_of_fixture], fixture->release, fixture->config_hash));

    struct target test = *fixture;
    if (strcmp(argv[2], "real")) {
        test.module_hash = argv[2];
        test.size = 32;
    }
    const char *path = "./station_llc.ko";
    c300x_wlan_filter_start(NULL);
    assert(!loads);
    assert(!install(fixture, path, "{}"));
    assert(!install(&targets[(atoi(argv[1]) + 1) % 3], path, argv[3]));
    assert(!loads && access(path, F_OK));
    registered = 0;
    assert(!install(&test, path, argv[3]));
    assert(loads == 1 && unloads == 1 && access(path, F_OK));
    registered = 1;
    assert(install(&test, path, argv[3]));
    assert(owned && !access(path, F_OK));
    assert(install(&test, path, argv[3]) && loads == 2);
    fail_delete = 1;
    assert(!unload() && owned);
    fail_delete = 0;
    c300x_wlan_filter_stop();
    assert(!owned && unloads == 2);
    /* An agent that was killed left the module loaded. */
    left_loaded = fail_delete = 1;
    assert(!install(&test, path, argv[3]) && !owned);
    fail_delete = 0;
    assert(install(&test, path, argv[3]) && owned && !left_loaded);
    c300x_wlan_filter_stop();
    assert(!owned);
    c300x_wlan_filter_start(NULL);
    assert(owned == !strcmp(argv[2], "real"));
    c300x_wlan_filter_stop();
    int fd = open(path, O_WRONLY);
    assert(fd >= 0 && write(fd, "!", 1) == 1 && !close(fd));
    c300x_wlan_filter_start(NULL);
    assert(!owned);
    assert(!unlink(path));
    return 0;
}
