#!/bin/bash
# Build a raw image as a new ordinary file. No disk discovery or flashing.
set -euo pipefail
umask 022
export LC_ALL=C
here=$(cd "$(dirname "$0")" && pwd -P)
if [[ $EUID != 0 || $# != 1 || $1 != *.img ]]; then
    echo "Usage: sudo ./build.sh /path/to/new.img" >&2
    exit 2
fi
for t in mmdebstrap mkimage fdtget sfdisk mkfs.ext4 e2fsck python3 curl \
         dtc fdtput systemctl systemd-analyze chroot dpkg-deb unshare mountpoint; do
    command -v "$t" >/dev/null || { echo "Missing $t" >&2; exit 1; }
done
out=$(realpath -e -- "$(dirname -- "$1")")/$(basename -- "$1")
[[ ! -e $out && ! -L $out ]] || { echo "Output exists: $out" >&2; exit 1; }
size=${SIZE_MIB:-4096}
if ! [[ $size =~ ^[1-9][0-9]{3,4}$ ]] || (( size < 3072 || size > 65536 )); then
    echo 'SIZE_MIB must be an integer from 3072 to 65536' >&2; exit 2;
fi
export KERNEL_FLAVOUR=${KERNEL_FLAVOUR:-arm64}
case $KERNEL_FLAVOUR in
    arm64|arm64-16k) ;;
    *) echo 'KERNEL_FLAVOUR must be arm64 or arm64-16k' >&2; exit 2 ;;
esac
if [[ -n ${LOADER_DEB:-} ]]; then
    LOADER_DEB=$(realpath -e -- "$LOADER_DEB")
    export LOADER_DEB
fi
if [[ -n ${LOADER_BIN:-} ]]; then
    LOADER_BIN=$(realpath -e -- "$LOADER_BIN")
    export LOADER_BIN
fi
scratch=$(mktemp -d /var/tmp/r6s-build.XXXXXXXX)
partial=
cleanup() {
    if [[ -n $partial ]]; then rm -f -- "$partial"; fi
    if findmnt -rn -o TARGET | grep -F "$scratch/" >/dev/null; then
        echo "Mounts remain. Inspect $scratch before cleanup." >&2
    elif [[ $scratch == /var/tmp/r6s-build.???????? ]]; then
        rm -rf --one-file-system -- "$scratch"
    fi
}
trap cleanup EXIT
echo '1/4  Checking the board loader'
bash "$here/scripts/loader.sh" "$scratch"
echo '2/4  Bootstrapping Debian 13 arm64'
bash "$here/scripts/bootstrap.sh" "$scratch/root"
echo '3/4  Configuring the board and checking the root filesystem'
bash "$here/scripts/configure.sh" "$scratch"
echo '4/4  Packing and checking the image'
partial=$(mktemp --tmpdir="$(dirname "$out")" .r6s-image.XXXXXXXX)
bash "$here/scripts/pack.sh" "$scratch" "$partial" "$size"
# Same directory, no replacement even if the destination appeared mid-build.
ln -T -- "$partial" "$out"
sha256sum -- "$out"
