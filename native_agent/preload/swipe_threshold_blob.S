/* swipe_threshold.so built for the same target, carried inside the agent,
   which writes it for the display start script (display_touch.h). */
	.section .rodata
	.global c300x_swipe_threshold_so
	.global c300x_swipe_threshold_so_end
	.balign 4
c300x_swipe_threshold_so:
	.incbin SWIPE_THRESHOLD_SO
c300x_swipe_threshold_so_end:
	.section .note.GNU-stack,"",%progbits
