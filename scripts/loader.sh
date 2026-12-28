#!/bin/bash
# Stage and verify the combined upstream R6S boot binary.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd -P)
cd "$1"
if [[ -z ${LOADER_BIN:-}${LOADER_SHA256:-} ]]; then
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
if [[ ! -f ${LOADER_BIN:-} || ! ${LOADER_SHA256:-} =~ ^[0-9a-f]{64}$ ]]; then
    echo 'Use LOADER_BIN with its LOADER_SHA256' >&2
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


# Reject stale cached loaders even when their user-supplied digest is correct.
with Path("loader.bin").open("rb") as image:
    if b"ddr-v1.24-a4ba73facc" not in image.read(256 * 1024):
        raise SystemExit("Expected Rockchip RK3588 DDR v1.24")
versions = {"u-boot": b"U-Boot 2026.10 ", "atf-1": b"bl31-v1.56"}
fit = Path("loader.itb").read_bytes()
base = int.from_bytes(fit[4:8], "big")
for name in ("u-boot", "atf-1", "atf-2", "atf-3", "fdt-1"):
    node = "/images/" + name
    start = base + int(prop(node, "data-offset", "u"))
    end = start + int(prop(node, "data-size", "u"))
    digest = bytes(map(int, prop(node + "/hash", "value", "bu").split()))
    if not base <= start < end <= len(fit) or hashlib.sha256(fit[start:end]).digest() != digest:
        raise SystemExit("Invalid FIT payload: " + name)
    if name in versions and versions[name] not in fit[start:end]:
        raise SystemExit("Unexpected FIT component version: " + name)
PY
