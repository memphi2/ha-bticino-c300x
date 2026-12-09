#ifndef C300X_DEVICE_SIP_RELOAD_H
#define C300X_DEVICE_SIP_RELOAD_H

/* Notify the running Flexisip registrar to reread its static records.
 * 1 means signalled, not that an old cached contact has expired. */
int c300x_device_sip_reload(void);

#endif
