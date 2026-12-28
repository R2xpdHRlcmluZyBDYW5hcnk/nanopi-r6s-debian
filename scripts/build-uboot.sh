#!/bin/bash
# Build upstream U-Boot for the NanoPi R6S. No root privileges or block devices.
set -euo pipefail
if [[ $# != 1 || $1 != *.bin ]]; then
    echo "Usage: $0 /path/to/new.bin" >&2
    exit 2
fi
out=$(realpath -e -- "$(dirname -- "$1")")/$(basename -- "$1")
[[ ! -e $out && ! -L $out ]] || { echo "Output exists: $out" >&2; exit 1; }
case $(dpkg --print-architecture) in
    amd64) export CROSS_COMPILE=aarch64-linux-gnu- ;;
    arm64) export CROSS_COMPILE= ;;
    *) echo 'Use Debian 13 amd64 or arm64' >&2; exit 2 ;;
esac
work=$(mktemp -d --tmpdir="$(dirname -- "$out")" .r6s-uboot.XXXXXXXX)
trap 'rm -rf --one-file-system -- "$work"' EXIT
cd "$work"
fetch() {
    curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 --retry-all-errors \
        --max-time 300 -o "$1" "$2"
    echo "$3  $1" | sha256sum -c -
}
rkbin=https://raw.githubusercontent.com/rockchip-linux/rkbin/3e288fe814e059dd06833495f845cab04ac20a5c/bin/rk35
fetch u-boot.tar.gz https://codeload.github.com/u-boot/u-boot/tar.gz/refs/tags/v2026.10 \
    f943a88389c8fd70a6b0d061a88267465e143c7ca6ea2b75837ab20f5b60c739
fetch ddr.bin "$rkbin/rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.24.bin" \
    2853a0da7ab895af43d50615af73eccf0694115dd0202483ee1c93c9071a42c3
fetch bl31.elf "$rkbin/rk3588_bl31_v1.56.elf" \
    2864c2fc36333e03e7e3fe6459225d320d310850b4ac7620d1f3601efb7d4a9b
tar -xzf u-boot.tar.gz
export ROCKCHIP_TPL="$work/ddr.bin" BL31="$work/bl31.elf" SOURCE_DATE_EPOCH=1791236133
cd u-boot-2026.10
make nanopi-r6s-rk3588s_defconfig
make -j"$(nproc)"
for option in TARGET_NANOPI_R6S_RK3588S SPL_LOAD_FIT BOOTMETH_EXTLINUX BOOTMETH_SCRIPT CMD_BOOTI CMD_EXT4 MMC_SDHCI_ROCKCHIP MMC_DW_ROCKCHIP; do
    grep -Fxq "CONFIG_$option=y" .config
done
test "$(cat include/config/uboot.release)" = 2026.10
test "$(fdtget u-boot.dtb /aliases mmc1)" = /mmc@fe2e0000
test "$(fdtget u-boot.dtb /aliases mmc0)" = /mmc@fe2c0000
test "$(fdtget u-boot.itb /images/fdt-1 description)" = fdt-rockchip/rk3588s-nanopi-r6s
test "$(fdtget u-boot.itb /configurations/config-1 firmware)" = atf-1
cmp -i 0:$((8192*1024-32768)) -n "$(stat -c %s u-boot.itb)" u-boot.itb u-boot-rockchip.bin
ln -T -- u-boot-rockchip.bin "$out"
sha256sum -- "$out"
