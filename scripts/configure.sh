#!/bin/bash
set -euo pipefail
umask 022
repo=$(cd "$(dirname "$0")/.." && pwd -P)
w=$(realpath -e "$1")
[[ $w == /var/tmp/r6s-build.???????? && -d $w/root && ! -L $w/root ]]
r=$w/root
test -s "$r/etc/debian_version"
grep -Fxq ID=debian "$r/usr/lib/os-release"
cd "$w"
# Compare against the installed Debian packages, without assuming a kernel default.
systemd-analyze --root="$r" cat-config sysctl.d /etc/sysctl.conf >sysctl.defaults
rootid=$(cat /proc/sys/kernel/random/uuid)
bootid=$(cat /proc/sys/kernel/random/uuid)
printf '%s\n' "$rootid" >root.uuid
printf '%s\n' "$bootid" >boot.uuid
cat >"$r/etc/fstab" <<EOF
UUID=$rootid / btrfs subvol=@,compress=lzo,noatime 0 0
UUID=$bootid /boot ext4 defaults,noatime 0 2
EOF

# Never use the build host's hostname, resolver, machine ID, keys or entropy.
rm -f "$r"/etc/{hostname,hosts,resolv.conf,machine-id} "$r/var/lib/dbus/machine-id"
printf 'nanopi-r6s\n' >"$r/etc/hostname"
cat >"$r/etc/hosts" <<'EOF'
127.0.0.1 localhost
127.0.1.1 nanopi-r6s
::1 localhost ip6-localhost ip6-loopback
ff02::1 ip6-allnodes
ff02::2 ip6-allrouters
EOF
: >"$r/etc/machine-id"
mkdir -p "$r/var/lib/dbus"
ln -s /etc/machine-id "$r/var/lib/dbus/machine-id"
ln -s ../run/systemd/resolve/stub-resolv.conf "$r/etc/resolv.conf"
rm -f "$r"/etc/ssh/ssh_host_* "$r/var/lib/systemd/random-seed"
install -Dm644 "$repo/config/10-r6s-network.conf" "$r/etc/NetworkManager/conf.d/10-r6s-network.conf"
install -Dm644 "$repo/config/no-apparmor.pref" "$r/etc/apt/preferences.d/no-apparmor.pref"
install -Dm644 "$repo/config/90r6s-apparmor" "$r/etc/apt/apt.conf.d/90r6s-apparmor"
# Keep nft available without the package's flush command or sample table.
install -m644 /dev/null "$r/etc/nftables.conf"
install -Dm644 "$repo/config/zram-generator.conf" "$r/etc/systemd/zram-generator.conf"
install -Dm644 "$repo/config/70-r6s-net.rules" "$r/etc/udev/rules.d/70-r6s-net.rules"
install -Dm644 "$repo/config/10-root.conf" "$r/etc/ssh/sshd_config.d/10-root.conf"
install -Dm644 "$repo/config/r6s-firstboot.service" "$r/etc/systemd/system/r6s-firstboot.service"
# PAM's unix_update can replace /etc/shadow with a shadow_history_t inode.
install -m644 "$repo/config/r6s-shadow."{path,service} "$r/etc/systemd/system/"
install -Dm644 "$repo/config/cpupower-performance.service" "$r/etc/systemd/system/cpupower-performance.service"
install -Dm644 "$repo/config/ssh-after-setup.conf" "$r/etc/systemd/system/ssh.service.d/10-setup.conf"
install -d "$r/usr/share/r6s"
dtc -I dts -O dtb -o "$r/usr/share/r6s/usb3.dtbo" "$repo/config/r6s-usb3.dtso"
for dir in postinst.d postrm.d; do
    install -Dm755 "$repo/scripts/zz-r6s-boot" "$r/etc/kernel/$dir/zz-r6s-boot"
done
install -m644 "$repo/config/modules" "$r/etc/initramfs-tools/modules"
sed -i 's/^SELINUX=.*/SELINUX=enforcing/' "$r/etc/selinux/config"
grep -Fxq SELINUXTYPE=default "$r/etc/selinux/config"
printf 'COMPRESS=gzip\nFSTYPE=btrfs\nRESUME=none\n' >"$r/etc/initramfs-tools/conf.d/r6s"
sys() { systemctl --root="$r" --quiet "$@"; }
sys mask ssh.socket sshd-keygen.service systemd-firstboot.service \
    systemd-networkd.service systemd-networkd.socket systemd-networkd-wait-online.service
sys enable auditd.service NetworkManager.service systemd-resolved.service systemd-timesyncd.service \
    r6s-shadow.path r6s-shadow.service \
    serial-getty@ttyS2.service r6s-firstboot.service ssh.service cpupower-performance.service
# Enabling NetworkManager also enables its wait service. Unplugged ports are normal.
sys disable NetworkManager-wait-online.service nftables.service

# Private mounts and no network. Never start target services or apply host sysctls.
unshare --mount --propagation private --net --pid --fork bash -seu <<'NS'
mount -t proc -o ro,nosuid,nodev,noexec proc root/proc
mount -t sysfs -o ro,nosuid,nodev,noexec sysfs root/sys
mount -t tmpfs -o mode=755,nosuid tmpfs root/dev
for n in null zero random urandom tty; do
    touch "root/dev/$n"
    mount --bind "/dev/$n" "root/dev/$n"
done
ln -s /proc/self/fd root/dev/fd
mount -t tmpfs -o mode=755,nosuid,nodev tmpfs root/run
install -m755 root/etc/kernel/postinst.d/zz-r6s-boot root/run/r6s-build-boot
chroot root /usr/bin/env -i HOME=/root PATH=/usr/sbin:/usr/bin:/sbin:/bin \
  LC_ALL=C SYSTEMD_OFFLINE=1 /bin/bash -seu <<'TARGET'
test "$(dpkg --print-architecture)" = arm64
test -z "$(dpkg --audit)"
# Only the offline image gets the public setup password. Never reset it at boot.
printf 'root:changeme\n' | chpasswd
passwd --expire root
passwd -S root | grep -q '^root P '
test "$(getent shadow root | cut -d: -f3)" = 0
k=$(basename "$(readlink -e /vmlinuz)")
k=${k#vmlinuz-}
while read -r module; do
    case $module in ''|'#'*) continue;; esac
    modinfo -k "$k" "$module" >/dev/null
done </etc/initramfs-tools/modules
update-initramfs -u -k "$k"
lsinitramfs "/boot/initrd.img-$k" >/run/ramfs.list
for item in dw_mmc-rockchip.ko sdhci-of-dwcmshc.ko btrfs.ko ext4.ko 70-r6s-net.rules; do
    grep -Fq "/$item" /run/ramfs.list
done
/run/r6s-build-boot
# Keep the same port priority for both address families.
profiles=/etc/NetworkManager/system-connections
install -d -m700 "$profiles"
for port in wan:100 lan1:200 lan2:300; do
    name=${port%:*}
    metric=${port#*:}
    nmcli --offline connection add type ethernet con-name "$name" ifname "$name" \
        connection.autoconnect yes ipv4.method auto ipv4.route-metric "$metric" \
        ipv4.dhcp-send-hostname yes ipv6.method auto ipv6.route-metric "$metric" \
        ipv6.dhcp-send-hostname yes ipv6.addr-gen-mode eui64 >/run/profile
    install -m600 /run/profile "$profiles/$name.nmconnection"
done
# Validate the effective SSH policy using a disposable key held only in tmpfs.
mkdir -p /run/sshd
ssh-keygen -q -t ed25519 -N '' -f /run/test-key
/usr/sbin/sshd -T -h /run/test-key >/run/sshd.effective
for setting in 'usepam yes' 'permitrootlogin yes' 'kbdinteractiveauthentication yes' \
               'passwordauthentication no' 'permitemptypasswords no'; do
    grep -Fxq "$setting" /run/sshd.effective
done
TARGET
NS

sed "s/@ROOT_UUID@/$rootid/g" "$repo/config/boot.cmd.in" >"$r/boot/boot.cmd"
bash -n "$r/boot/boot.cmd"
mkimage -C none -A arm -T script -n 'NanoPi R6S Debian 13' \
    -d "$r/boot/boot.cmd" "$r/boot/boot.scr" >/dev/null
# Label the final offline tree with the target's stock policy before first boot.
# No host filesystems are mounted in the chroot here.
chroot "$r" /bin/sh -ec 'setfiles -F -c /etc/selinux/default/policy/policy.* /etc/selinux/default/contexts/files/file_contexts /'
systemd-analyze --root="$r" verify --man=no r6s-firstboot.service ssh.service \
    r6s-shadow.path r6s-shadow.service \
    serial-getty@ttyS2.service NetworkManager.service cpupower-performance.service
python3 "$repo/tests/check.py" "$w"
unshare --net python3 "$repo/tests/firstboot.py" "$r"
