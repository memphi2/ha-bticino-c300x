# The smart-home panel for the Classe 300X video plane.
# LVGL and all build products stay outside the checkout.
CACHE ?= $(HOME)/.cache/c300x-panel
LVGL ?= $(CACHE)/lvgl
LVGL_TAG := v9.6.1
LVGL_COMMIT := a57f5f6880774798fed780267f0c7f7ed28e4973
OUT := $(CACHE)/build/9.6.1
HOST := $(OUT)/host
ARMHF := $(OUT)/armhf
CC ?= gcc
ARMHF_CC ?= arm-linux-gnueabihf-gcc
ARMHF_READELF ?= arm-linux-gnueabihf-readelf
RUNNER ?=
# The system root the station binary links against, as for the agent.
C300X_DEVICE_SYSROOT ?=
# The newest C library version the station binary may require.
GLIBC_MAX := 2.17

CFLAGS := -std=gnu11 -ffunction-sections -fdata-sections -DLV_CONF_INCLUDE_SIMPLE -I. -I$(LVGL) -I$(LVGL)/include
HOST_CFLAGS := $(CFLAGS) -Os
ARMHF_CFLAGS := $(CFLAGS) -O2 -mcpu=cortex-a9 -mfpu=neon -mfloat-abi=hard -D_TIME_BITS=32
WARN := -Wall -Wextra -Werror
ARMHF_LDFLAGS = -nostartfiles -Wl,--gc-sections -s -Wl,-rpath-link,$(C300X_DEVICE_SYSROOT)/lib \
	-L$(C300X_DEVICE_SYSROOT)/lib -l:libm.so.6 -l:libdl.so.2 -l:libc.so.6 -l:ld-linux-armhf.so.3

SRC := $(shell cd $(LVGL) 2>/dev/null && find src -name '*.c' | grep -Ev '^src/(libs/|drivers/|draw/[^/]+/|font/lv_font_montserrat_)' ) \
       $(shell cd $(LVGL) 2>/dev/null && find src/drivers/evdev src/draw/convert src/draw/sw src/libs/rle src/libs/tjpgd -name '*.c') \
       $(foreach size,14 16 18 20 24 32 48,src/font/lv_font_montserrat_$(size).c)
HOST_OBJ := $(addprefix $(HOST)/,$(SRC:.c=.o))
ARMHF_OBJ := $(addprefix $(ARMHF)/,$(SRC:.c=.o))
LIVE := assist.h live.c live.h symbols.c symbols.h scale.c scale.h no_direct.c direct_video.h design.h design_list.h entry.h \
	entry_date.h entry_font.h color_wheel.h playback.h shades.h controls.h access.h charts.h \
	navigation.h detail_slide.h visit_scroll.h neighbor.h tile_style.h tiles.h cameras.h energy.h extras.h map.h theme.h
STATION := main.c live.c symbols.c scale.c no_direct.c

.PHONY: all dev host-check station lvgl test armhf-check clean
all: dev host-check station
# The demo, screenshots and self-tests stay in a separate host executable.
dev: $(HOST)/c300x-panel-dev
# The station main loop on the host, with plain files for the devices.
host-check: $(HOST)/c300x-panel-check
# The executable that runs on the station.
station: $(ARMHF)/c300x-panel

# Fetch the pinned LVGL release into the cache once.
lvgl:
	@test -d $(LVGL)/.git || git clone --depth 1 --branch $(LVGL_TAG) https://github.com/lvgl/lvgl.git $(LVGL)
	@test "$$(git -C $(LVGL) rev-parse HEAD)" = $(LVGL_COMMIT)

test: dev host-check
	$(HOST)/c300x-panel-dev --test

# The station binary needs no newer C library than the oldest firmware has.
armhf-check: station
	@$(ARMHF_READELF) -V $(ARMHF)/c300x-panel | grep -o 'GLIBC_[0-9.]*' | sort -u -V | tee $(ARMHF)/glibc.txt
	@test "$$(printf '%s\n' GLIBC_$(GLIBC_MAX) $$(cat $(ARMHF)/glibc.txt) | sort -V | tail -1)" = GLIBC_$(GLIBC_MAX)
	@! $(ARMHF_READELF) -d $(ARMHF)/c300x-panel | grep NEEDED | grep -Ev '\[(libm\.so\.6|libdl\.so\.2|libc\.so\.6|ld-linux-armhf\.so\.3)\]'
	$(if $(RUNNER),$(RUNNER) $(ARMHF)/c300x-panel; test $$? = 2)

$(HOST)/src/%.o: $(LVGL)/src/%.c lv_conf.h
	@mkdir -p $(@D)
	@$(CC) $(HOST_CFLAGS) -c $< -o $@

$(ARMHF)/src/%.o: $(LVGL)/src/%.c lv_conf.h
	@mkdir -p $(@D)
	@$(ARMHF_CC) $(ARMHF_CFLAGS) -c $< -o $@

$(HOST)/c300x-panel-dev: $(HOST_OBJ) dev.c view.c view.h $(LIVE) Makefile
	@$(CC) $(HOST_CFLAGS) $(WARN) dev.c view.c symbols.c scale.c no_direct.c $(HOST_OBJ) -Wl,--gc-sections -s -lm -o $@

$(HOST)/c300x-panel-check: $(HOST_OBJ) main.c $(LIVE) Makefile
	@$(CC) $(HOST_CFLAGS) $(WARN) -DPANEL_HOST_CHECK $(STATION) $(HOST_OBJ) -Wl,--gc-sections -s -lm -o $@

$(ARMHF)/c300x-panel: $(ARMHF_OBJ) $(LIVE) main.c calibrated_touch.h compat.c arm_start.S Makefile
ifeq ($(C300X_DEVICE_SYSROOT),)
	$(error Set C300X_DEVICE_SYSROOT to the firmware 1.7.19 root file system)
endif
	@$(ARMHF_CC) $(ARMHF_CFLAGS) $(WARN) arm_start.S compat.c $(STATION) $(ARMHF_OBJ) $(ARMHF_LDFLAGS) -o $@

clean:
	rm -rf $(OUT)
