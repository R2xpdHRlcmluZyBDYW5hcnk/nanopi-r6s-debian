#!/usr/bin/env python3
"""Exercise real arm64 passwd/ssh-keygen in a disposable copy under a PTY."""
import os
from pathlib import Path
import pty
import secrets
import select
import signal
import subprocess
import sys
import tempfile
import time


def require(test, msg):
    if not test:
        raise RuntimeError(msg)


def run_prompt(root, interrupt):
    pid, fd = pty.fork()
    if pid == 0:
        os.execv("/usr/sbin/chroot", ["chroot", str(root), "/usr/local/sbin/r6s-firstboot"])
    buf = b""
    password = secrets.token_urlsafe(24).encode()
    deadline = time.monotonic() + 90

    def read_until(token):
        nonlocal buf
        while token not in buf:
            require(time.monotonic() < deadline, "first boot prompt timed out")
            if select.select([fd], [], [], 1)[0]:
                chunk = os.read(fd, 4096)
                require(chunk, "first boot exited too early")
                buf += chunk
                require(password not in buf, "password was echoed")
        buf = buf.split(token, 1)[1]

    try:
        read_until(b"New password:")
        if interrupt:
            return
        os.write(fd, password + b"\n")
        read_until(b"Retype new password:")
        os.write(fd, password + b"\n")
        read_until(b"Password set.")
        while time.monotonic() < deadline:
            done, code = os.waitpid(pid, os.WNOHANG)
            if done:
                pid = None
                require(code == 0, "setup failed")
                return
            time.sleep(0.1)
        raise RuntimeError("setup did not exit")
    finally:
        if pid:
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.waitpid(pid, 0)
        os.close(fd)


source = Path(sys.argv[1]).resolve()
require(source != Path("/") and (source/"usr/local/sbin/r6s-firstboot").is_file(), "expected a staging tree")
with tempfile.TemporaryDirectory(prefix="r6s-pty-", dir="/var/tmp") as temp:
    root = Path(temp)/"root"
    subprocess.run(["cp", "-a", "--reflink=auto", str(source), str(root)], check=True)
    marker = root/"var/lib/r6s/password-set"

    def status():
        return subprocess.check_output(["chroot", root, "passwd", "-S", "root"]).split()[1]

    def keys():
        return {k.name: k.read_bytes() for k in (root/"etc/ssh").glob("ssh_host_*_key.pub")}

    require(status() == b"L" and not marker.exists() and not keys(), "unsafe initial state")
    run_prompt(root, True)
    require(status() == b"L" and not marker.exists() and not keys(), "interrupted setup")
    run_prompt(root, False)
    initial = keys()
    require(status() == b"P" and marker.is_file() and "ssh_host_ed25519_key.pub" in initial,
            "password setup or host key generation failed")
    (root/"run/sshd").mkdir(mode=0o755, parents=True, exist_ok=True)
    subprocess.run(["chroot", root, "/usr/sbin/sshd", "-t"], check=True)
    subprocess.run(["chroot", root, "/usr/local/sbin/r6s-firstboot"], check=True, timeout=10)
    require(keys() == initial and status() == b"P", "setup did not preserve previous state")
    require(not (source/"var/lib/r6s/password-set").exists() and
            not list((source/"etc/ssh").glob("ssh_host_*")), "source tree changed")
print("PASS: locked -> interrupted -> set -> re-run. Host keys valid and stable, image unchanged.")
