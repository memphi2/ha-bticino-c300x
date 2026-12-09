#include "../src/device_sip_reload.h"

#include <signal.h>
#include <string.h>
#include <unistd.h>

static void received(int sig)
{
    (void)sig;
    if (write(STDOUT_FILENO, "R", 1) != 1) _exit(3);
}

int main(int argc, char **argv)
{
    if (argc != 2) return 1;
    if (!strcmp(argv[1], "reload")) return c300x_device_sip_reload() ? 0 : 1;
    struct sigaction action = {0};
    action.sa_handler = !strcmp(argv[1], "ready") ? received : SIG_IGN;
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGUSR1, &action, NULL) || write(STDOUT_FILENO, "!", 1) != 1) return 2;
    for (;;) pause();
}
