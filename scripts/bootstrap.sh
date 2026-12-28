#!/bin/bash
set -euo pipefail
root=$1
mmdebstrap --mode=root --variant=minbase --architectures=arm64 \
  --components=main,non-free-firmware \
  --include=device-tree-compiler,btrfs-progs,nftables \
  --include=selinux-basics,selinux-policy-default,selinux-utils,policycoreutils,policycoreutils-python-utils,python3-selinux,auditd \
  --include=linux-image-"${KERNEL_FLAVOUR:?}",linux-cpupower,initramfs-tools,busybox,firmware-realtek,systemd-sysv,systemd-resolved,systemd-timesyncd,systemd-zram-generator,udev,network-manager,iproute2,iputils-ping,openssh-server,ca-certificates,locales,less,nano,kmod,e2fsprogs,fdisk,util-linux,procps,fake-hwclock \
  --aptopt='Acquire::Retries "3"' --aptopt='Acquire::Languages "none"' \
  trixie "$root" \
  "deb https://deb.debian.org/debian trixie main non-free-firmware" \
  "deb https://deb.debian.org/debian trixie-updates main non-free-firmware" \
  "deb https://security.debian.org/debian-security trixie-security main non-free-firmware"
