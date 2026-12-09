/* Opens a TLS session with a trust file that does not exist yet, then again
 * after it was created: livecam_tls_retry_test. Prints the two results. */
#include "../src/livecam_tls.h"
#include <stdio.h>
#include <sys/socket.h>
#include <unistd.h>

int main(int argc, char **argv)
{
    int pair[2];
    if (argc != 2 || socketpair(AF_UNIX, SOCK_STREAM, 0, pair) != 0) return 2;
    void *first = c300x_livecam_tls_open(pair[0]);
    c300x_livecam_tls_close(first);
    printf("first=%d\n", first != NULL);
    fflush(stdout);
    for (int tries = 0; tries < 100; tries++) {
        FILE *ready = fopen(argv[1], "r");
        if (ready) {
            fclose(ready);
            break;
        }
        usleep(100000);
    }
    void *second = c300x_livecam_tls_open(pair[0]);
    c300x_livecam_tls_close(second);
    printf("second=%d\n", second != NULL);
    return 0;
}
