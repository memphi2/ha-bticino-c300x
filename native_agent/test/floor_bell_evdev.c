/* Only floor_bell.o redirects ioctl here. Real pipe readiness, input parsing,
 * model resolution, capabilities and event dispatch stay in the host agent. */
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>

int floor_test_ioctl(int fd, unsigned long request, ...)
{
    va_list args;
    va_start(args, request);
    void *out = va_arg(args, void *);
    va_end(args);
    assert((fcntl(fd, F_GETFL) & (O_NONBLOCK | O_ACCMODE)) == O_NONBLOCK);
    assert((fcntl(fd, F_GETFD) & FD_CLOEXEC) != 0);
    size_t n = _IOC_SIZE(request);
    memset(out, 0, n);
    unsigned code = (unsigned)atoi(getenv("FLOOR_TEST_CODE"));
    if (request == EVIOCGID) {
        ((struct input_id *)out)->bustype = BUS_HOST;
    } else if (request == EVIOCGPHYS(n)) {
        const char *name = getenv("FLOOR_TEST_FOREIGN") ? "usb/input0" : "gpio-keys/input0";
        assert(n > strlen(name));
        strcpy(out, name);
        return (int)strlen(name) + 1;
    } else if (request == EVIOCGBIT(EV_KEY, n) || request == EVIOCGKEY(n)) {
        if (request == EVIOCGBIT(EV_KEY, n) || getenv("FLOOR_TEST_HELD")) {
            assert(n > code / 8);
            ((unsigned char *)out)[code / 8] |= 1u << (code % 8);
        }
        return (int)n;
    } else {
        abort(); /* No grab, write, or unmodelled interaction with the input. */
    }
    return 0;
}
