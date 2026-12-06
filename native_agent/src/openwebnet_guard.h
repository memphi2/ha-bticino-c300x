#ifndef C300X_OPENWEBNET_GUARD_H
#define C300X_OPENWEBNET_GUARD_H

/* The loop owns the grant. A worker can consume it only at the command
 * write, after the socket handshake; zero generation revokes the grant. */
struct c300x_openwebnet_guard {
    unsigned long generation;
    long long deadline_ms;
};

struct c300x_openwebnet_scope {
    const struct c300x_openwebnet_guard *guard;
    unsigned long generation;
};

void c300x_openwebnet_guard_set(struct c300x_openwebnet_guard *guard, unsigned long generation, long long deadline_ms);

#endif
