# NanoPi R6S Debian 13 arm64

[简体中文](README.zh-CN.md)

Build a headless Debian 13 (Trixie) image for the NanoPi R6S (RK3588S) and flash it to microSD or eMMC.

**[First login](#first-login)** Find `nanopi-r6s` on your router and connect over SSH as `root` with the initial password `changeme`. You must change it on first login. Use a trusted LAN. No serial adapter is required.

## Build

Use Debian 13 on arm64 or amd64 with at least 10 GiB free. Allow access to Debian and GitHub. The build filesystem must support `security.selinux` extended attributes.

```bash
sudo apt-get update
sudo apt-get install --no-install-recommends \
  git ca-certificates curl mmdebstrap debian-archive-keyring arch-test \
  systemd util-linux fdisk e2fsprogs btrfs-progs u-boot-tools device-tree-compiler \
  binutils python3 build-essential bison flex bc swig \
  libssl-dev libgnutls28-dev python3-dev python3-setuptools python3-pyelftools
```

On amd64, install QEMU so the build can run arm64 binaries inside the chroot. Check that `arch-test` prints `arm64: ok`.

```bash
sudo apt-get install --no-install-recommends qemu-user qemu-user-binfmt gcc-aarch64-linux-gnu
arch-test arm64
```

<details>
<summary>WSL2 setup</summary>

Build on the distribution's Linux filesystem. If QEMU is installed but `arch-test` fails, check that `/proc/sys/fs/binfmt_misc/status` reads `enabled` and register the arm64 interpreter.

```bash
if ! test -e /proc/sys/fs/binfmt_misc/qemu-aarch64; then
    sudo sh -c 'cat /usr/lib/binfmt.d/qemu-aarch64.conf > /proc/sys/fs/binfmt_misc/register'
fi
arch-test arm64
```

</details>

Run the build from the repository root.

```bash
mkdir -p out
sudo ./build.sh "$PWD/out/r6s-trixie.img"
```

By default, `build.sh` creates a 4 GiB image readable only by root and prints its SHA-256 digest. It won’t overwrite an existing file. It automatically [builds U-Boot v2026.10 from source](#build-u-boot-from-source).

The default [Debian kernel](https://packages.debian.org/trixie/linux-image-arm64) uses **4 KiB pages**. The `linux-image-arm64` metapackage tracks Debian updates to `/boot/vmlinuz-<version>-arm64`. To build a 16 KiB image, run `sudo env KERNEL_FLAVOUR=arm64-16k ./build.sh "$PWD/out/r6s-16k.img"`.

The output directory must support hard links. The build uses `/var/tmp` and needs permission to run binaries, create device nodes, mount filesystems in a private namespace and run `chroot`.

| Variable | Usage |
| --- | --- |
| `SIZE_MIB` | Image size in MiB, from 3072 to 65536. For an 8 GiB image, run `sudo env SIZE_MIB=8192 ./build.sh "$PWD/out/r6s-8g.img"`. |
| `KERNEL_FLAVOUR` | `arm64` (default) or `arm64-16k`. Both use Debian's arm64 user space. |
| `LOADER_BIN`, `LOADER_SHA256` | Path and expected SHA-256 of a trusted combined R6S image built below. Supply both together. |

### Build U-Boot from source

The default source is [U-Boot v2026.10](https://github.com/u-boot/u-boot/releases/tag/v2026.10), commit [5508406](https://github.com/u-boot/u-boot/tree/5508406582f6f7120dce0c4b3059819a41788db2). To build just the bootloader, run the following as a regular user.

```bash
mkdir -p out
./scripts/build-uboot.sh "$PWD/out/u-boot-rockchip.bin"
```

[build-uboot.sh](scripts/build-uboot.sh) verifies the three downloads against pinned SHA-256 digests. It builds U-Boot with [nanopi-r6s-rk3588s_defconfig](https://github.com/u-boot/u-boot/blob/v2026.10/configs/nanopi-r6s-rk3588s_defconfig) and packages two prebuilt firmware files. It checks the board configuration and the embedded FIT, prints the digest and removes the temporary build tree.

To reuse this file, enter the digest printed by your trusted build. [loader.sh](scripts/loader.sh) also checks the U-Boot, DDR and BL31 version strings. Rebuild old cached files after a version change. Test on a spare microSD card and check the boot source on the serial console. The upstream boot order lists eMMC before microSD.

```bash
read -r -p 'SHA-256 from build-uboot.sh: ' digest
sudo env LOADER_BIN="$PWD/out/u-boot-rockchip.bin" LOADER_SHA256="$digest" \
  ./build.sh "$PWD/out/r6s-upstream.img"
```

The image builder checks the digest and FIT payloads, writes the combined binary at 32 KiB and compares the bytes after packing. Flash only the finished `.img`.

### Check versions and updates

**U-Boot, DDR initialization firmware and BL31 require separate updates.** Debian APT updates the kernel and packaged firmware such as `firmware-realtek`. Upgrading `u-boot-tools` only updates the utilities. It leaves the bootloader on eMMC or microSD unchanged.

| Component | Source or firmware used by the default build | Where to check for updates |
| --- | --- | --- |
| U-Boot | [v2026.10 source tree](https://github.com/u-boot/u-boot/tree/v2026.10) · [Source archive used by the script](https://codeload.github.com/u-boot/u-boot/tar.gz/refs/tags/v2026.10) | [Upstream tags](https://github.com/u-boot/u-boot/tags). Stable releases omit `-rc`. |
| DDR initialization firmware (`ROCKCHIP_TPL`) | [v1.24 dated 2026-06-26, download .bin](https://raw.githubusercontent.com/rockchip-linux/rkbin/3e288fe814e059dd06833495f845cab04ac20a5c/bin/rk35/rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.24.bin) | See `FlashData` in Rockchip's [RK3588MINIALL.ini](https://github.com/rockchip-linux/rkbin/blob/master/RKBOOT/RK3588MINIALL.ini). |
| BL31 trusted firmware (`BL31`) | [v1.56 dated 2026-03-27, download .elf](https://raw.githubusercontent.com/rockchip-linux/rkbin/3e288fe814e059dd06833495f845cab04ac20a5c/bin/rk35/rk3588_bl31_v1.56.elf) | See `PATH` under `[BL31_OPTION]` in Rockchip's [RK3588TRUST.ini](https://github.com/rockchip-linux/rkbin/blob/master/RKTRUST/RK3588TRUST.ini). |

On the R6S, `tr '\0' '\n' </proc/device-tree/chosen/u-boot,version` reports only the U-Boot version used for this boot. For DDR and BL31 versions, check the copy of [build-uboot.sh](scripts/build-uboot.sh) used for that build or the serial boot log.

Both firmware files come from a [pinned commit of Rockchip’s official rkbin repository](https://github.com/rockchip-linux/rkbin/tree/3e288fe814e059dd06833495f845cab04ac20a5c/bin/rk35). Review the [RK3588 release notes](https://github.com/rockchip-linux/rkbin/blob/master/doc/release/RK3588_EN.md) and match the filenames in the configuration files above to [Rockchip’s firmware directory](https://github.com/rockchip-linux/rkbin/tree/master/bin/rk35).

When updating any component, pin the selected version or commit in the build script, verify the filenames and SHA-256 digests, and update the corresponding version checks. Rebuild `u-boot-rockchip.bin` as described above and test the R6S on spare media first. Never flash the standalone DDR or BL31 file directly to the boot medium.

## Root filesystem

The default Btrfs root uses subvolume `@` with `compress=lzo`. The separate `/boot` partition uses ext4. The builder uses Debian 13’s [mkfs.btrfs](https://manpages.debian.org/trixie/btrfs-progs/mkfs.btrfs.8.en.html) to populate the subvolume offline and preserve SELinux labels. Both kernel variants use 4 KiB filesystem sectors.

The optional `6.12.122+deb13-arm64-16k` kernel warns that read-write access to Btrfs with 4 KiB sectors and 16 KiB pages is experimental. Use the default 4 KiB kernel to avoid this combination.

## SELinux

The image boots in enforcing mode with [Debian's default policy](https://packages.debian.org/trixie/selinux-policy-default), which provides targeted protection. Programs without dedicated rules can inherit a confined domain. Both boot paths disable AppArmor and set the kernel audit backlog limit to 8192 before auditd starts. The builder labels files offline before packing. Kernel hooks restore the full contexts of updated boot files. No custom policy exceptions are installed.

The image omits `apparmor`. Debian's kernel recommends this package, so an [APT preference](config/no-apparmor.pref) excludes it from repository upgrades. This also leaves `apt install apparmor` without a default candidate. The [APT configuration](config/90r6s-apparmor) selects solver 3.0 for the `apt` command so `apt upgrade` can install new kernel packages despite the exclusion. Other recommendations remain enabled, and `libapparmor1` is unaffected.

The equivalents of AlmaLinux 10 Server's core policy, utilities, audit service and Python bindings are `selinux-policy-default`, `policycoreutils`, `selinux-utils`, `auditd` and `python3-selinux`. The image also includes `selinux-basics` and `policycoreutils-python-utils` for administration. Check `getenforce`, `sestatus` and `ausearch -m AVC,USER_AVC -ts boot` as root.

## Flash and boot

**Writing the image erases the target drive.** Check its model and capacity first.

- **microSD** — Write the `.img` to the whole card with a disk imaging tool and enable verification. Power off the R6S before inserting the card.
- **eMMC** — Boot from another drive and unmount all eMMC partitions before writing the image to the whole eMMC device. Verify the write, shut down, disconnect power and remove the boot card.

If you plan to leave the card in the R6S after installing to eMMC, build a separate image for each drive. Two copies of the same image share filesystem UUIDs, so the bootloader and kernel may pick different drives.

### First login

1. Connect one Ethernet port to a trusted LAN and power on the R6S. Find `nanopi-r6s` in the router's DHCP leases or connected devices and note its IP address. All three ports advertise this hostname over DHCP.
2. Open a terminal and run `ssh root@<ip-address>`, replacing `<ip-address>` with that address. If the router provides local name resolution, you can also run `ssh root@nanopi-r6s`.
3. Enter `changeme`. The first login requires a password change. If prompted for `Current password:`, enter `changeme` again. Type your new password twice. Input stays hidden.
4. If SSH closes the connection, reconnect with the new password. If you disconnect before saving the change, the next login will still require it.

**The initial password is public. Anyone who can reach SSH could change it first.** The [SSH configuration](config/10-root.conf) permits root password login on all interfaces and rejects empty passwords. The image has no firewall rules. Use an isolated network for setup and keep SSH off the public Internet.

Use a client with [keyboard-interactive authentication](https://manpages.debian.org/trixie/openssh-server/sshd_config.5.en.html#KbdInteractiveAuthentication) enabled, as in the default OpenSSH client. This lets PAM handle both password entry and the mandatory change under enforcing SELinux. A client restricted to the SSH `password` method cannot log in.

The builder marks the root password expired with [`passwd --expire`](https://manpages.debian.org/trixie/passwd/passwd.1.en.html). The [boot service](config/r6s-firstboot.service) generates missing host keys on the device before SSH starts. Reboots preserve the new password and host keys.

When PAM replaces `/etc/shadow`, a [systemd path unit](config/r6s-shadow.path) triggers [`restorecon`](config/r6s-shadow.service) to restore the active file's `shadow_t` label. The same check runs at boot.

The optional [debug UART](https://wiki.friendlyelec.com/wiki/index.php/NanoPi_R6S#Configure_parameters_for_serial_port) can help diagnose network issues or verify the SSH host fingerprint. Use 3.3 V TTL, 1500000 baud, 8N1, no flow control. With power off, cross TX and RX, connect GND and leave the power pin disconnected. After login, run `ip -br address` and `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`.

### Use the rest of the drive

The root partition doesn't grow automatically. With both partitions unmounted, use GParted on another Linux system to move the backup GPT to the end of the drive and expand the second partition and its Btrfs filesystem. Keep both partition start offsets and filesystem UUIDs unchanged.

## Ethernet

[udev](config/70-r6s-net.rules) names each port by hardware path. NetworkManager manages both IPv4 and IPv6 and [passes DNS settings to systemd-resolved](config/10-r6s-network.conf). The [builder](scripts/configure.sh) creates one autoconnect profile per port in `/etc/NetworkManager/system-connections/`. Each profile has the same name as its interface.

| Port | Interface | Hardware path and controller | Route metric |
| --- | --- | --- | ---: |
| WAN | `wan` | `0003:31:00.0` r8169 | 100 |
| LAN1 | `lan1` | `0004:41:00.0` r8169 | 200 |
| LAN2 | `lan2` | `fe1c0000.ethernet` SoC GMAC | 300 |

All three ports use DHCPv4 (`ipv4.method auto`). With [`ipv6.method auto`](https://manpages.debian.org/trixie/network-manager/nm-settings-nmcli.5.en.html#ipv6_setting), NetworkManager processes router advertisements (RAs). A /64 prefix with the autonomous flag enables SLAAC with an EUI-64 interface identifier. If the router sets the managed flag, NetworkManager requests an address via DHCPv6.

Unplugged ports don't delay boot. The metrics above apply to both IPv4 and IPv6. Among otherwise equal routes, the lowest metric wins. Bridging, forwarding, NAT and DHCP servers are off by default.

The image includes the `nftables` package for the `nft` command. `nftables.service` is disabled and `/etc/nftables.conf` is empty. On a fresh boot, `nft list ruleset` prints nothing.

```bash
nmcli device status
nmcli -f NAME,DEVICE connection show --active
nmcli -f ipv4.method,ipv4.route-metric,ipv6.method,ipv6.route-metric connection show wan
ip -4 route
ip -6 route
ip -6 address show scope global
resolvectl status
```

## USB 3.0

Debian's 6.12.122 device tree leaves the lower USB 3.0 Type-A port disabled. The [boot hooks](scripts/zz-r6s-boot) apply a [board overlay](config/r6s-usb3.dtso) based on [Linux commit 0cc356c](https://github.com/torvalds/linux/commit/0cc356ce96d92155d98570f08e1229c509d2263c). It enables the host at `fc000000`, its USB 2.0 and SuperSpeed PHYs and the 5 V supply. The second controller at `fcd00000` is left unchanged.

The hooks merge the overlay into `/boot/r6s.dtb` at build time and after kernel changes, only for the disabled Debian 6.12 layout. They preserve the packaged DTB under `/usr/lib`. If the kernel already enables the port, the hooks copy its DTB unchanged. Both boot paths load the same file.

Plug a SuperSpeed drive into the lower port and check the live device tree and negotiated speed. Expect `okay`, `host` and a device speed of `5000` Mbit/s. A USB 2.0 drive can only negotiate up to `480`.

```bash
for prop in status dr_mode; do tr '\0' '\n' <"/proc/device-tree/usb@fc000000/$prop"; done
grep -H . /sys/bus/usb/devices/*-*/speed
lsblk -o NAME,TRAN,SIZE,MODEL
```

## CPU frequency

The image includes `linux-cpupower` and enables [cpupower-performance.service](config/cpupower-performance.service). At boot, the service runs `cpupower frequency-set -g performance` once. A successful run shows up as `active (exited)`.

```bash
systemctl status cpupower-performance.service
cpupower frequency-info
grep . /sys/devices/system/cpu/cpufreq/policy*/scaling_governor
```

To leave the governor selection to the kernel on subsequent boots, run `systemctl disable cpupower-performance.service`. This leaves the current setting in place until reboot.

## zram

[systemd-zram-generator](https://manpages.debian.org/trixie/systemd-zram-generator/zram-generator.conf.5.en.html) creates `/dev/zram0` at boot. Its [size and memory limit](config/zram-generator.conf) are each half of usable RAM. An 8 GB board typically shows about 3.9 GiB of swap. Memory is allocated on demand. There is no disk swap or writeback device.

The image uses LZ4 and swap priority 5. It keeps Debian's default `sysctl` settings, including `vm.page-cluster` and `vm.swappiness`.

The first three commands print the expected size, device size and [memory limit](https://docs.kernel.org/admin-guide/blockdev/zram.html) in MiB. [Version 1.2.1](https://github.com/systemd/zram-generator/blob/v1.2.1/src/config.rs) rounds total RAM down to whole MiB before dividing by two.

```bash
awk '/^MemTotal:/ {print int($2/1024)/2, "MiB"}' /proc/meminfo
awk '{print $1/1048576, "MiB"}' /sys/block/zram0/disksize
awk '{print $4/1048576, "MiB"}' /sys/block/zram0/mm_stat
zramctl
swapon --show
sysctl vm.page-cluster
```

## Bootloader and partitions

[mmdebstrap](scripts/bootstrap.sh) installs Debian `minbase`, the Debian arm64 kernel, Realtek firmware, OpenSSH and command-line tools. The image uses Debian's package and security repositories.

Use the [combined Rockchip image](https://docs.u-boot.org/en/v2026.10/board/rockchip/rockchip.html) `u-boot-rockchip.bin`. The separate files from [FriendlyElec's build scripts](https://wiki.friendlyelec.com/wiki/index.php/NanoPi_R6S#Download_scripts_and_image_files) have a different layout.

| Offset | Contents |
| ---: | --- |
| 32 KiB | U-Boot at sector 64 (512-byte sectors) |
| 16 MiB | 512 MiB ext4 mounted at `/boot` |
| 528 MiB | Btrfs subvolume `@` mounted at `/` with LZO compression, with 1 MiB left at the end of the image for the backup GPT |

U-Boot reads [extlinux.conf](https://docs.u-boot.org/en/v2025.10/develop/bootstd/extlinux.html) with [boot.scr](config/boot.cmd.in) as a fallback. Both the post-install and post-removal [hooks](scripts/zz-r6s-boot) follow Debian's `/vmlinuz` symlink, accept `-arm64` and `-arm64-16k` releases and update the matching kernel, initramfs and `/boot/r6s.dtb`. Check `df -h /boot` before upgrading. If the hook fails, fix the error before rebooting. After boot, check `uname -r` and `getconf PAGESIZE` (4096 by default, 16384 for `arm64-16k`).

To identify the devices mounted at `/` and `/boot`, use `findmnt`.

```bash
findmnt -no SOURCE,FSTYPE,FSROOT,OPTIONS /
findmnt -no SOURCE,FSTYPE /boot
btrfs subvolume show /
```

## Tests

The build checks the [root filesystem](tests/check.py), [host key generation and password persistence](tests/firstboot.py) and [disk image](scripts/pack.sh). Run `python3 tests/properties.py` separately to check partition layouts, zram rounding and interrupted setup.

To try the image before flashing it, run [boot_vm.py](tests/boot_vm.py) as a regular user. QEMU boots a temporary copy twice with different amounts of RAM. The test checks serial login, SSH password authentication, host key persistence and zram sizing.

```bash
sudo apt-get install --no-install-recommends qemu-system-arm openssh-client iproute2 python3-pexpect cpio
sudo chown "$(id -u):$(id -g)" out/r6s-trixie.img
chmod 600 out/r6s-trixie.img
PATH="/usr/sbin:$PATH" python3 tests/boot_vm.py out/r6s-trixie.img
```

For an SSH-first test, use a fresh network namespace. The test forwards port 2222 only on its isolated loopback and checks mandatory password rotation and interrupted setup. It verifies the active NetworkManager profiles, DHCPv4 hostname packets, DNS, SLAAC and route metrics on all three NICs, then disconnects and reconnects `wan` to test IPv4 and IPv6 failover. This requires user namespaces.

```bash
PATH="/usr/sbin:$PATH" unshare -Urn python3 tests/boot_vm.py --network out/r6s-trixie.img
```

QEMU boots the kernel directly. The network test adds virtual NIC naming rules to a temporary copy of the initramfs. The test checks that both hooks regenerate the expected DTB and reads a virtual SuperSpeed drive through an emulated xHCI controller. Check U-Boot, physical Ethernet mapping, stateful DHCPv6 and USB 3.0 power and speed on the board.

## License

[MIT](LICENSE) covers the scripts, configuration, tests and documentation in this repository. U-Boot, firmware, the Linux kernel and Debian packages retain their own licenses.
