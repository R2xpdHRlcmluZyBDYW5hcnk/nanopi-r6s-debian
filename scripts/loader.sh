#!/bin/bash
# Unpack only the R6S boot binary. Never install the package on host or target.
set -euo pipefail
cd "$1"
pkg=linux-u-boot-nanopi-r6s-vendor_26.8.3_arm64__2025.10-Se50b-P0ed0-He70a-V6098-B5da4-R448a.deb
url="https://apt.armbian.com/pool/main/l/linux-u-boot-nanopi-r6s-vendor/$pkg"
if [[ -n ${LOADER_DEB:-} ]]; then
    cp -- "$LOADER_DEB" loader.deb
else
    curl -fLsS --proto '=https' --proto-redir '=https' --retry 3 --max-time 120 -o loader.deb "$url"
fi
echo '9ad82188e1910fb3cdddfdf197b559be7f7d6540fa1b3e36b9f75035b77ad9e1  loader.deb' | sha256sum -c -
dpkg-deb -x loader.deb unpack
cp unpack/usr/lib/linux-u-boot-vendor-nanopi-r6s/u-boot-rockchip.bin loader.bin
echo 'b6c599f69c1d9a4c2073bf8a57a3773091da541d760d465b9fc30227f4558f9f  loader.bin' | sha256sum -c -
test "$(stat -c %s loader.bin)" -eq 9723904
