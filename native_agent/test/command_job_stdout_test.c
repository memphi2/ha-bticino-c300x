/* A command whose output goes to a descriptor of the caller: a client's socket. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

#include "../src/command_job.h"

long long c300x_monotonic_ms(void)
{
    static long long now;
    return now += 10;
}

int main(int argc, char **argv)
{
    char out[512] = "";
    size_t used = 0;
    ssize_t got;
    int pair[2];
    struct c300x_command_job job;
    char *command[] = {argv[1], "list", NULL};

    assert(argc == 2);
    /* Stands for a listening socket of the agent: the command must not get it. */
    int listener = socket(AF_INET, SOCK_STREAM, 0);
    assert(listener > 2 && socketpair(AF_UNIX, SOCK_STREAM, 0, pair) == 0);

    c300x_command_job_init(&job);
    /* Never the agent's own standard descriptors, and never without a deadline. */
    assert(!c300x_command_job_start_stdout(&job, argv[1], command, STDOUT_FILENO, 2000));
    assert(!c300x_command_job_start_stdout(&job, argv[1], command, -1, 2000));
    assert(!c300x_command_job_start_stdout(&job, argv[1], command, pair[1], 0));
    assert(job.pid == 0);
    assert(c300x_command_job_start_stdout(&job, argv[1], command, pair[1], 100000));
    /* The caller's copy is its own to close: the command keeps the socket open. */
    close(pair[1]);
    while ((got = read(pair[0], out + used, sizeof(out) - 1 - used)) > 0) {
        used += (size_t)got;
    }
    /* The end of the command closes the last copy: the reader sees the end. */
    assert(got == 0);
    out[used] = '\0';
    while (!job.complete) {
        usleep(10000);
        c300x_command_job_tick(&job);
    }
    assert(job.pid == 0 && job.failed && job.exit_status == 7 && job.used == 0);
    /* Its output and nothing else of the caller: one socket, at stdout. */
    assert(strncmp(out, "0=/dev/null 1=socket:", 21) == 0);
    assert(strstr(out + 21, "socket:") == NULL);
    assert(strstr(out, "2=/dev/null") != NULL);
    close(pair[0]);
    close(listener);
    return 0;
}
