/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef STATION_XID_H
#define STATION_XID_H

static inline int station_xid_response(const unsigned char *p, unsigned int len)
{
    /* Null SAP, response bit, XID with or without the final bit. */
    return len >= 3 && p[0] == 0 && p[1] == 1 && (p[2] & 0xef) == 0xaf;
}
#endif
