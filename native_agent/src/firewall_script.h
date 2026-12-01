#ifndef C300X_FIREWALL_SCRIPT_H
#define C300X_FIREWALL_SCRIPT_H

#include "firewall_live.h"

/* Whether a firewall boot script filters incoming traffic once it has run,
 * judged from its text: on for a DROP or REJECT policy of INPUT, or a DROP
 * or REJECT rule in any chain but FORWARD and OUTPUT; unknown when the text
 * cannot tell (rules loaded with iptables-restore, a policy or target held
 * in a shell variable, a command too long to read); otherwise off. */
enum c300x_input_filter c300x_firewall_script_input(const char *content);

#endif
