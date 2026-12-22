#!/bin/sh
set -eu

PATH=/sbin:/usr/sbin:/bin:/usr/bin

IPTABLES="${C300X_IPTABLES:-/etc/network/if-pre-up.d/iptables}"
AGENT_DIR="${C300X_AGENT_DIR:-$(cd "$(dirname "$0")" && pwd)}"
export C300X_AGENT_DIR="$AGENT_DIR"
PORT="${C300X_API_PORT:-${1:-}}"
RTSP_PORT="${C300X_RTSP_PORT:-${2:-6554}}"
VIDEO_ENABLED="${C300X_VIDEO_ENABLED:-1}"
[ "$VIDEO_ENABLED" = "1" ] || VIDEO_ENABLED=0

# The agent lays its block over the boot script exactly as its firewall
# route does, opens the ports and prints changed_files=0 or 1.
exec "$AGENT_DIR/c300x-agent-native" --firewall-bootstrap "$IPTABLES" "$PORT" "$RTSP_PORT" "$VIDEO_ENABLED"
