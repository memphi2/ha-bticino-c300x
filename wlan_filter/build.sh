#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
set -eu
[ "$#" -eq 3 ] || { echo "Usage: sh build.sh PROFILE KERNEL_BUILD OUTPUT_DIR" >&2; exit 2; }
case "$1" in
    c300x-1.7.19|c300x-2.0.2|c100x-1.5.8) ;;
    *) exit 2 ;;
esac
test -s "$2/Module.symvers"
src=$(dirname "$0")
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cp "$src/Kbuild" "$src/station_llc.c" "$src/xid.h" "$tmp/"
cross=${CROSS_COMPILE:-arm-linux-gnueabihf-}
make -s -C "$2" ARCH=arm CROSS_COMPILE="$cross" HOSTCFLAGS=-fcommon M="$tmp" modules
mkdir -p "$3"
"${cross}strip" --strip-debug --remove-section=.note.gnu.build-id -o "$3/$1.ko" "$tmp/station_llc.ko"
