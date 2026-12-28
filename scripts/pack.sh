#!/bin/bash
set -euo pipefail
w=$(realpath -e "$1")
out=$2
mib=$3
[[ $w == /var/tmp/r6s-build.???????? && -d $w/root && ! -L $w/root ]]
[[ $out == */.r6s-image.???????? && -f $out && ! -s $out && ! -L $out ]]
test "$(stat -c %h "$out")" = 1
[[ $mib =~ ^[1-9][0-9]{3,4}$ ]]
(( mib >= 3072 && mib <= 65536 ))
cd "$w"
root_mib=$((mib-529))
mv root/boot boot
install -d -m755 root/boot
chroot root /usr/sbin/setfiles -F /etc/selinux/default/contexts/files/file_contexts /boot
truncate -s 512M boot.fs
truncate -s "${root_mib}M" root.fs
mkfs.ext4 -q -F -m0 -L R6SBOOT -U "$(cat boot.uuid)" -O '^orphan_file,^metadata_csum_seed' \
    -E lazy_itable_init=0,lazy_journal_init=0 -d boot boot.fs
# Create @ and populate it offline, preserving the staged SELinux labels.
# A 4 KiB sectorsize works with both supported arm64 page sizes.
mkdir tree
mv root tree/@
mkfs.btrfs -q -f -s 4096 -n 16384 -L R6SROOT -U "$(cat root.uuid)" \
    --rootdir tree --subvol rw:@ --compress lzo root.fs
e2fsck -fn boot.fs
btrfs check --readonly --check-data-csum root.fs
btrfs inspect-internal dump-tree -t root root.fs | grep -E 'root ref key .* name @$' >/dev/null
test "$(blkid -p -o value -s TYPE boot.fs)" = ext4
test "$(blkid -p -o value -s TYPE root.fs)" = btrfs
for part in boot root; do
    test "$(blkid -p -o value -s UUID "$part.fs")" = "$(cat "$part.uuid")"
done
truncate -s "${mib}M" "$out"
sfdisk --quiet --no-reread --no-tell-kernel --wipe never "$out" <<EOF
label: gpt
unit: sectors

start=32768, size=1048576, type=linux, name="R6SBOOT", attrs="LegacyBIOSBootable"
start=1081344, size=$((root_mib*2048)), type=linux, name="R6SROOT"
EOF
dd if=loader.bin of="$out" bs=32K seek=1 conv=notrunc status=none
dd if=boot.fs of="$out" bs=1M seek=16 conv=sparse,notrunc status=none
dd if=root.fs of="$out" bs=1M seek=528 conv=sparse,notrunc,fsync status=none
sfdisk --verify "$out"
python3 - "$out" <<'PY'
import itertools, json, os, subprocess, sys
image = sys.argv[1]
t = json.loads(subprocess.check_output(["sfdisk", "-J", image]))["partitiontable"]
p, q = t["partitions"]
if t["label"] != "gpt" or t["sectorsize"] != 512 or p["start"] != 32768 or q["start"] != 1081344:
    sys.exit("Unexpected disk geometry")
ranges = [(0, 34*512), ((t["lastlba"]+1)*512, os.stat(image).st_size)]
for name, start in [("loader.bin", 32768), ("boot.fs", p["start"]*512), ("root.fs", q["start"]*512)]:
    length = os.stat(name).st_size
    ranges.append((start, start+length))
    subprocess.run(["cmp", "-i", f"0:{start}", "-n", str(length), name, image], check=True)
if any(info["size"]*512 != os.stat(file).st_size for info, file in [(p,"boot.fs"),(q,"root.fs")]):
    sys.exit("Partition length mismatch")
if not all(0 <= a < b for a,b in ranges) or not all(b <= c or d <= a for (a,b),(c,d) in itertools.combinations(ranges,2)):
    sys.exit("Overlapping regions")
print("PASS: GPT, bootloader and both partitions are disjoint. All three payloads read back correctly.")
PY
