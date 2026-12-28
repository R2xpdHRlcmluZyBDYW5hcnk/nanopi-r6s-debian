#!/usr/bin/env python3
"""Two-boot test for a trusted local image. SSH forwarding stays inside an isolated network namespace."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import secrets
import select
import socket
import subprocess as sp
import sys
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
    require(entry["fdt"] == "/r6s.dtb", "invalid board DTB path")
    dump(entry["fdt"], "board.dtb")
    root_args = [arg for arg in entry["append"].split() if arg.startswith(("root=", "rootfstype=", "rootflags="))]
    require(len(root_args) == 3 and re.fullmatch(r"root=UUID=[0-9a-f-]{36}", root_args[0])
            and root_args[1:] == ["rootfstype=btrfs", "rootflags=subvol=@,compress=lzo"], "invalid Btrfs entry")
    return " ".join(root_args)


def ssh_setup(work, password):
    """Exercise the published entry point before touching the serial login."""
    import pexpect

    known = work/"known_hosts"
    args = ["-F", "/dev/null", "-p", "2222", "-o", "ConnectTimeout=5",
            "-o", "PreferredAuthentications=keyboard-interactive", "-o", "NumberOfPasswordPrompts=1",
            "-o", "HostKeyAlgorithms=ssh-ed25519", "-o", "StrictHostKeyChecking=accept-new",
            "-o", f"UserKnownHostsFile={known}", "-o", "GlobalKnownHostsFile=/dev/null"]

    def connect(*command):
        opts = ["-T"] if command else ["-tt"]
        return pexpect.spawn("ssh", args + opts + ["root@127.0.0.1", *command],
                             env={**os.environ, "LC_ALL": "C"}, timeout=30)

    def enter(session, value):
        require(session.waitnoecho(timeout=5), "SSH password prompt echoed input")
        session.sendline(value)

    deadline = time.monotonic() + 120
    while True:
        with connect("echo EARLY_SHELL") as child:
            if child.expect([b"Password:", pexpect.EOF]) == 0:
                enter(child, b"changeme")
                child.expect_exact(b"Current password:")
                require(b"EARLY_SHELL" not in child.before, "command ran before password change")
                break
        require(time.monotonic() < deadline, "SSH not reachable through the DHCP lease")
        time.sleep(1)

    for interrupt in (True, False):
        with connect() as child:
            child.expect_exact(b"Password:")
            enter(child, b"changeme")
            child.expect_exact(b"Current password:")
            enter(child, b"changeme")
            child.expect_exact(b"New password:")
            if interrupt:
                continue
            enter(child, password)
            child.expect_exact(b"Retype new password:")
            enter(child, password)
            child.expect_exact(b"# ")
            child.sendline(b"exit")
            child.expect(pexpect.EOF)
    with connect("true") as child:
        child.expect_exact(b"Password:")
        enter(child, b"changeme")
        child.expect_exact(b"Permission denied")
    with connect("id -u") as child:
        child.expect_exact(b"Password:")
        enter(child, password)
        child.expect_exact(b"\r\n0\r\n")
        child.expect(pexpect.EOF)
    print("PASS: forced SSH change, interrupted retry, old password rejected and new password accepted")


def check_dhcp_hostname(capture):
    # QEMU captures Ethernet frames. Inspect the DHCPv4 client options, not DNS traffic.
    data = capture.read_bytes()
    start = 24
    while start + 16 <= len(data):
        length = int.from_bytes(data[start + 8:start + 12], byteorder=sys.byteorder)
        packet = data[start + 16:start + 16 + length]
        start += 16 + length
        if packet[12:14] != b"\x08\x00" or packet[23:24] != b"\x11":
            continue
        udp = 14 + 4 * (packet[14] & 15)
        # DHCP clients send from UDP 68 to UDP 67. The cookie follows BOOTP.
        if packet[udp:udp+4] != b"\x00\x44\x00\x43" or packet[udp+244:udp+248] != b"\x63\x82\x53\x63":
            continue
        options = packet[udp+248:]
        while options and options[0] != 255:
            if options[0] == 0:
                options = options[1:]
                continue
            end = 2 + options[1]
            if options[0] == 12 and options[2:end] == b"nanopi-r6s":
                return
            options = options[end:]
    raise RuntimeError(f"no DHCP hostname nanopi-r6s in {capture.name}")


def network_check(send, until):
    send(b"echo BEGIN_''LEASE; nmcli -c no -t -f NAME,DEVICE con show --active; "
         b"for n in wan lan1 lan2; do echo PROFILE $n "
         b"$(nmcli -c no -g ipv4.method,ipv6.method con show $n); "
         b"done; resolvectl dns | cat; ip -color=never -4 -br addr; "
         b"ip -color=never -4 route show default; ip -color=never -6 -o addr show scope global; "
         b"ip -color=never -6 route show default; echo END_''LEASE")
    until(b"BEGIN_LEASE")
    result = until(b"END_LEASE").decode(errors="replace")
    for n, name in enumerate(("wan", "lan1", "lan2")):
        require(f"{name}:{name}" in result.splitlines(), name+" active NetworkManager profile")
        require(f"PROFILE {name} auto auto" in result.splitlines(), name+" dual-stack auto configuration")
        require(re.search(rf"\({name}\): .*10\.77\.{n}\.3\b", result), name+" DHCP DNS in resolved")
        require(re.search(rf"\b{name}\s+UP\s+10\.77\.{n}\.15/24\b", result), name+" DHCPv4")
        require(re.search(rf"\b{name}\s+inet6 fd42:{n+1}::5054:ff:fe01:10{n}/64\b", result),
                name+" SLAAC EUI-64 address")
        for proto in ("dhcp", "ra"):
            require(re.search(rf"default .* dev {name} proto {proto} .*?metric {(n+1)*100}\b", result),
                    name+" "+proto+" route")
        print("PASS:", name, "NetworkManager DHCPv4, DNS, SLAAC and both default route metrics")

    # The guest serial console stays connected while WAN goes down and back up.
    # Route lookups do not transmit packets.
    send(b"preferred() { ip -4 route get 192.0.2.1 | grep -qw \"dev $1\" && "
         b"ip -6 route get 2001:db8::1 | grep -qw \"dev $1\"; }; "
         b"preferred wan && nmcli -w 15 device disconnect wan && preferred lan1 && echo FAILOVER_''OK")
    until(b"FAILOVER_OK")
    send(b"nmcli -w 15 connection up wan && for i in {1..30}; do "
         b"preferred wan && echo RECOVERY_''OK && break; sleep 1; done")
    until(b"RECOVERY_OK")
    print("PASS: both address families switch to lan1 and return to wan after reconnection")


def boot(work, root_args, password, first, network=False):
    # A 16 KiB kernel may round a 1 MiB RAM increment out of MemTotal.
    # Cross a memory block boundary and still test whole/half MiB rounding.
    entry = (work/"entry").read_text()
    version = re.search(r"^\s*linux /vmlinuz-([\w.+-]+)$", entry, re.M)[1]
    expected = 16384 if version.endswith("-arm64-16k") else 4096
    second_ram = "1665" if expected == 16384 else "1537"
    security = " ".join(re.findall(r"\b(?:apparmor|security|selinux|enforcing|audit|audit_backlog_limit)=\S+", entry))
    # Keep the board's optional ttyS2 console available for checks after SSH setup.
    cmd = ["qemu-system-aarch64", "-M", "virt,gic-version=3", "-cpu", "max",
           "-accel", "tcg,thread=multi", "-smp", "3", "-m", "1536" if first else second_ram, "-nodefaults",
           "-display", "none", "-monitor", "none", "-no-reboot",
           "-serial", "file:console.log", "-device", "virtio-rng-pci",
           "-kernel", "linux", "-initrd", "initrd",
           "-append", f"{root_args} rw rootwait console=ttyAMA0,115200n8 {security}",
           "-drive", "file=guest.img,format=raw,if=virtio"]
    for i, backend in enumerate(("null", "null", "stdio")):
        cmd += ["-chardev", f"{backend},id=s{i}", "-device", f"pci-serial,chardev=s{i}"]
    # Exercise the Linux xHCI and storage drivers, independently of the R6S PHY.
    if first:
        (work/"stick.img").write_bytes(secrets.token_bytes(1024 * 1024))
        cmd += ["-device", "qemu-xhci,id=xhci", "-drive", "if=none,id=stick,file=stick.img,format=raw,readonly=on",
                "-device", "usb-storage,bus=xhci.0,drive=stick"]
    if network:
        require({name for _, name in socket.if_nameindex()} == {"lo"}, "use unshare -Urn for --network")
        sp.run(["ip", "link", "set", "lo", "up"], check=True)
        # SLIRP needs its DHCP gateway for route checks. Isolate it with the
        # network namespace above. The guest only needs the board's NIC names.
        names = []
        for n, name in enumerate(("wan", "lan1", "lan2")):
            mac = f"52:54:00:01:01:0{n}"
            names.append(f'SUBSYSTEM=="net", ACTION=="add", ATTR{{address}}=="{mac}", NAME:="{name}"\n')
            forward = ",hostfwd=tcp:127.0.0.1:2222-:22" if n == 0 else ""
            cmd += ["-netdev", f"user,id=n{n},ipv4=on,net=10.77.{n}.0/24,ipv6=on,ipv6-net=fd42:{n+1}::/64{forward}",
                    "-object", f"filter-dump,id=cap{n},netdev=n{n},file={name}.pcap",
                    "-device", f"virtio-net-pci,netdev=n{n},romfile=,mac={mac}"]
        # The physical udev paths cannot match virtio. Append a four-byte
        # aligned cpio archive to the first boot's private initramfs only.
        rules = Path("usr/lib/udev/rules.d/70-virtio-names.rules")
        (work/rules.parent).mkdir(parents=True)
        (work/rules).write_text("".join(names))
        extra = sp.check_output(["cpio", "--quiet", "-o", "-H", "newc", "--owner=0:0"],
                                cwd=work, input=f"{rules}\n".encode())
        sp.run(["cp", "initrd", "net-initrd"], cwd=work, check=True)
        with (work/"net-initrd").open("ab") as initrd:
            initrd.write(bytes(-initrd.tell() % 4) + extra)
        cmd[cmd.index("-initrd") + 1] = "net-initrd"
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
        until(b"nanopi-r6s login:", 180)
        if first and network:
            ssh_setup(work, password)
        send(b"root")
        until(b"Password:")
        if first and not network:
            send(b"changeme")
            until(b"Current password:")
            send(b"changeme")
            until(b"New password:")
            send(password)
            until(b"Retype new password:")
            send(password)
        else:
            send(password)
        until(b"# ")
        send(b"test \"$(hostname)\" = nanopi-r6s && test \"$(getent shadow root | cut -d: -f3)\" -gt 0 "
             b"&& echo ACCOUNT_''OK")
        until(b"ACCOUNT_OK")
        send(b"echo PAGE_''SIZE $(getconf PAGESIZE)")
        until(b"PAGE_SIZE ")
        require(int(until(b"\n").strip()) == expected, "guest page size")
        print(f"PASS: guest page size {expected} bytes")
        send(b"test \"$(findmnt -nr -M / -o FSTYPE,FSROOT)\" = 'btrfs /@' && "
             b"findmnt -nr -M / -o OPTIONS | tr ',' '\\n' | grep -Fxq compress=lzo && "
             b"test \"$(findmnt -nr -M /boot -o FSTYPE)\" = ext4 && "
             b"btrfs subvolume show / >/dev/null && echo MOUNTS_''OK")
        until(b"MOUNTS_OK")
        print("PASS: Btrfs @ root with LZO compression and separate ext4 boot")
        send(b"test \"$(getenforce)\" = Enforcing && grep -qw selinux /sys/kernel/security/lsm && "
             b"! grep -qw apparmor /sys/kernel/security/lsm && "
             b"systemctl is-active --quiet auditd && systemctl is-active --quiet r6s-shadow.path && "
             b"test \"$(systemctl show -p Result --value r6s-shadow.service)\" = success && "
             b"grep -qw audit_backlog_limit=8192 /proc/cmdline && auditctl -s | grep -Fxq 'lost 0' && "
             b"matchpathcon -V / /boot /etc/shadow /usr/sbin/sshd /etc/ssh/ssh_host_ed25519_key "
             b"&& echo POLICY_''OK")
        until(b"POLICY_OK")
        print("PASS: SELinux enforcing, shadow label verified, AppArmor inactive, no lost audit records")
        send(b"systemctl is-active --quiet NetworkManager && systemctl is-active --quiet systemd-resolved "
             b"&& ! systemctl is-active --quiet systemd-networkd && echo NM_''OK")
        until(b"NM_OK")
        print("PASS: NetworkManager and resolved active, networkd inactive")
        send(b"test \"$(systemctl is-enabled nftables.service)\" = disabled && "
             b"test \"$(systemctl is-active nftables.service)\" = inactive && "
             b"rules=$(nft list ruleset) && test -z \"$rules\" && "
             b"systemctl is-active --quiet systemd-sysctl.service && "
             b"echo DEFAULTS_''OK $(sysctl -n vm.page-cluster)")
        until(b"DEFAULTS_OK ")
        page_cluster = int(until(b"\n").strip())
        print(f"PASS: nftables disabled and inactive, empty ruleset, systemd-sysctl active, vm.page-cluster={page_cluster}")
        if first:
            stick = hashlib.sha256((work/"stick.img").read_bytes()).hexdigest().encode()
            send(b"grep -Fxq 5000 /sys/bus/usb/devices/*-*/speed && "
                 b"sha256sum /dev/sda | grep -q ^" + stick + b" && echo USB_''OK")
            until(b"USB_OK")
            print("PASS: virtual SuperSpeed storage enumerated at 5000 Mbit/s and read back correctly")
        # Both events must regenerate the validated DTB from the selected kernel.
        digest = hashlib.sha256((work/"board.dtb").read_bytes()).hexdigest().encode()
        send(b"k=$(uname -r); for hook in postinst postrm; do "
             b"rm -f /boot/r6s.dtb && /etc/kernel/$hook.d/zz-r6s-boot && "
             b"sha256sum /boot/r6s.dtb | grep -q ^" + digest + b" || break; echo DTB_''OK $hook; done")
        until(b"DTB_OK postinst")
        until(b"DTB_OK postrm")
        send(b"test \"$(fdtget /boot/r6s.dtb /usb@fc000000 dr_mode)\" = host && "
             b"matchpathcon -V /boot/Image /boot/initrd /boot/r6s.dtb /boot/extlinux/extlinux.conf && "
             b"(for f in /boot/r6s.dtb /boot/extlinux/extlinux.conf; do "
             b"test \"$(stat -c %C $f)\" = \"$(matchpathcon -n $f)\" || exit 1; done) && "
             b"grep -Fq \"linux /vmlinuz-$k\" /boot/extlinux/extlinux.conf && "
             b"echo HOOKS_''OK $k")
        until(b"HOOKS_OK ")
        require(until(b"\n").strip() == version.encode(), "running kernel and boot hooks")
        print("PASS: postinst and postrm select the running kernel and its DTB")
        send(b"size=$(awk '/^MemTotal:/ {printf \"%.0f\", int($2/1024)*524288}' /proc/meminfo); "
             b"test $(wc -l </proc/swaps) -eq 2 && "
             b"grep -Eq '^/dev/zram0[[:space:]].*[[:space:]]5$' /proc/swaps && "
             b"test $(cat /sys/block/zram0/disksize) = $size && "
             b"test $(awk '{print $4}' /sys/block/zram0/mm_stat) = $size && "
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
             b"-o HostKeyAlgorithms=ssh-ed25519 -o PreferredAuthentications=keyboard-interactive "
             b"root@127.0.0.1 'test $(id -u) = 0' && echo SSH_''OK")
        until(b"Password:")
        send(password)
        until(b"SSH_OK")
        send(b"sha256sum /etc/ssh/ssh_host_ed25519_key.pub | cut -c1-64; echo HASH_''END")
        digest = re.findall(b"[a-f0-9]{64}", until(b"HASH_END"))[-1]
        if network:
            network_check(send, until)
        send(b"systemctl poweroff")
        require(vm.wait(timeout=90) == 0, "guest did not shut down cleanly")
        if network:
            for name in ("wan", "lan1", "lan2"):
                check_dhcp_hostname(work/f"{name}.pcap")
            print("PASS: nanopi-r6s advertised over DHCPv4 on all three NICs")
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
        root_args = extract(args.image.resolve(), target)
        secret = secrets.token_hex(16).encode()
        key, size = boot(target, root_args, secret, True, args.network)
        second_key, second_size = boot(target, root_args, secret, False)
        require(second_key == key, "host key changed")
        require(second_size != size, "zram did not resize after guest RAM changed")
        print("PASS: second boot preserves password and SSH host key")
