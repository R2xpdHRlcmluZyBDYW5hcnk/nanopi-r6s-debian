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
for size in range(3072, 65536 + 1):
    n = size * mib
    regions = [(0, 34), (64, loader_end), (32768, 32768 + 1048576),
               (1081344, 1081344 + (size - 529) * mib), (n - 33, n)]
    require(all(0 <= a < b <= n for a, b in regions)
            and all(b <= c for (_, b), (c, _) in pairwise(regions)),
            f"partition overlap at {size} MiB")
print("PASS: layout for all 62465 supported sizes")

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

# Model atomic passwd/key operations, an effective sync barrier and local,
# unmodified systemd units. A power loss may discard unsynced writes.
# Only terminal success produces the marker. Reboots can occur repeatedly.
marker = "/var/lib/r6s/password-set"
unit = (config / "ssh-after-setup.conf").read_text().splitlines()
require({"Requires=r6s-firstboot.service", "After=r6s-firstboot.service",
         "ConditionPathExists=" + marker} <= set(unit), "SSH gate")
require("ConditionPathExists=!" + marker in (config / "r6s-firstboot.service").read_text().splitlines(),
        "completed setup must not run again")
setup = (repo / "scripts/r6s-firstboot").read_text()
steps = ["if passwd root && passwd -S root", "ssh-keygen -A", "sync -f /etc",
         ': >"$state/password-set"', 'sync -f "$state"']
require(all(setup.count(s) == 1 for s in steps) and
        all(setup.index(a) < setup.index(b) for a, b in pairwise(steps)), "local setup ordering")

# State is (program counter, durable-or-visible password, keys, marker).
initial = ("boot", False, False, False)
goal = ("ssh", True, True, True)


def successors(state):
    pc, password, keys, done = state
    if pc == "boot":
        yield ("ssh" if done else "prompt", password, keys, done)
    elif pc == "prompt":
        yield ("prompt", False, keys, False)  # rejected password, locked again
        yield ("keygen", True, keys, False)
    elif pc == "keygen":
        yield ("sync", password, True, False)
    elif pc == "sync":
        yield ("mark", password, keys, False)
    elif pc == "mark":
        yield ("commit", password, keys, True)
    elif pc == "commit":
        yield ("ssh", password, keys, done)
    # Interrupt or reboot, including keygen/flush failure before the marker.
    yield ("boot", password, keys, done)
    if pc in ("keygen", "sync"):
        yield initial
        yield ("boot", False, keys, False)
        yield ("boot", password, False, False)
    if pc == "commit":
        yield ("boot", password, keys, False)


edges = {}
pending = {initial}
while pending:
    state = pending.pop()
    pc, password, keys, done = state
    require(not done or (password and keys), "incomplete state marked ready")
    require(pc != "ssh" or state == goal, "early SSH")
    edges[state] = set(successors(state))
    pending |= edges[state] - edges.keys()
require(goal in edges and edges[goal] == {("boot", True, True, True)}, "repeat boot")
can_finish = {goal}
while True:
    more = {state for state, targets in edges.items() if targets & can_finish} - can_finish
    if not more:
        break
    can_finish |= more
require(can_finish == edges.keys(), "unrecoverable setup state")
print(f"PASS: all {len(edges)} reachable setup states are safe and have a path to completion")
