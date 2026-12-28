#!/usr/bin/env python3
"""Finite model checks for the builder's layout, zram policy and setup gate."""
from itertools import pairwise
from pathlib import Path

repo = Path(__file__).resolve().parents[1]
config = repo / "config"


def require(value, message):
    if not value:
        raise SystemExit("FAIL: " + message)


# The packer independently checks the ACTUAL descriptor and bytes in every
# image. Here we exhaust the size parameter of the planned layout in sectors.
sector = 512
mib = 2**20 // sector
# The loader always starts at sector 64. Its end is monotone in its size,
# so proving the largest permitted length covers every smaller nonempty file.
loader_end = 64 + ((16 * 2**20 - 32768) + sector - 1) // sector
require(loader_end == 32768, "maximum combined loader ends at the first partition")
packer = (repo / "scripts/pack.sh").read_text().splitlines()
mkfs, = [line.split() for line in packer if line.startswith("mkfs.btrfs ")]
fs_sector = int(mkfs[mkfs.index("-s") + 1])
node = int(mkfs[mkfs.index("-n") + 1])
require((fs_sector, node) == (4096, 16384), "Btrfs sector and node sizes")
for page in (4096, 16384):
    require(page % fs_sector == 0 and node % page == 0, "Btrfs sector, page and node alignment")
for size in range(3072, 65536 + 1):
    n = size * mib
    regions = [(0, 34), (64, loader_end), (32768, 32768 + 1048576),
               (1081344, 1081344 + (size - 529) * mib), (n - 33, n)]
    require(all(0 <= a < b <= n for a, b in regions)
            and all(b <= c for (_, b), (c, _) in pairwise(regions)),
            f"partition overlap at {size} MiB")
    require(all(boundary * sector % node == 0 for boundary in regions[3]),
            f"Btrfs partition alignment at {size} MiB")
print("PASS: layout and Btrfs alignment for all 62465 supported sizes")

# For MemTotal in KiB, write k = 2048*q+r. The generator first truncates
# k to whole MiB, then halves it. Subtract q MiB and exhaust both parities.
zram = (config / "zram-generator.conf").read_text().splitlines()
for key in ("zram-size", "zram-resident-limit"):
    require([line for line in zram if line.startswith(key)] == [key + " = ram / 2"], key)
for remainder in range(2048):
    generated = (remainder // 1024) * (mib * sector // 2)
    require(generated == (0 if remainder < 1024 else 524288)
            and 0 <= remainder * 512 - generated < 524288,
            "whole and half MiB results must have less than 512 KiB rounding loss")
print("PASS: both half-RAM settings have <512 KiB rounding loss")

# Preconditions: the image ships with an expired password and no host keys.
# ssh-keygen -A preserves existing keys. PAM denies a session on expiry until
# an atomic password change succeeds. The guest test checks these contracts.
builder = (repo / "scripts/configure.sh").read_text()
require(builder.count("chpasswd") == builder.count("passwd --expire root") == 1 and
        builder.index("chpasswd") < builder.index("passwd --expire root"), "initial expiry ordering")
require({"UsePAM yes", "KbdInteractiveAuthentication yes", "PasswordAuthentication no",
         "PermitRootLogin yes", "PermitEmptyPasswords no"}
        <= set((config/"10-root.conf").read_text().splitlines()), "PAM password authentication")
unit = (config/"ssh-after-setup.conf").read_text().splitlines()
require({"Requires=r6s-firstboot.service", "After=r6s-firstboot.service"} <= set(unit),
        "SSH requires successful key generation")
setup = (config/"r6s-firstboot.service").read_text().splitlines()
require([s for s in setup if s.startswith("Exec")] == ["ExecStart=/usr/bin/ssh-keygen -A"]
        and "Type=oneshot" in setup and not any("tty" in s for s in setup),
        "unattended boot can only generate missing keys")
watch = (config/"r6s-shadow.path").read_text().splitlines()
repair = (config/"r6s-shadow.service").read_text().splitlines()
require("PathChanged=/etc/shadow" in watch and
        "ExecStart=/usr/sbin/restorecon -F /etc/shadow" in repair and
        all("Before=ssh.service serial-getty@ttyS2.service" in unit for unit in (watch, repair)),
        "restore the shadow label at boot and on replacement")

# State = (phase, number of host key pairs, password changed). All strict
# subsets of the three key pairs are equivalent up to permutation. A reboot
# can interrupt any phase and must never reset the changed password.
initial = ("boot", 0, False)
goal = ("shell", 3, True)


def successors(state):
    phase, count, changed = state
    yield ("boot", count, changed)
    if phase == "boot":
        yield ("keygen", count, changed)
    elif phase == "keygen":
        if count < 3:
            yield ("keygen", count+1, changed)
        else:
            yield ("listen", count, changed)
    elif phase == "listen":
        yield state  # failed authentication or expired non-interactive command
        yield ("shell" if changed else "change", count, changed)
    elif phase == "change":
        yield ("listen", count, False)  # aborted or rejected password change
        yield ("listen", count, True)   # successful change, reconnect
    elif phase == "shell":
        yield ("listen", count, True)


edges = {}
pending = {initial}
while pending:
    state = pending.pop()
    phase, count, changed = state
    require(phase in ("boot", "keygen") or count == 3, "SSH without keys")
    require(phase != "shell" or state == goal, "shell before password change")
    edges[state] = set(successors(state))
    require(all(n >= count and (new or not changed) for _, n, new in edges[state]),
            "boot lost keys or reset the password")
    pending |= edges[state] - edges.keys()
require(goal in edges, "no authenticated shell")
can_finish = {goal}
while True:
    more = {state for state, targets in edges.items() if targets & can_finish} - can_finish
    if not more:
        break
    can_finish |= more
require(can_finish == edges.keys(), "unrecoverable setup state")
print(f"PASS: all {len(edges)} reachable login states are safe and have a path to completion")
