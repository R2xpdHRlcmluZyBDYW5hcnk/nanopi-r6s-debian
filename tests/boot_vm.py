#!/usr/bin/env python3
"""Two-boot test for a trusted local image. Never forward guest ports."""
import argparse
import os
from pathlib import Path
import re
import secrets
import select
import socket
import subprocess as sp
import tempfile
import time


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def extract(image, work):
    """Use only the documented boot partition. Do not mount the image."""
    sp.run(["cp", "--sparse=always", "--reflink=auto", "--", image, work/"guest.img"], check=True)
    sp.run(["dd", "if=guest.img", "of=boot.fs", "bs=1M", "skip=16", "count=512",
            "status=none"], cwd=work, check=True)

    def dump(source, dest):
        sp.run(["debugfs", "-R", f"dump {source} {dest}", "boot.fs"], cwd=work, check=True)
        require((work/dest).stat().st_size > 0, "boot file missing")

    dump("/extlinux/extlinux.conf", "entry")
    entry = dict(line.strip().split(maxsplit=1) for line in (work/"entry").read_text().splitlines())
    for key in ("linux", "initrd"):
        require(re.fullmatch(r"/[a-zA-Z0-9+._-]+", entry[key]), "invalid boot path")
        dump(entry[key], key)
    result = re.search(r"\broot=UUID=([0-9a-f-]{36})\b", entry["append"])
    require(result, "missing root UUID")
    return result.group(1)


def network_check(send, until):
    # QEMU does not emulate the board's PCI/GMAC topology. Supply those names
    # only in the disposable guest, without changing its Netplan configuration.
    send(b"for i in 0 1 2; do ip link set eth$i down; done; "
         b"ip link set eth0 name wan; ip link set eth1 name lan1; "
         b"ip link set eth2 name lan2; echo NAMED_''DONE")
    until(b"NAMED_DONE")
    send(b"netplan generate && systemctl restart systemd-networkd; "
         b"sleep 10; echo BEGIN_''LEASE; ip -color=never -4 -br addr; "
         b"ip -color=never -4 route show default; ip -color=never -6 -o addr show scope global; "
         b"ip -color=never -6 route show default; echo END_''LEASE")
    until(b"BEGIN_LEASE")
    result = until(b"END_LEASE").decode(errors="replace")
    for n, name in enumerate(("wan", "lan1", "lan2")):
        require(re.search(rf"\b{name}\s+UP\s+10\.77\.{n}\.15/24\b", result), name+" DHCPv4")
        require(re.search(rf"\b{name}\s+inet6 fd42:{n+1}::5054:ff:fe01:10{n}/64\b", result),
                name+" SLAAC EUI-64 address")
        for proto in ("dhcp", "ra"):
            require(re.search(rf"default .* dev {name} proto {proto} .*?metric {(n+1)*100}\b", result),
                    name+" "+proto+" route")
        print("PASS:", name, "DHCPv4, SLAAC and both default route metrics")


def boot(work, uuid, password, first, network=False):
    # A 16 KiB kernel may round a 1 MiB RAM increment out of MemTotal.
    # Cross a memory block boundary and still test whole/half MiB rounding.
    entry = (work/"entry").read_text()
    version = re.search(r"^\s*linux /vmlinuz-([\w.+-]+)$", entry, re.M)[1]
    expected = 16384 if version.endswith("-arm64-16k") else 4096
    second_ram = "1665" if expected == 16384 else "1537"
    security = " ".join(re.findall(r"\b(?:apparmor|security|selinux|enforcing|audit|audit_backlog_limit)=\S+", entry))
    # The third virtual PCI UART matches the target firstboot service's ttyS2.
    cmd = ["qemu-system-aarch64", "-M", "virt,gic-version=3", "-cpu", "max",
           "-accel", "tcg,thread=multi", "-smp", "3", "-m", "1536" if first else second_ram, "-nodefaults",
           "-display", "none", "-monitor", "none", "-no-reboot",
           "-serial", "file:console.log", "-device", "virtio-rng-pci",
           "-kernel", "linux", "-initrd", "initrd",
           "-append", f"root=UUID={uuid} rootfstype=ext4 rw rootwait console=ttyAMA0,115200n8 {security}",
           "-drive", "file=guest.img,format=raw,if=virtio"]
    for i, backend in enumerate(("null", "null", "stdio")):
        cmd += ["-chardev", f"{backend},id=s{i}", "-device", f"pci-serial,chardev=s{i}"]
    if network:
        require({name for _, name in socket.if_nameindex()} == {"lo"}, "use unshare -Urn for --network")
        cmd[cmd.index("-append") + 1] += " net.ifnames=0"
        for n in range(3):
            cmd += ["-netdev", f"user,id=n{n},ipv4=on,net=10.77.{n}.0/24,ipv6=on,ipv6-net=fd42:{n+1}::/64",
                    "-device", f"virtio-net-pci,netdev=n{n},romfile=,mac=52:54:00:01:01:0{n}"]
    else:
        cmd += ["-nic", "none"]
    vm = sp.Popen(cmd, cwd=work, stdin=sp.PIPE, stdout=sp.PIPE)
    buf = b""

    def send(line):
        vm.stdin.write(line + b"\r")
        vm.stdin.flush()

    def until(token, timeout=60):
        nonlocal buf
        end = time.monotonic() + timeout
        while token not in buf:
            require(vm.poll() is None and time.monotonic() < end, f"waiting for {token!r}")
            if select.select([vm.stdout], [], [], 1)[0]:
                buf += os.read(vm.stdout.fileno(), 4096)
                require(password not in buf, "password echoed by serial port")
        head, buf = buf.split(token, 1)
        return head

    try:
        if first:
            until(b"New password:", 180)
            require(b"Started" not in b"\n".join(
                line for line in (work/"console.log").read_bytes().splitlines() if b"ssh.service" in line
            ), "sshd started before local setup")
            send(password)
            until(b"Retype new password:")
            send(password)
            until(b"Password set.")
        until(b"login:", 180)
        send(b"root")
        until(b"Password:")
        send(password)
        until(b"# ")
        send(b"echo PAGE_''SIZE $(getconf PAGESIZE)")
        until(b"PAGE_SIZE ")
        require(int(until(b"\n").strip()) == expected, "guest page size")
        print(f"PASS: guest page size {expected} bytes")
        send(b"test \"$(getenforce)\" = Enforcing && grep -qw selinux /sys/kernel/security/lsm && "
             b"! grep -qw apparmor /sys/kernel/security/lsm && "
             b"systemctl is-active --quiet auditd && "
             b"grep -qw audit_backlog_limit=8192 /proc/cmdline && auditctl -s | grep -Fxq 'lost 0' && "
             b"matchpathcon -V / /boot /etc/shadow /usr/sbin/sshd /etc/ssh/ssh_host_ed25519_key "
             b"&& echo POLICY_''OK")
        until(b"POLICY_OK")
        print("PASS: SELinux enforcing, AppArmor inactive, auditd active with no lost records")
        # Both Debian hook events must follow the selected /vmlinuz.
        send(b"k=$(uname -r); /etc/kernel/postinst.d/zz-r6s-boot && "
             b"/etc/kernel/postrm.d/zz-r6s-boot && "
             b"matchpathcon -V /boot/Image /boot/initrd /boot/r6s.dtb /boot/extlinux/extlinux.conf && "
             b"(for f in /boot/r6s.dtb /boot/extlinux/extlinux.conf; do "
             b"test \"$(stat -c %C $f)\" = \"$(matchpathcon -n $f)\" || exit 1; done) && "
             b"grep -Fq \"linux /vmlinuz-$k\" /boot/extlinux/extlinux.conf && "
             b"cmp /boot/r6s.dtb /usr/lib/linux-image-$k/rockchip/rk3588s-nanopi-r6s.dtb && "
             b"echo HOOKS_''OK $k")
        until(b"HOOKS_OK ")
        require(until(b"\n").strip() == version.encode(), "running kernel and boot hooks")
        print("PASS: postinst and postrm select the running kernel and its DTB")
        send(b"size=$(awk '/^MemTotal:/ {printf \"%.0f\", int($2/1024)*524288}' /proc/meminfo); "
             b"test $(wc -l </proc/swaps) -eq 2 && "
             b"grep -Eq '^/dev/zram0[[:space:]].*[[:space:]]5$' /proc/swaps && "
             b"test $(cat /sys/block/zram0/disksize) = $size && "
             b"test $(awk '{print $4}' /sys/block/zram0/mm_stat) = $size && "
             b"test $(cat /proc/sys/vm/page-cluster) = 0 && "
             b"grep -Fxq N /sys/module/zswap/parameters/enabled && "
             b"grep -Fq '[lz4]' /sys/block/zram0/comp_algorithm && "
             b"grep -Fxq none /sys/block/zram0/backing_dev && "
             b"systemctl is-active --quiet dev-zram0.swap && echo ZRAM_''OK $size")
        until(b"ZRAM_OK ")
        size = int(until(b"\n").strip())
        print(f"PASS: LZ4 zram only, 50% size and limit ({size / 2**20:g} MiB), priority 5, no backing device")
        # Use the guest's own public host key and loopback. No forwarded ports.
        send(b"sed 's/^/127.0.0.1 /' /etc/ssh/ssh_host_ed25519_key.pub >/run/test-known")
        until(b"# ")
        send(b"ssh -o UserKnownHostsFile=/run/test-known -o StrictHostKeyChecking=yes "
             b"-o HostKeyAlgorithms=ssh-ed25519 -o PreferredAuthentications=password "
             b"root@127.0.0.1 'test $(id -u) = 0' && echo SSH_''OK")
        until(b"password:")
        send(password)
        until(b"SSH_OK")
        send(b"sha256sum /etc/ssh/ssh_host_ed25519_key.pub | cut -c1-64; echo HASH_''END")
        digest = re.findall(b"[a-f0-9]{64}", until(b"HASH_END"))[-1]
        if network:
            network_check(send, until)
        send(b"systemctl poweroff")
        require(vm.wait(timeout=90) == 0, "guest did not shut down cleanly")
        print("PASS: serial root login and authenticated SSH on guest loopback")
        return digest, size
    finally:
        if vm.poll() is None:
            vm.terminate()
            try:
                vm.wait(timeout=10)
            except sp.TimeoutExpired:
                vm.kill()
                vm.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--network", action="store_true", help="test three virtual NICs in a new network namespace")
    parser.add_argument("image", type=Path)
    args = parser.parse_args()
    require(args.image.is_file(), "expected a local raw image file")
    with tempfile.TemporaryDirectory(prefix="r6s-vm-", dir="/var/tmp") as directory:
        target = Path(directory)
        fsid = extract(args.image.resolve(), target)
        secret = secrets.token_hex(16).encode()
        key, size = boot(target, fsid, secret, True, args.network)
        second_key, second_size = boot(target, fsid, secret, False)
        require(second_key == key, "host key changed")
        require(second_size != size, "zram did not resize after guest RAM changed")
        print("PASS: second boot preserves password and SSH host key")
