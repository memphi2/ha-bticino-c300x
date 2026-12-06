"""Network facts served by the stand-alone SSH installer fixtures."""

WLAN_READ = "cat /sys/class/net/wlan0/address 2>/dev/null || :"
WLAN_MAC = "00:03:50:4a:1b:2c\n"
WLAN_ID = "c300x-0003504a1b2c"
