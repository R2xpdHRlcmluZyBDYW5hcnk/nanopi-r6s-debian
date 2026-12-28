#!/usr/bin/env python3
"""Check unattended key generation and retry in an isolated arm64 copy."""
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile


def require(test, msg):
    if not test:
        raise RuntimeError(msg)


source = Path(sys.argv[1]).resolve()
unit = source/"etc/systemd/system/r6s-firstboot.service"
require(source != Path("/") and unit.is_file(), "expected a staging tree")
commands = [line.split("=", 1)[1].split() for line in unit.read_text().splitlines()
            if line.startswith("ExecStart=")]
require(commands == [["/usr/bin/ssh-keygen", "-A"]], "unexpected first boot command")


def shadow(tree):
    return next(s for s in (tree/"etc/shadow").read_text().splitlines() if s.startswith("root:"))


with tempfile.TemporaryDirectory(prefix="r6s-keys-", dir="/var/tmp") as temp:
    root = Path(temp)/"root"
    subprocess.run(["cp", "-a", "--reflink=auto", str(source), str(root)], check=True)
    ssh = root/"etc/ssh"

    def run(*args, data=b""):
        subprocess.run(["chroot", root, *args], input=data, check=True, timeout=90)

    def keys():
        return {k.name: k.read_bytes() for k in ssh.glob("ssh_host_*_key.pub")}

    initial = shadow(source)
    require(initial.split(":")[2] == "0" and not keys(), "expected expired password and no keys")
    # Simulate an interrupted first boot with only one key pair on disk.
    run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", "/etc/ssh/ssh_host_ed25519_key")
    partial = keys()
    run(*commands[0])
    complete = keys()
    require(partial.items() < complete.items() and shadow(root) == initial,
            "key recovery changed the password or replaced an existing host key")
    (root/"run/sshd").mkdir(mode=0o755, parents=True, exist_ok=True)
    run("/usr/sbin/sshd", "-t")
    run("chpasswd", data=b"root:" + secrets.token_hex(16).encode() + b"\n")
    changed = shadow(root)
    require(changed != initial and int(changed.split(":")[2]) > 0, "password change failed")
    run(*commands[0])
    require(keys() == complete and shadow(root) == changed, "boot reset credentials")
    require(shadow(source) == initial and not list((source/"etc/ssh").glob("ssh_host_*")),
            "source tree changed")
print("PASS: missing keys recovered, changed password and host keys preserved, image unchanged")
