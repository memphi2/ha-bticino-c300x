#define _GNU_SOURCE
#include "../src/device_sip_reload.h"

#include <signal.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/types.h>
#include <unistd.h>

static void worker_received(int sig)
{
    (void)sig;
    if (write(STDOUT_FILENO, "R", 1) != 1) _exit(3);
}

static void watchdog_received(int sig)
{
    (void)sig;
    if (write(STDOUT_FILENO, "W", 1) != 1) _exit(3);
}

static int catch_reload(void (*handler)(int))
{
    struct sigaction action = {0};
    action.sa_handler = handler;
    sigemptyset(&action.sa_mask);
    return sigaction(SIGUSR1, &action, NULL) == 0;
}

/* "alone" is one process; "worker" and "deaf-worker" are a watchdog and its
 * child, as the registrar runs on the station. "foster <program>" is a
 * watchdog whose child runs another program. */
int main(int argc, char **argv)
{
    if (argc == 3 && !strcmp(argv[1], "foster")) {
        pid_t watchdog = getpid();
        pid_t child = fork();
        if (child < 0) return 2;
        if (child == 0) {
            if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != watchdog) _exit(2);
            execl(argv[2], argv[2], "alone", (char *)NULL);
            _exit(2);
        }
        if (!catch_reload(watchdog_received)) return 2;
        for (;;) pause();
    }
    if (argc != 2) return 1;
    if (!strcmp(argv[1], "reload")) return c300x_device_sip_reload() ? 0 : 1;
    if (!catch_reload(watchdog_received)) return 2;
    if (strcmp(argv[1], "alone")) {
        pid_t watchdog = getpid();
        pid_t child = fork();
        if (child < 0) return 2;
        if (child == 0) {
            if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != watchdog) _exit(2);
            if (!catch_reload(!strcmp(argv[1], "worker") ? worker_received : SIG_IGN)) _exit(2);
            if (write(STDOUT_FILENO, "!", 1) != 1) _exit(2);
            for (;;) pause();
        }
    } else if (write(STDOUT_FILENO, "!", 1) != 1) {
        return 2;
    }
    for (;;) pause();
}
