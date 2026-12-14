# C100X Backup and Recovery

Keep this backup private. It is separate from Home Assistant backups.

## Make a Private Backup

Do this once, before the first installation, while no call is active. The
commands only read from the station; the files land on your computer. They
contain passwords and your configuration: **never attach them to GitHub.**

Replace `C100X_HOST` with the station's address and check its SSH host key.

1. Record which files exist:

   ```sh
   umask 077
   mkdir c100x-51-private
   cd c100x-51-private
   ssh root@C100X_HOST 'set -e
     for p in \
     /home/bticino/cfg/extra/c300x-native-agent \
     /home/bticino/cfg/extra/c300x-device-file-backups \
     /etc/init.d/c300x-native-agent /etc/rc5.d/S40c300x-native-agent \
     /etc/network/if-pre-up.d/iptables /etc/network/if-pre-up.d/iptables6 \
     /etc/flexisip; do
       if [ -e "$p" ] || [ -L "$p" ]; then
         printf "present %s\n" "$p"
         stat -c "metadata %a %u %g %h %F %n" "$p"
         if [ -L "$p" ]; then readlink "$p"; fi
       else
         printf "absent %s\n" "$p"
       fi
     done' > presence.txt
   ```

   Stop if SSH fails. If `/etc/flexisip` points outside `/home/bticino/cfg`,
   ask in issue #51 first.

2. Archive the configuration and the files the integration may change:

   ```sh
   ssh root@C100X_HOST 'set --
     for p in home/bticino/cfg \
       etc/init.d/c300x-native-agent etc/rc5.d/S40c300x-native-agent \
       etc/network/if-pre-up.d/iptables etc/network/if-pre-up.d/iptables6 \
       etc/flexisip \
       home/bticino/bin/gui/BtClass100 home/bticino/bin/BtClass100_qws \
       home/bticino/bin/gui/skins/default/main.qml \
       home/bticino/bin/gui/skins/default/MainPage.qml \
       home/bticino/bin/gui/skins/default/EventManager.qml \
       home/bticino/bin/bt_answering_machine; do
         if [ -e "/$p" ] || [ -L "/$p" ]; then set -- "$@" "$p"; fi
       done
     exec tar -C / -cpf - "$@"' > pretest.tar.partial
   ```

   Rename it to `pretest.tar` only if the command ended without an error.
   Check it with `tar -tvf pretest.tar`. Do not install after a tar warning.

3. Save the firewall rules:

   ```sh
   ssh root@C100X_HOST '/usr/sbin/iptables-save' > iptables-before.txt
   ```

Check that `iptables-before.txt` is not empty. Keep the three files outside
Home Assistant and outside the station.

## Manual Recovery

If [agent removal](classe-100x/5-update-and-removal.md) fails, restore files from
`pretest.tar`, one path at a time and only after the agent has stopped
(`pidof c300x-agent-native` returns nothing). Never extract the whole archive
over `/`: it holds the configuration of the manufacturer's app and of Companion.
Remount `/` writable only for the three paths outside `/home/bticino/cfg` and
return it read-only afterwards.

| Managed path | Pre-test present | Pre-test absent |
| --- | --- | --- |
| `/etc/init.d/c300x-native-agent` | Restore archived file and executable mode. | Remove only the test-created file. |
| `/etc/rc5.d/S40c300x-native-agent` | Restore archived link/file exactly. | Remove only the test-created link/file. |
| `/etc/network/if-pre-up.d/iptables` | Restore archived content, owner and mode. | Remove only the test-created file. |

Remove a firewall rule only when it was absent in `iptables-before.txt` and
setup added it; never flush chains or replay the saved rules. Restoring files
does not unload a display that is already running. If SSH is lost, there is no
automatic recovery: this is the reason for the backup and for stopping early.
