#!/bin/bash
# Stage only the R6S boot binary. Never install the package on host or target.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd -P)
cd "$1"
if [[ -z ${LOADER_DEB:-}${LOADER_BIN:-}${LOADER_SHA256:-} ]]; then
    # The image builder runs as root. Compile upstream code without privileges.
    work=$(mktemp -d /var/tmp/r6s-loader.XXXXXXXX)
    trap 'rm -rf --one-file-system -- "$work"' EXIT
    if [[ $EUID == 0 ]]; then
        chown nobody "$work"
        runuser -u nobody -- env -i HOME="$work" PATH=/usr/bin:/bin LC_ALL=C \
            bash -s -- "$work/loader.bin" < "$here/build-uboot.sh"
    else
        bash "$here/build-uboot.sh" "$work/loader.bin"
    fi
    LOADER_BIN="$work/loader.bin"
    LOADER_SHA256=$(sha256sum "$LOADER_BIN" | cut -d' ' -f1)
fi
if [[ -n ${LOADER_BIN:-} || -n ${LOADER_SHA256:-} ]]; then
    if [[ -n ${LOADER_DEB:-} || ! -f ${LOADER_BIN:-} || ! ${LOADER_SHA256:-} =~ ^[0-9a-f]{64}$ ]]; then
        echo 'Use LOADER_BIN with its LOADER_SHA256, without LOADER_DEB' >&2
        exit 2
    fi
    cp -- "$LOADER_BIN" loader.bin
    echo "$LOADER_SHA256  loader.bin" | sha256sum -c -
    # Rockchip ID block at sector 64, FIT at 8 MiB, first partition at 16 MiB.
    test "$(stat -c %s loader.bin)" -le $((16*1024*1024-32768))
    test "$(head -c4 loader.bin)" = RKNS
    dd if=loader.bin of=loader.itb bs=32K skip=255 status=none
    test "$(fdtget loader.itb /images/fdt-1 description)" = fdt-rockchip/rk3588s-nanopi-r6s
    test "$(fdtget loader.itb /configurations/config-1 firmware)" = atf-1
    # The FIT stores its payloads after the header. A readable header alone
    # does not establish that the last payload (the board DTB) is intact.
    python3 - <<'PY'
import hashlib
from pathlib import Path
import subprocess


def prop(node, key, kind):
    return subprocess.check_output(["fdtget", "-t", kind, "loader.itb", node, key], text=True).strip()


fit = Path("loader.itb").read_bytes()
base = int.from_bytes(fit[4:8], "big")
for name in ("u-boot", "atf-1", "atf-2", "atf-3", "fdt-1"):
    node = "/images/" + name
    start = base + int(prop(node, "data-offset", "u"))
    end = start + int(prop(node, "data-size", "u"))
    digest = bytes(map(int, prop(node + "/hash", "value", "bu").split()))
    if not base <= start < end <= len(fit) or hashlib.sha256(fit[start:end]).digest() != digest:
        raise SystemExit("Invalid FIT payload: " + name)
PY
    exit 0
fi
# Explicit compatibility path for the previously pinned Armbian package.
cp -- "$LOADER_DEB" loader.deb
echo '9ad82188e1910fb3cdddfdf197b559be7f7d6540fa1b3e36b9f75035b77ad9e1  loader.deb' | sha256sum -c -
dpkg-deb -x loader.deb unpack
cp unpack/usr/lib/linux-u-boot-vendor-nanopi-r6s/u-boot-rockchip.bin loader.bin
echo 'b6c599f69c1d9a4c2073bf8a57a3773091da541d760d465b9fc30227f4558f9f  loader.bin' | sha256sum -c -
test "$(stat -c %s loader.bin)" -eq 9723904
