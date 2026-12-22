# Optional WLAN filter

Copyright 2026 ha-bticino-c300x contributors. This independent Linux module and its build script
are licensed under GPL-2.0-only (see COPYING). They do not link to the
Home Assistant integration or agent. No kernel image is supplied.

On wlan0, the module drops IEEE 802.2 XID responses to the null SAP,
including legitimate responses of this type. It does not drop XID requests.
It is intended for monitors exchanging continuous responses. Loading an
external module marks the running kernel as externally modified until reboot.

## Build

Use an ARM kernel build directory corresponding to the target, with matching
configuration and exported symbol versions (including module_layout). A
prepared headers tree alone is not sufficient. Use the Linux 4.9.11 i.MX
kernel build system, GNU make, an arm-linux-gnueabihf GCC toolchain and
binutils. CROSS_COMPILE can override the tool prefix. Build each target
separately; do not install a different kernel on the monitor.

```sh
sh build.sh c300x-1.7.19 "$BUILD_1719" "$OUT"
sh build.sh c300x-2.0.2 "$BUILD_202" "$OUT"
sh build.sh c100x-1.5.8 "$BUILD_158" "$OUT"
sums="$PWD/SHA256SUMS"
(cd "$OUT" && sha256sum -c "$sums")
```

The packaged modules are built like this, once per target:

1. Clone the NXP linux-imx tree with Git, check out
   c27010d99a3d91703ea2d1a3f9630a9dedc3f86f and apply kernel-build.patch
   (`git apply`), which lets GCC 15 build it. Do not commit the patch: the
   kernel build writes the Git state into the module's version text, and the
   packaged modules were built with the patch uncommitted.
2. Put the station's own kernel configuration, `/proc/config.gz` of a station
   on that firmware, as `.config` into an empty directory `$BUILD`. This file
   is not shipped: every station of that firmware carries it.
3. In the kernel tree, build the kernel into that directory. This also writes
   Module.symvers:

   ```sh
   make ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf- HOSTCFLAGS=-fcommon \
     KCFLAGS="-march=armv7-a -Wa,-march=armv7-a" O="$BUILD" \
     olddefconfig vmlinux modules
   ```

The version text (vermagic) starts with the version of this build, for example
`4.9.11+imx-gc27010d9-dirty`, not with the release name of the station's own
kernel. The station's kernel skips that part and compares the rest and the
checksum of every symbol the module uses.

The toolchain is GCC 15.2.0 (Ubuntu 15.2.0-16ubuntu1) with GNU binutils for
arm-linux-gnueabihf. Different build environments can produce different
bytes. Only the exact listed
artifacts are accepted. Do not force loading or bypass module version checks.

For packaging, OUT is wlan_filter/build under the project root; cleaning the agent build does not touch it.
scripts/build_hacs_release.py rebuilds all three modules there for every release; set
C300X_WLAN_KBUILDS to "c300x-1.7.19=$BUILD_1719 c300x-2.0.2=$BUILD_202 c100x-1.5.8=$BUILD_158".
The module can also be built without Home Assistant. The read-only
/sys/module/station_llc/parameters/attached flag indicates hook registration.
