#!/usr/bin/env python3
"""Build invariants. Run on the staging directory before filesystem creation."""
import configparser
import itertools
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from uuid import UUID
import zlib


def check(value, label):
    if not value:
        raise SystemExit("FAIL: " + label)
    print("PASS:", label)


def get(*cmd):
    return subprocess.check_output(cmd, text=True).strip()


w = Path(sys.argv[1]).resolve()
r = w / "root"
b = r / "boot"
ports = {"wan": "0003:31:00.0", "lan1": "0004:41:00.0", "lan2": "fe1c0000.ethernet"}
rules = (r / "etc/udev/rules.d/70-r6s-net.rules").read_text()
pairs = re.findall(r'KERNELS=="([^"]+)", NAME:="([^"]+)"', rules)
check(len(pairs) == 3 and {name: path for path, name in pairs} == ports, "physical port mapping")
check((r / "etc/hostname").read_text().strip() == "nanopi-r6s"
      and "127.0.1.1 nanopi-r6s" in (r / "etc/hosts").read_text().splitlines(),
      "discoverable hostname matches local resolution")
nm = r / "etc/NetworkManager"
settings = configparser.ConfigParser(interpolation=None)
settings.read(nm / "conf.d/10-r6s-network.conf")
check(settings["main"]["dns"] == "systemd-resolved" and settings["main"]["hostname-mode"] == "none"
      and os.readlink(r / "etc/resolv.conf") == "../run/systemd/resolve/stub-resolv.conf",
      "NetworkManager uses resolved and preserves the hostname")
profiles = nm / "system-connections"
check({p.name for p in profiles.iterdir()} == {name + ".nmconnection" for name in ports},
      "one NetworkManager profile per port")
ids = set()
metrics = {"ipv4": {}, "ipv6": {}}
for index, name in enumerate(ports, 1):
    profile = profiles / (name + ".nmconnection")
    mode = profile.stat()
    check(not profile.is_symlink() and mode.st_uid == mode.st_gid == 0 and mode.st_mode & 0o777 == 0o600,
          name + " profile is root-only")
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(profile)
    con = cfg["connection"]
    ids.add(UUID(con["uuid"]))
    check(con["type"] == "ethernet" and con["interface-name"] == con["id"] == name
          and con.getboolean("autoconnect", fallback=True) and not cfg["ethernet"]
          and cfg["ipv6"]["addr-gen-mode"] == "eui64", name + " Ethernet autoconnect and EUI-64")
    for family, priorities in metrics.items():
        ip = cfg[family]
        priorities[name] = ip.getint("route-metric")
        check(ip["method"] == "auto" and ip.getboolean("dhcp-send-hostname")
              and priorities[name] == index * 100
              and not any(re.match(r"address|gateway|route\d", k) for k in ip),
              name + " automatic " + family + " with no fixed addresses or routes")
check(len(ids) == len(ports), "unique connection UUIDs")

# Exhaust every nonempty set of available default routes. Assume otherwise
# equivalent routes in the same table, where the lowest metric wins.
for size in range(1, len(ports) + 1):
    for available in itertools.combinations(ports, size):
        check(all(min(available, key=m.get) == available[0] for m in metrics.values()),
              "matching preferred default route among " + ", ".join(available))

check((r / "etc/machine-id").stat().st_size == 0 and not (r / "var/lib/systemd/random-seed").exists(),
      "fresh machine identity")
# Debian ships an empty /root/.ssh and an authorized_keys(5) manual page.
auth = [p for p in r.rglob("authorized_keys*") if p != r/"usr/share/man/man5/authorized_keys.5.gz"]
check(not list((r / "etc/ssh").glob("ssh_host_*")) and not auth
      and all(p.is_dir() and not p.is_symlink() and not list(p.iterdir()) for p in r.rglob(".ssh")),
      "no preinstalled SSH keys")
root_entry, = [s.split(":") for s in (r / "etc/shadow").read_text().splitlines() if s.startswith("root:")]
check(root_entry[1].startswith("$") and root_entry[2] == "0",
      "root password hashed and expired before first login")
unit = r / "etc/systemd/system"
for name in ["r6s-firstboot.service", "ssh.service", "NetworkManager.service",
             "r6s-shadow.path", "r6s-shadow.service",
             "systemd-resolved.service", "serial-getty@ttyS2.service", "cpupower-performance.service"]:
    check(get("systemctl", "--root", r, "is-enabled", name) == "enabled", name + " enabled")
check(all(os.readlink(unit / name) == "/dev/null" for name in ("ssh.socket", "sshd-keygen.service")),
      "no socket activation or early key generation")
check(all(os.readlink(unit / name) == "/dev/null" for name in (
      "systemd-networkd.service", "systemd-networkd.socket", "systemd-networkd-wait-online.service"))
      and not (unit / "network-online.target.wants/NetworkManager-wait-online.service").is_symlink(),
      "no competing networkd or wait for disconnected ports")
nft = subprocess.run(["systemctl", "--root", r, "is-enabled", "nftables.service"],
                     capture_output=True, text=True)
check(nft.returncode == 1 and nft.stdout.strip() == "disabled"
      and os.access(r / "usr/sbin/nft", os.X_OK) and (r / "etc/nftables.conf").read_bytes() == b"",
      "nft available, nftables.service disabled and no preset rules")
check(subprocess.check_output(["systemd-analyze", "--root", r, "cat-config", "sysctl.d", "/etc/sysctl.conf"])
      == (w / "sysctl.defaults").read_bytes(), "Debian sysctl configuration unchanged")
drop = (unit / "ssh.service.d/10-setup.conf").read_text().splitlines()
check({"Requires=r6s-firstboot.service", "After=r6s-firstboot.service"} <= set(drop)
      and not any(line.startswith("Condition") for line in drop)
      and "ExecStart=/usr/bin/ssh-keygen -A" in (unit/"r6s-firstboot.service").read_text().splitlines(),
      "SSH requires host keys without a serial password prompt")

# Restrict the image to minbase, explicitly requested tools and their Debian
# dependencies. dpkg --audit runs in configure.sh before this inventory check.
records = {}
for stanza in (r / "var/lib/dpkg/status").read_text().strip().split("\n\n"):
    fields = dict(re.findall(r"^([\w-]+): (.*)$", stanza, re.M))
    if fields.get("Status") == "install ok installed":
        records[fields["Package"]] = fields
pkgs = set(records)
flavour = os.environ.get("KERNEL_FLAVOUR", "arm64")
page = {"arm64": (4, 1), "arm64-16k": (16, 2)}[flavour]
tools = set("""linux-cpupower initramfs-tools busybox firmware-realtek device-tree-compiler btrfs-progs systemd-sysv
systemd-resolved systemd-timesyncd systemd-zram-generator udev network-manager iproute2 nftables
iputils-ping openssh-server ca-certificates locales less nano kmod e2fsprogs fdisk
util-linux procps fake-hwclock""".split())
tools.add("linux-image-" + flavour)
tools.update({"selinux-basics", "selinux-policy-default", "selinux-utils", "policycoreutils",
              "policycoreutils-python-utils", "python3-selinux", "auditd"})
wanted = tools | {name for name, fields in records.items()
                  if fields.get("Priority") == "required" or fields.get("Essential") == "yes"}
check(wanted <= pkgs, "Debian kernel and requested tools")
check("netplan.io" not in pkgs and not list((r / "etc/netplan").glob("*.yaml")),
      "no Netplan renderer or YAML profiles")
selinux = (r / "etc/selinux/config").read_text().splitlines()
check({"SELINUX=enforcing", "SELINUXTYPE=default"} <= set(selinux)
      and "apparmor" not in pkgs and not (r / ".autorelabel").exists()
      and get("systemctl", "--root", r, "is-enabled", "auditd.service") == "enabled",
      "SELinux default policy enforcing, audit enabled, no AppArmor")
for name in ("/", "/boot", "/etc/shadow", "/usr/lib/systemd/systemd", "/usr/sbin/sshd",
             "/etc/systemd/system/r6s-firstboot.service", "/etc/kernel/postinst.d/zz-r6s-boot",
             "/etc/kernel/postrm.d/zz-r6s-boot", "/boot/r6s.dtb", "/boot/extlinux/extlinux.conf",
             "/boot/boot.scr", "/usr/share/r6s/usb3.dtbo", "/etc/NetworkManager/conf.d/10-r6s-network.conf",
             *(f"/etc/NetworkManager/system-connections/{p}.nmconnection" for p in ports)):
    expected = get("chroot", r, "/usr/sbin/matchpathcon", "-n", name)
    actual = os.getxattr(r / name.lstrip("/"), "security.selinux").rstrip(b"\0").decode()
    check(actual == expected and ":unlabeled_t:" not in actual, "SELinux label on " + name)
cpupower = r / "usr/bin/cpupower"
check(cpupower.is_file() and os.access(cpupower, os.X_OK), "cpupower executable")
governor = "cpupower-performance.service"
check((unit / "multi-user.target.wants" / governor).is_symlink()
      and "ExecStart=/usr/bin/cpupower frequency-set -g performance" in
      (unit / governor).read_text().splitlines(), "performance governor at boot")


def package_names(line):
    return set(re.findall(r"(?:^|[,|])\s*([a-z0-9+.-]+)", line))


providers = {name: {name} for name in pkgs}
for name, fields in records.items():
    for alias in package_names(fields.get("Provides", "")):
        providers.setdefault(alias, set()).add(name)
pending = wanted.copy()
while pending:
    fields = records[pending.pop()]
    for kind in ("Pre-Depends", "Depends"):
        names = package_names(fields.get(kind, ""))
        more = set().union(*(providers.get(n, set()) for n in names)) - wanted
        pending.update(more)
        wanted.update(more)
if pkgs != wanted:
    raise SystemExit(f"Unexpected installed packages: {sorted(pkgs - wanted)}")
print("PASS: only Debian base system, requested tools and dependencies")

# Exercise the target's APT with a local, synthetic kernel upgrade. A pin
# alone can hold the metapackage back. Keep unrelated recommendations working.
with tempfile.TemporaryDirectory(dir=r / "run") as tmp:
    fixture = Path(tmp)
    path = "/run/" + fixture.name
    meta = "linux-image-" + flavour
    old, new = ("linux-image-" + version + "-" + flavour for version in ("1", "2"))

    def package(name, version, fields=""):
        return f"Package: {name}\nArchitecture: arm64\nVersion: {version}\n{fields}\n"

    installed = "Status: install ok installed\n"
    (fixture / "status").write_text(package(meta, 1, installed + f"Depends: {old}\n")
                                    + package(old, 1, installed + "Recommends: apparmor\n"))
    (fixture / "sources.list").write_text("deb file:/upgrade trixie main\n")
    (fixture / "lists").mkdir()
    index = fixture / "lists/_upgrade_dists_trixie_main_binary-arm64_Packages"
    available = {meta: f"Depends: {new}\n", new: "Recommends: apparmor, test-recommendation\n",
                 "apparmor": "", "test-recommendation": ""}
    index.write_text("".join(package(name, 2, fields + f"Filename: {name}.deb\nSize: 1\n")
                             for name, fields in available.items()))
    plan = get("chroot", r, "apt", "-s", "-o", f"Dir::State={path}", "-o", f"Dir::State::status={path}/status",
               "-o", f"Dir::Etc::sourcelist={path}/sources.list", "-o", "Dir::Etc::sourceparts=-",
               "-o", "Dir::Cache::pkgcache=", "-o", "Dir::Cache::srcpkgcache=", "upgrade")
    check(set(re.findall(r"^Inst (\S+)", plan, re.M)) == {meta, new, "test-recommendation"}
          and not re.search(r"^Remv ", plan, re.M),
          "apt upgrade installs the new kernel and unrelated recommendations without AppArmor")

root_id = (w / "root.uuid").read_text().strip()
boot_id = (w / "boot.uuid").read_text().strip()
fstab = [line.split() for line in (r / "etc/fstab").read_text().splitlines()]
check(root_id != boot_id and fstab == [
      [f"UUID={root_id}", "/", "btrfs", "subvol=@,compress=lzo,noatime", "0", "0"],
      [f"UUID={boot_id}", "/boot", "ext4", "defaults,noatime", "0", "2"]],
      "independent UUIDs, Btrfs @ root with LZO, ext4 boot")
zram = (r / "etc/systemd/zram-generator.conf").read_text().splitlines()
check("systemd-zram-generator" in pkgs and zram == [
      "[zram0]", "zram-size = ram / 2", "zram-resident-limit = ram / 2",
      "compression-algorithm = lz4", "swap-priority = 5"
      ] and not (pkgs & {"zram-tools", "dphys-swapfile", "swapspace", "ubuntu-zram-config"})
      and not any((r / f).exists() for f in ("swapfile", "swap.img", "var/swap"))
      and not list(unit.rglob("*.swap")),
      "only LZ4 zram swap, size and resident limit 50% RAM, priority 5")
entry = dict(l.strip().split(maxsplit=1) for l in (b / "extlinux/extlinux.conf").read_text().splitlines())
check([arg for arg in entry["append"].split() if arg.startswith(("root=", "rootfstype=", "rootflags="))]
      == ["root=UUID=" + root_id, "rootfstype=btrfs", "rootflags=subvol=@,compress=lzo"],
      "kernel mounts the Btrfs root subvolume specified in fstab")
check({"apparmor=0", "security=selinux", "enforcing=1", "audit=1", "audit_backlog_limit=8192"}
      <= set(entry["append"].split()), "SELinux boot arguments")
cmd = (b / "boot.cmd").read_bytes()
scr = (b / "boot.scr").read_bytes()
check(scr[72:] == cmd and zlib.crc32(scr[64:]) == int.from_bytes(scr[24:28], "big")
      and zlib.crc32(scr[:4]+bytes(4)+scr[8:64]) == int.from_bytes(scr[4:8], "big")
      and entry["append"].encode() in cmd and "root=UUID="+root_id in entry["append"].split(),
      "U-Boot script CRCs and same kernel arguments in both boot paths")
k = entry["linux"].removeprefix("/vmlinuz-")
check(any((r / "usr/lib/modules" / k / "kernel/drivers/block/zram").glob("zram.ko*")),
      "zram module for selected kernel")
kernel = (b / ("config-" + k)).read_text().splitlines()
check("CONFIG_BTRFS_FS=m" in kernel and "CONFIG_BTRFS_FS_POSIX_ACL=y" in kernel,
      "Btrfs module and POSIX ACL support")
check({"CONFIG_SECURITY_SELINUX=y", "CONFIG_AUDIT=y", "CONFIG_EXT4_FS_SECURITY=y"}
      <= set(kernel), "kernel supports SELinux, audit and ext4 security labels")
with (b / ("vmlinuz-" + k)).open("rb") as source:
    header = source.read(64)
check(k.endswith("-" + flavour) and "linux-image-" + k in pkgs
      and f"CONFIG_ARM64_{page[0]}K_PAGES=y" in kernel and header[56:60] == b"ARM\x64"
      and (header[24] >> 1) & 3 == page[1], f"kernel package, config and Image agree on {page[0]} KiB pages")
check("CONFIG_ZRAM_BACKEND_LZ4=y" in kernel and "# CONFIG_ZSWAP_DEFAULT_ON is not set" in kernel,
      "kernel supports LZ4 zram and leaves zswap off")
check(entry["default"] == entry["label"] == "debian" and entry["initrd"] == "/initrd.img-"+k
      and entry["fdt"] == "/r6s.dtb" and (b/"Image").resolve() == b/("vmlinuz-"+k)
      and (b/"initrd").resolve() == b/("initrd.img-"+k),
      "matching kernel and initramfs")
dt = b / "r6s.dtb"
stock = r / ("usr/lib/linux-image-" + k) / "rockchip/rk3588s-nanopi-r6s.dtb"
usb = "/usb@fc000000"
phy = "/syscon@fd5d0000/usb2phy@0"
otg = phy + "/otg-port"
superspeed = "/phy@fed80000"
drivers = ("USB_DWC3", "USB_XHCI_HCD", "USB_XHCI_PLATFORM", "PHY_ROCKCHIP_USBDP",
           "PHY_ROCKCHIP_INNO_USB2", "USB_STORAGE", "USB_UAS")
check(all(any(f"CONFIG_{d}={m}" in kernel for m in ("m", "y")) for d in drivers),
      "kernel supports R6S USB3 host, PHYs and storage")
check(get("fdtget", dt, usb, "dr_mode") == "host"
      and all(get("fdtget", "-d", "okay", dt, n, "status") == "okay" for n in (usb, phy, otg, superspeed)),
      "R6S USB3 host and both PHYs enabled")
if get("fdtget", "-d", "okay", stock, usb, "status") == "disabled":
    # Independently construct the only permitted property changes. Compare
    # the entire sorted tree so unrelated edits (including PCIe) fail the build.
    vbus = "/vcc5v0-usb-otg0-regulator"
    handle = get("fdtget", "-t", "u", dt, vbus, "phandle")
    check(0 < int(handle) < 0xffffffff and get("fdtget", dt, vbus, "regulator-name") == "vcc5v0_usb_otg0",
          "USB3 VBUS regulator")
    with tempfile.TemporaryDirectory(dir=w) as tmp:
        ref = Path(tmp) / "expected.dtb"
        ref.write_bytes(stock.read_bytes())
        for n in (usb, phy, otg, superspeed):
            get("fdtput", "-t", "s", ref, n, "status", "okay")
        get("fdtput", "-t", "s", ref, usb, "dr_mode", "host")
        get("fdtput", "-t", "u", ref, vbus, "phandle", handle)
        get("fdtput", "-t", "u", ref, otg, "phy-supply", handle)
        canonical = ["dtc", "-q", "-s", "-I", "dtb", "-O", "dtb"]
        check(subprocess.check_output([*canonical, dt]) == subprocess.check_output([*canonical, ref]),
              "only the seven USB3 properties differ from the selected kernel DTB")
else:
    check(dt.read_bytes() == stock.read_bytes(), "native USB3 DTB preserved byte for byte")
check(get("fdtget", dt, "/", "compatible").split()[0] == "friendlyarm,nanopi-r6s"
      and (r / "usr/lib/firmware/rtl_nic/rtl8125b-2.fw").is_file(), "board and firmware")
for node in ("mmc@fe2c0000", "mmc@fe2e0000", "ethernet@fe1c0000", "pcie@fe180000", "pcie@fe190000"):
    check(get("fdtget", dt, "/"+node, "status") == "okay", node)
for node, port in (("/pcie@fe180000", "wan"), ("/pcie@fe190000", "lan1")):
    domain = int(get("fdtget", "-t", "x", dt, node, "linux,pci-domain"), 16)
    bus = int(get("fdtget", "-t", "x", dt, node, "bus-range").split()[0], 16)
    check(f"{domain:04x}:{bus+1:02x}:00.0" == ports[port], port+" downstream PCI address")

env = dict(line.split("=", 1) for line in get("strings", w / "loader.bin").splitlines()
           if re.match(r"^(kernel_addr_r|fdt_addr_r|ramdisk_addr_r)=", line))
regions = []
for filename, addr in (("Image", "kernel_addr_r"), ("initrd", "ramdisk_addr_r"), ("r6s.dtb", "fdt_addr_r")):
    start = int(env[addr], 0)
    length = (b / filename).stat().st_size
    if filename == "Image":
        with (b / filename).open("rb") as source:
            length = max(length, int.from_bytes(source.read(24)[16:24], "little"))
    if filename == "r6s.dtb":
        length += 65536
    regions.append((start, start+length))
check(all(0 < z-a < 64*1024**2 for a,z in regions)
      and all(z <= c or d <= a for (a,z),(c,d) in itertools.combinations(regions, 2)),
      "all U-Boot load ranges disjoint and within the pinned loader limits")
