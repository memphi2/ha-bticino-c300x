# C100X Backup and Recovery

This optional backup is for testing and manual recovery on **the same
monitor**. It is not a firmware image or a Home Assistant backup. For
normal installation, follow [Setup](classe-100x/1-setup.md).

## Make a Private Backup

Do this once, before the first installation, while no call is active. The
commands only read from the station; the files land on your computer. They
contain passwords and your configuration: **never attach them to GitHub.**

Replace `C100X_HOST` with the station's address and check its SSH host key.
Use a new directory for each monitor and date. Stop if any command fails;
an empty or incomplete file can remain on your computer after a failed SSH session.

1. Record which files exist:

   ```sh
   umask 077
   mkdir c100x-private
   cd c100x-private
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

   If `/etc/flexisip` points outside `/home/bticino/cfg`,
   ask in a [GitHub issue](https://github.com/memphi2/ha-bticino-c300x/issues)
   first.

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

Try [agent removal](classe-100x/5-update-and-removal.md#go-back-to-the-original-station) first. If it
fails, keep the Home Assistant entry and read the error before proceeding.

The following commands **change the station and reboot it**. Use them only
on the same monitor, with SSH access and your verified backup. Wait until
calls and recordings have ended. Check `presence.txt` first: if the startup
link already existed before installation, stop. In an SSH session on the
station, disable agent startup:

```sh
mount -o remount,rw / && rm -f /etc/rc5.d/S40c300x-native-agent
mount -o remount,ro /
```

Stop on any error. Otherwise run `reboot` and check that the original
display starts. Disabling startup does not uninstall the agent or remove
the media account. Keep the agent files and backups until you have checked
the station's keys, calls and manufacturer's app.

Use `presence.txt` to distinguish new files from existing ones. Never
delete a pre-existing file or extract the whole archive over `/`: this
would overwrite the monitor's configuration. Restore only a verified
changed file, one path at a time. If SSH is lost, the archive alone cannot
restore access.
