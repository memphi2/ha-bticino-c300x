CC ?= gcc
PYTHON ?= python3
ARMHF_CC ?= arm-linux-gnueabihf-gcc
ARMHF_READELF ?= arm-linux-gnueabihf-readelf
ARMHF_STRIP ?= arm-linux-gnueabihf-strip
# Search curl headers after the target's standard headers when cross compiling.
CURL_INCLUDE_DIR ?= $(shell pkg-config --variable=includedir libcurl 2>/dev/null)
CURL_CPPFLAGS := $(if $(CURL_INCLUDE_DIR),-idirafter $(CURL_INCLUDE_DIR))
# The system root of the oldest supported firmware, which the ARMHF agent is
# linked against. It comes only from the environment.
C300X_DEVICE_SYSROOT ?=
# System roots of the newer firmware the same binary must run on, the C100X
# included, separated by spaces. Checked by armhf-abi-check.
C300X_ABI_SYSROOTS ?=
SYSROOT_NOTE := C300X_DEVICE_SYSROOT is not set: set it to the system root of the oldest supported firmware
AGENT_VERSION ?= $(shell tr -d '[:space:]' < VERSION)
BUILD_DIR := build
HOST_BUILD_DIR := $(BUILD_DIR)/host
ARMHF_BUILD_DIR := $(BUILD_DIR)/armhf
TARGET := $(HOST_BUILD_DIR)/c300x-agent-native
ARMHF_TARGET := $(ARMHF_BUILD_DIR)/c300x-agent-native
SOURCES := $(wildcard src/*.c)
HEADERS := $(wildcard src/*.h)
OBJECTS := $(patsubst src/%.c,$(HOST_BUILD_DIR)/%.o,$(SOURCES))
ARMHF_OBJECTS := $(patsubst src/%.c,$(ARMHF_BUILD_DIR)/%.o,$(SOURCES))
ARMHF_OBJECTS += $(ARMHF_BUILD_DIR)/arm_start.o
# The preload library for the Qt 5 display, carried inside the agent.
OBJECTS += $(HOST_BUILD_DIR)/qrc_overlay_blob.o
ARMHF_OBJECTS += $(ARMHF_BUILD_DIR)/qrc_overlay_blob.o
# The preload library for the portal program, carried inside the agent.
OBJECTS += $(HOST_BUILD_DIR)/unchanged_save_blob.o
ARMHF_OBJECTS += $(ARMHF_BUILD_DIR)/unchanged_save_blob.o
# The preload library for the Qt 4 display program, carried inside the agent.
OBJECTS += $(HOST_BUILD_DIR)/swipe_threshold_blob.o
ARMHF_OBJECTS += $(ARMHF_BUILD_DIR)/swipe_threshold_blob.o
STACK_USAGE_LIMIT ?= 24576
# The one smart home panel program the agent runs: the SHA-256 that
# ../panel/build-lock.json names, compiled in. Without the lock (or without a
# valid digest in it) the agent offers no panel. Neither can be set from the
# command line.
override PANEL_LOCK := ../panel/build-lock.json
override PANEL_SHA256 := $(shell sed -n 's/^.*"binary_sha256"[[:space:]]*:[[:space:]]*"\([0-9a-f]\{64\}\)".*$$/\1/p' $(PANEL_LOCK) 2>/dev/null | head -n 1)
# Host test builds only: the digest of a test's stand-in program. The ARMHF
# agent always takes the lock's.
C300X_TEST_PANEL_SHA256 ?=
ifneq ($(C300X_TEST_PANEL_SHA256),)
ifneq ($(filter armhf%,$(MAKECMDGOALS)),)
$(error C300X_TEST_PANEL_SHA256 is for host test builds only: the ARMHF agent takes the panel digest from $(PANEL_LOCK))
endif
# Hex digits only, checked without a shell; the agent wants exactly 64.
ifneq ($(subst f,,$(subst e,,$(subst d,,$(subst c,,$(subst b,,$(subst a,,$(subst 9,,$(subst 8,,$(subst 7,,$(subst 6,,$(subst 5,,$(subst 4,,$(subst 3,,$(subst 2,,$(subst 1,,$(subst 0,,$(C300X_TEST_PANEL_SHA256))))))))))))))))),)
$(error C300X_TEST_PANEL_SHA256 must be 64 lowercase hex digits)
endif
endif
HOST_PANEL_SHA256 := $(or $(C300X_TEST_PANEL_SHA256),$(PANEL_SHA256))

CFLAGS ?= -std=c11 -O2 -Wall -Wextra -Werror -pedantic -D_DEFAULT_SOURCE -D_POSIX_C_SOURCE=200809L -DC300X_NATIVE_AGENT_VERSION=\"$(AGENT_VERSION)\"
LDFLAGS ?= -pthread -ldl
ARMHF_CFLAGS ?= $(CFLAGS) -D_TIME_BITS=32
ifeq ($(STACK_USAGE),1)
ARMHF_CFLAGS += -fstack-usage
endif
ifneq ($(C300X_DEVICE_SYSROOT),)
ARMHF_PTHREAD_LDFLAGS := -Wl,-rpath-link,$(C300X_DEVICE_SYSROOT)/lib -L$(C300X_DEVICE_SYSROOT)/lib -l:libpthread.so.0 -l:libdl.so.2 -l:libc.so.6 -l:ld-linux-armhf.so.3
else
ARMHF_PTHREAD_LDFLAGS := -Wl,--no-as-needed -l:libpthread.so.0 -l:libdl.so.2
endif
ARMHF_LDFLAGS ?= -pthread $(ARMHF_PTHREAD_LDFLAGS) -nostartfiles
# Preloaded into the Qt 5 display program of firmware 3.0.x; see qt5/qrc_overlay.c.
QT5_OVERLAY := $(ARMHF_BUILD_DIR)/c300x-qrc-overlay.so
HOST_QT5_OVERLAY := $(HOST_BUILD_DIR)/c300x-qrc-overlay.so
# Preloaded into the portal program of the Classe 300X; see preload/unchanged_save.c.
UNCHANGED_SAVE := $(ARMHF_BUILD_DIR)/c300x-unchanged-save.so
HOST_UNCHANGED_SAVE := $(HOST_BUILD_DIR)/c300x-unchanged-save.so
# Preloaded into the Qt 4 display program of firmware 1.x/2.x; see preload/swipe_threshold.c.
SWIPE_THRESHOLD := $(ARMHF_BUILD_DIR)/c300x-swipe-threshold.so
HOST_SWIPE_THRESHOLD := $(HOST_BUILD_DIR)/c300x-swipe-threshold.so
ifneq ($(C300X_DEVICE_SYSROOT),)
QT5_OVERLAY_LDFLAGS := -Wl,-rpath-link,$(C300X_DEVICE_SYSROOT)/lib -L$(C300X_DEVICE_SYSROOT)/lib -l:libdl.so.2 -l:libc.so.6
else
QT5_OVERLAY_LDFLAGS := -ldl
endif

.PHONY: all armhf armhf-qt5 armhf-abi-check armhf-stack-check check smoke clean FORCE

all: $(TARGET)

armhf: $(ARMHF_TARGET)

armhf-qt5: $(QT5_OVERLAY)

$(QT5_OVERLAY): qt5/qrc_overlay.c $(ARMHF_BUILD_DIR)/build-settings | $(ARMHF_BUILD_DIR)
	$(ARMHF_CC) $(ARMHF_CFLAGS) -fPIC -shared -Wl,-z,max-page-size=4096 $< -o $@ $(QT5_OVERLAY_LDFLAGS)
	$(ARMHF_STRIP) --strip-unneeded $@

$(HOST_QT5_OVERLAY): qt5/qrc_overlay.c $(HOST_BUILD_DIR)/build-settings | $(HOST_BUILD_DIR)
	$(CC) $(CFLAGS) -fPIC -shared $< -o $@ -ldl

$(UNCHANGED_SAVE): preload/unchanged_save.c $(ARMHF_BUILD_DIR)/build-settings | $(ARMHF_BUILD_DIR)
	$(ARMHF_CC) $(ARMHF_CFLAGS) -fPIC -shared -Wl,-z,max-page-size=4096 $< -o $@ $(QT5_OVERLAY_LDFLAGS)
	$(ARMHF_STRIP) --strip-unneeded $@

$(HOST_UNCHANGED_SAVE): preload/unchanged_save.c $(HOST_BUILD_DIR)/build-settings | $(HOST_BUILD_DIR)
	$(CC) $(CFLAGS) -fPIC -shared $< -o $@ -ldl

$(ARMHF_BUILD_DIR)/unchanged_save_blob.o: preload/unchanged_save_blob.S $(UNCHANGED_SAVE) | $(ARMHF_BUILD_DIR)
	$(ARMHF_CC) -DUNCHANGED_SAVE_SO='"$(UNCHANGED_SAVE)"' -c $< -o $@

$(HOST_BUILD_DIR)/unchanged_save_blob.o: preload/unchanged_save_blob.S $(HOST_UNCHANGED_SAVE) | $(HOST_BUILD_DIR)
	$(CC) -DUNCHANGED_SAVE_SO='"$(HOST_UNCHANGED_SAVE)"' -c $< -o $@

$(SWIPE_THRESHOLD): preload/swipe_threshold.c $(ARMHF_BUILD_DIR)/build-settings | $(ARMHF_BUILD_DIR)
	$(ARMHF_CC) $(ARMHF_CFLAGS) -fPIC -shared -Wl,-z,max-page-size=4096 $< -o $@ $(QT5_OVERLAY_LDFLAGS)
	$(ARMHF_STRIP) --strip-unneeded $@

$(HOST_SWIPE_THRESHOLD): preload/swipe_threshold.c $(HOST_BUILD_DIR)/build-settings | $(HOST_BUILD_DIR)
	$(CC) $(CFLAGS) -fPIC -shared $< -o $@ -ldl

$(ARMHF_BUILD_DIR)/swipe_threshold_blob.o: preload/swipe_threshold_blob.S $(SWIPE_THRESHOLD) | $(ARMHF_BUILD_DIR)
	$(ARMHF_CC) -DSWIPE_THRESHOLD_SO='"$(SWIPE_THRESHOLD)"' -c $< -o $@

$(HOST_BUILD_DIR)/swipe_threshold_blob.o: preload/swipe_threshold_blob.S $(HOST_SWIPE_THRESHOLD) | $(HOST_BUILD_DIR)
	$(CC) -DSWIPE_THRESHOLD_SO='"$(HOST_SWIPE_THRESHOLD)"' -c $< -o $@

$(ARMHF_BUILD_DIR)/qrc_overlay_blob.o: qt5/qrc_overlay_blob.S $(QT5_OVERLAY) | $(ARMHF_BUILD_DIR)
	$(ARMHF_CC) -DQRC_OVERLAY_SO='"$(QT5_OVERLAY)"' -c $< -o $@

$(HOST_BUILD_DIR)/qrc_overlay_blob.o: qt5/qrc_overlay_blob.S $(HOST_QT5_OVERLAY) | $(HOST_BUILD_DIR)
	$(CC) -DQRC_OVERLAY_SO='"$(HOST_QT5_OVERLAY)"' -c $< -o $@

armhf-abi-check: $(ARMHF_TARGET)
	@$(if $(C300X_DEVICE_SYSROOT),:,echo "$(SYSROOT_NOTE); only symbol versions are checked." >&2)
	@$(if $(C300X_ABI_SYSROOTS),:,echo "C300X_ABI_SYSROOTS is not set: the newer firmware system roots are not checked." >&2)
	$(PYTHON) ../scripts/check_agent_abi.py $(UNCHANGED_SAVE) --readelf $(ARMHF_READELF) $(foreach root,$(C300X_DEVICE_SYSROOT) $(C300X_ABI_SYSROOTS),--sysroot $(root))
	$(PYTHON) ../scripts/check_agent_abi.py $(SWIPE_THRESHOLD) --readelf $(ARMHF_READELF) $(foreach root,$(C300X_DEVICE_SYSROOT) $(C300X_ABI_SYSROOTS),--sysroot $(root))
	$(PYTHON) ../scripts/check_agent_abi.py $(QT5_OVERLAY) --readelf $(ARMHF_READELF) $(foreach root,$(C300X_DEVICE_SYSROOT) $(C300X_ABI_SYSROOTS),--sysroot $(root))
	$(PYTHON) ../scripts/check_agent_abi.py $(ARMHF_TARGET) --readelf $(ARMHF_READELF) $(foreach root,$(C300X_DEVICE_SYSROOT) $(C300X_ABI_SYSROOTS),--sysroot $(root))

armhf-stack-check:
	$(MAKE) clean
	$(MAKE) armhf STACK_USAGE=1
	$(PYTHON) ../scripts/check_stack_usage.py $(ARMHF_BUILD_DIR) --limit $(STACK_USAGE_LIMIT)

$(TARGET): $(OBJECTS)
	$(CC) $(CFLAGS) -o $@ $(OBJECTS) $(LDFLAGS)

$(ARMHF_TARGET): $(ARMHF_OBJECTS)
	@$(if $(C300X_DEVICE_SYSROOT),:,echo "$(SYSROOT_NOTE); linking against the cross compiler's own libraries." >&2)
	$(ARMHF_CC) $(ARMHF_CFLAGS) -o $@ $(ARMHF_OBJECTS) $(ARMHF_LDFLAGS)

$(HOST_BUILD_DIR)/build-settings: FORCE | $(HOST_BUILD_DIR)
	@printf '%s\n' '$(AGENT_VERSION)' '$(CC)' '$(CFLAGS)' '$(CURL_CPPFLAGS)' '$(LDFLAGS)' 'panel $(HOST_PANEL_SHA256)' > $@.tmp
	@cmp -s $@.tmp $@ && rm $@.tmp || mv $@.tmp $@

$(ARMHF_BUILD_DIR)/build-settings: FORCE | $(ARMHF_BUILD_DIR)
	@printf '%s\n' '$(AGENT_VERSION)' '$(ARMHF_CC)' '$(ARMHF_CFLAGS)' '$(CURL_CPPFLAGS)' '$(ARMHF_LDFLAGS)' 'panel $(PANEL_SHA256)' > $@.tmp
	@cmp -s $@.tmp $@ && rm $@.tmp || mv $@.tmp $@

FORCE:

$(HOST_BUILD_DIR)/panel_access.o: PANEL_CPPFLAGS = -DC300X_PANEL_SHA256='"$(HOST_PANEL_SHA256)"'
$(ARMHF_BUILD_DIR)/panel_access.o: PANEL_CPPFLAGS = -DC300X_PANEL_SHA256='"$(PANEL_SHA256)"'

$(HOST_BUILD_DIR)/%.o: src/%.c $(HEADERS) VERSION $(HOST_BUILD_DIR)/build-settings | $(HOST_BUILD_DIR)
	$(CC) $(CFLAGS) $(CURL_CPPFLAGS) $(PANEL_CPPFLAGS) -c $< -o $@

$(ARMHF_BUILD_DIR)/%.o: src/%.c $(HEADERS) VERSION $(ARMHF_BUILD_DIR)/build-settings | $(ARMHF_BUILD_DIR)
	$(ARMHF_CC) $(ARMHF_CFLAGS) $(CURL_CPPFLAGS) $(PANEL_CPPFLAGS) -c $< -o $@

$(ARMHF_BUILD_DIR)/arm_start.o: src/arm_start.S $(ARMHF_BUILD_DIR)/build-settings | $(ARMHF_BUILD_DIR)
	$(ARMHF_CC) $(ARMHF_CFLAGS) -c $< -o $@

$(HOST_BUILD_DIR) $(ARMHF_BUILD_DIR):
	mkdir -p $@

check: $(TARGET)
	$(TARGET) --config config.example.json --check-config

$(HOST_BUILD_DIR)/smoke-agent: $(OBJECTS) test/smoke_station.c
	$(CC) $(CFLAGS) -o $@ $^ $(LDFLAGS) -Wl,--wrap=c300x_device_declared_firmware -Wl,--wrap=c300x_firewall_live_media

smoke: $(HOST_BUILD_DIR)/smoke-agent
	$(PYTHON) test/smoke.py $<

clean:
	rm -rf $(BUILD_DIR)
