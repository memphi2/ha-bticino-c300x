"""Network facts served by the stand-alone SSH installer fixtures."""

WLAN_READ = "cat /sys/class/net/wlan0/address 2>/dev/null || :"
WLAN_MAC = "00:00:5e:00:53:2c\n"
WLAN_ID = "c300x-00005e00532c"
