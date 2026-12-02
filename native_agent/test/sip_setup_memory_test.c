/* The view set-up keeps the station's SIP replies on the heap: a failed
 * allocation is a failed set-up, and the buffer is wiped before it is freed. */
#include <assert.h>
#include <stdlib.h>
#include <string.h>

static void *test_malloc(size_t size);
static void test_free(void *pointer);
#define malloc test_malloc
#define free test_free
#undef _POSIX_C_SOURCE
#include "../src/media_bridge.c"
#undef malloc
#undef free

static int refuse, replies, wiped;
static unsigned char *reply;

static void *test_malloc(size_t size) {
    unsigned char *pointer;

    if (size != SIP_BUFFER_SIZE) return malloc(size);
    replies++;
    if (refuse) return NULL;
    pointer = malloc(size);
    assert(pointer != NULL);
    memset(pointer, 0xA5, size);
    reply = pointer;
    return pointer;
}

static void test_free(void *pointer) {
    if (pointer != NULL && pointer == reply) {
        for (size_t index = 0; index < SIP_BUFFER_SIZE; index++) assert(reply[index] == 0);
        wiped++;
        reply = NULL;
    }
    free(pointer);
}

int main(void) {
    static struct c300x_config config;

    g_bridge.config = &config;

    refuse = 1;
    snprintf(g_bridge.ondemand_sip_fail, sizeof(g_bridge.ondemand_sip_fail), "stale");
    assert(!ondemand_sip_setup(&g_bridge, 1, "20", 1));
    assert(replies == 1 && wiped == 0);
    assert(strcmp(g_bridge.ondemand_sip_fail, "setup") == 0);

    /* No station here: the set-up stops at its first step, and still wipes. */
    refuse = 0;
    assert(!ondemand_sip_setup(&g_bridge, 2, "20", 1));
    assert(replies == 2 && wiped == 1 && reply == NULL);
    assert(strcmp(g_bridge.ondemand_sip_fail, "setup") == 0);
    puts("ok");
    return 0;
}
