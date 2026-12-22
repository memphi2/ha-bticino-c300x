/* unchanged_save.so built for the same target, carried inside the agent,
   which writes it next to itself for the portal program (portal_saves.h). */
	.section .rodata
	.global c300x_unchanged_save_so
	.global c300x_unchanged_save_so_end
	.balign 4
c300x_unchanged_save_so:
	.incbin UNCHANGED_SAVE_SO
c300x_unchanged_save_so_end:
	.section .note.GNU-stack,"",%progbits
