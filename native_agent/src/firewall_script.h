#ifndef C300X_FIREWALL_SCRIPT_H
#define C300X_FIREWALL_SCRIPT_H

#include <stddef.h>

#include "firewall_live.h"

/* Whether a firewall boot script of len bytes may filter incoming traffic
 * once it has run. A shell script cannot be judged reliably, so it is off
 * only when it provably runs no command: no NUL byte, an optional
 * #!/bin/sh or #!/bin/bash line, and otherwise only blank and comment
 * lines. Every other script is on. */
enum c300x_input_filter c300x_firewall_script_input(const char *content, size_t len);

#endif
