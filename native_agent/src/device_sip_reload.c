#define _GNU_SOURCE
#include "device_sip_reload.h"

#include <dirent.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#ifndef C300X_FLEXISIP_EXE
#define C300X_FLEXISIP_EXE "/usr/bin/flexisip"
#endif

static int registrar_program(int dir, const char *link)
{
    char exe[sizeof(C300X_FLEXISIP_EXE)];
    ssize_t n = readlinkat(dir, link, exe, sizeof(exe));
    return n == (ssize_t)sizeof(exe) - 1 && !memcmp(exe, C300X_FLEXISIP_EXE, (size_t)n);
}

/* A process id in decimal, ended by one of the given bytes; 0 if it is none. */
static int process_id(const char *text, const char *ends)
{
    int pid = 0;
    if (*text < '1' || *text > '9') return 0;
    for (; *text >= '0' && *text <= '9'; ++text) {
        int digit = *text - '0';
        if (pid > (INT_MAX - digit) / 10) return 0;
        pid = pid * 10 + digit;
    }
    return strchr(ends, *text) != NULL && pid > 1 ? pid : 0;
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

/* The registrar runs as a watchdog and a worker of the same program. Only the
 * worker re-reads the routes; the watchdog's handler is empty. The worker is
 * the one whose parent is the registrar program too. The station's registrar
 * cannot write its pid file, so the worker is found here. */
static int ready_worker(int proc)
{
    char line[128], parent[40];
    int ppid = 0, caught = 0;
    if (!registrar_program(proc, "exe")) return 0;
    int fd = openat(proc, "status", O_RDONLY | O_CLOEXEC);
    if (fd < 0) return 0;
    FILE *status = fdopen(fd, "r");
    if (!status) { close(fd); return 0; }
    while (fgets(line, sizeof(line), status)) {
        if (!strncmp(line, "PPid:", 5)) ppid = process_id(line + 5 + strspn(line + 5, " \t"), "\n");
        else if (catches_reload(line)) caught = 1;
    }
    fclose(status);
    if (!caught || !ppid) return 0;
    snprintf(parent, sizeof(parent), "/proc/%d/exe", ppid);
    return registrar_program(AT_FDCWD, parent);
}

static int worker_pid(void)
{
    DIR *dir = opendir("/proc");
    struct dirent *entry;
    int found = 0;
    if (!dir) return 0;
    while ((entry = readdir(dir)) != NULL) {
        int pid = process_id(entry->d_name, "");
        if (!pid) continue;
        int proc = openat(dirfd(dir), entry->d_name, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
        if (proc < 0) continue;
        int worker = ready_worker(proc);
        close(proc);
        if (!worker) continue;
        if (found) {
            /* Two workers: no way to tell which one serves the station. */
            found = 0;
            break;
        }
        found = pid;
    }
    closedir(dir);
    return found;
}

int c300x_device_sip_reload(void)
{
    int pid = worker_pid(), pair[2], ok = 0;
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
            && fcntl(pair[0], F_SETFL, O_NONBLOCK | O_ASYNC) == 0 && ready_worker(proc)
            && write(pair[1], "r", 1) == 1 && ready_worker(proc);
        close(pair[0]);
        close(pair[1]);
    }
    close(proc);
    return ok;
}
