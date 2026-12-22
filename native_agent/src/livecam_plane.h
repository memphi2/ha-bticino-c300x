#ifndef C300X_LIVECAM_PLANE_H
#define C300X_LIVECAM_PLANE_H

#include "command_job.h"

/* The display has two planes: the video in /dev/fb0 and, in front of it, the
 * GUI in /dev/fb1. The GUI's plane is opaque (global alpha 255, set at boot),
 * so a video shows only while the agent makes that plane transparent. The GUI
 * must never stay invisible: a guard process sets the plane back when the
 * agent is gone, and a marker file tells the next agent to do the same. */
struct c300x_livecam_plane {
    struct c300x_command_job guard;
    int guard_fd; /* the guard waits for this pipe's end */
    int local_alpha; /* restore per-pixel alpha instead of a fixed opacity */
    int hidden;   /* the GUI's plane is transparent */
    int restoring; /* guard was asked to restore the plane */
};

void c300x_livecam_plane_init(struct c300x_livecam_plane *plane);
int c300x_livecam_plane_available(void);
/* At the agent's start: a GUI an agent before this one left invisible. */
void c300x_livecam_plane_recover(void);
void c300x_livecam_local_recover(void);
int c300x_livecam_local_available(void);
/* Starts the guard, well before the plane is hidden. */
int c300x_livecam_plane_arm(struct c300x_livecam_plane *plane);
int c300x_livecam_plane_armed(const struct c300x_livecam_plane *plane);
int c300x_livecam_plane_hide(struct c300x_livecam_plane *plane);
/* The marker and the guard's duty without a change of the plane: another
 * program hides the GUI itself; show and disarm make it opaque again. */
int c300x_livecam_plane_mark(struct c300x_livecam_plane *plane);
void c300x_livecam_plane_show(struct c300x_livecam_plane *plane);
void c300x_livecam_plane_disarm(struct c300x_livecam_plane *plane);
int c300x_livecam_plane_prepare(const struct c300x_livecam_plane *plane, struct pollfd *fd);
void c300x_livecam_plane_tick(struct c300x_livecam_plane *plane);

/* The video plane: black, as the station leaves it after its own videos. */
const char *c300x_livecam_video_fb(void);
void c300x_livecam_video_blank(void);
/* The player has drawn into the blanked plane. */
int c300x_livecam_video_seen(void);
/* The station shows a video of its own (door call, recorded message). */
int c300x_livecam_video_busy(void);

#endif
