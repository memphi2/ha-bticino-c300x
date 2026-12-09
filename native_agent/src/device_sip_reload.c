#define _GNU_SOURCE
#include "device_sip_reload.h"

#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#ifndef C300X_FLEXISIP_PIDFILE
#define C300X_FLEXISIP_PIDFILE "/var/run/flexisip.pid"
#endif
#ifndef C300X_FLEXISIP_EXE
#define C300X_FLEXISIP_EXE "/usr/bin/flexisip"
#endif

static int registrar_pid(void)
{
    char buf[32];
    int pid = 0;
    int fd = open(C300X_FLEXISIP_PIDFILE, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return 0;
    ssize_t n = read(fd, buf, sizeof(buf));
    close(fd);
    if (n <= 0 || (size_t)n == sizeof(buf) || buf[0] < '1' || buf[0] > '9') return 0;
    if (buf[n - 1] == '\n') --n;
    for (ssize_t i = 0; i < n; ++i) {
        int digit = buf[i] - '0';
        if (digit < 0 || digit > 9 || pid > (INT_MAX - digit) / 10) return 0;
        pid = pid * 10 + digit;
    }
    return pid > 1 ? pid : 0;
}

static int catches_reload(const char *line)
{
    const char *digits = "0123456789abcdef";
    if (strncmp(line, "SigCgt:", 7)) return 0;
    const char *mask = line + 7 + strspn(line + 7, " \t");
    size_t n = strspn(mask, digits), bit = SIGUSR1 - 1;
    if (n <= bit / 4 || mask[n] != '\n') return 0;
    return ((strchr(digits, mask[n - 1 - bit / 4]) - digits) & (1U << (bit % 4))) != 0;
}

static int ready_registrar(int proc)
{
    char exe[sizeof(C300X_FLEXISIP_EXE)], line[128];
    ssize_t n = readlinkat(proc, "exe", exe, sizeof(exe));
    if (n != (ssize_t)sizeof(exe) - 1 || memcmp(exe, C300X_FLEXISIP_EXE, (size_t)n)) return 0;
    int fd = openat(proc, "status", O_RDONLY | O_CLOEXEC);
    if (fd < 0) return 0;
    FILE *status = fdopen(fd, "r");
    if (!status) { close(fd); return 0; }
    int caught = 0;
    while (!caught && fgets(line, sizeof(line), status)) caught = catches_reload(line);
    fclose(status);
    return caught;
}

int c300x_device_sip_reload(void)
{
    int pid = registrar_pid(), pair[2], ok = 0;
    char path[40];
    if (!pid) return 0;
    snprintf(path, sizeof(path), "/proc/%d", pid);
    int proc = open(path, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (proc < 0) return 0;
    /* These kernels predate pidfd_send_signal. F_SETOWN pins a kernel PID
     * reference: a recycled numeric PID cannot receive this notification.
     * Check the original proc directory after pinning, before the one edge. */
    if (!pipe2(pair, O_NONBLOCK | O_CLOEXEC)) {
        ok = fcntl(pair[0], F_SETOWN, pid) == 0 && fcntl(pair[0], F_SETSIG, SIGUSR1) == 0
            && fcntl(pair[0], F_SETFL, O_NONBLOCK | O_ASYNC) == 0 && ready_registrar(proc)
            && write(pair[1], "r", 1) == 1 && ready_registrar(proc);
        close(pair[0]);
        close(pair[1]);
    }
    close(proc);
    return ok;
}
