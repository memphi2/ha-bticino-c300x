#ifndef C300X_OVERLAY_ADOPT_H
#define C300X_OVERLAY_ADOPT_H

/* Agents up to 3.7.0 wrote their patches to the root file system and kept the
 * originals on the data partition. Once, at the first start of the station
 * after such an agent, before its own programs run: every patch found there becomes a patch of the overlay, the original
 * goes back, and the folders of originals are removed. What the station runs
 * with stays the same. The caller holds the overlay's lock. Returns 0 when
 * something is left to do at the next start. */
int c300x_overlay_adopt(void);

#endif
