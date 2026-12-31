# NanoPi R6S Debian 13 arm64

[English](README.md)

为 NanoPi R6S（RK3588S）构建无桌面的 Debian 13（Trixie）镜像，可写入 TF 卡或 eMMC。

**[首次登录](#首次登录)** 在路由器里找到 `nanopi-r6s`，通过 SSH 用 `root` 和初始密码 `changeme` 登录。首次登录必须改密，无需串口。请只在可信局域网中完成设置。

## 构建镜像

在 arm64 或 amd64 的 Debian 13 上构建。预留至少 10 GiB 磁盘空间，确保能访问 Debian 软件源和 GitHub。构建目录所在的文件系统须支持 `security.selinux` 扩展属性。

```bash
sudo apt-get update
sudo apt-get install --no-install-recommends \
  git ca-certificates curl mmdebstrap debian-archive-keyring arch-test \
  systemd util-linux fdisk e2fsprogs btrfs-progs u-boot-tools device-tree-compiler \
  binutils python3 build-essential bison flex bc swig \
  libssl-dev libgnutls28-dev python3-dev python3-setuptools python3-pyelftools
```

在 amd64 上还要安装 QEMU，才能在 chroot 中运行 arm64 程序。安装后运行 `arch-test`，应显示 `arm64: ok`。

```bash
sudo apt-get install --no-install-recommends qemu-user qemu-user-binfmt gcc-aarch64-linux-gnu
arch-test arm64
```

<details>
<summary>在 WSL2 上构建</summary>

将项目放在 WSL2 发行版的 Linux 文件系统中。如果装好 QEMU 后 `arch-test` 仍然失败，先确认 `/proc/sys/fs/binfmt_misc/status` 显示 `enabled`，再注册 arm64 解释器。

```bash
if ! test -e /proc/sys/fs/binfmt_misc/qemu-aarch64; then
    sudo sh -c 'cat /usr/lib/binfmt.d/qemu-aarch64.conf > /proc/sys/fs/binfmt_misc/register'
fi
arch-test arm64
```

</details>

在仓库根目录执行构建脚本。

```bash
mkdir -p out
sudo ./build.sh "$PWD/out/r6s-trixie.img"
```

默认生成 4 GiB 的镜像并输出 SHA-256 校验值。脚本不会覆盖已有文件，生成的镜像默认只有 root 可读。构建时自动[从源码编译 U-Boot v2026.10](#从源码构建-u-boot)。

默认使用 **4 KiB 分页**的 [Debian 官方内核](https://packages.debian.org/trixie/linux-image-arm64)。元软件包 `linux-image-arm64` 跟随 Debian 更新，实际文件名为 `/boot/vmlinuz-<版本>-arm64`。需要 16 KiB 分页时，运行 `sudo env KERNEL_FLAVOUR=arm64-16k ./build.sh "$PWD/out/r6s-16k.img"`。

输出目录要支持硬链接。脚本使用 `/var/tmp` 作为临时目录，需要能执行程序、创建设备节点、在独立的挂载命名空间中挂载文件系统，以及运行 `chroot`。

| 环境变量 | 用法 |
| --- | --- |
| `SIZE_MIB` | 镜像大小，范围为 3072 至 65536 MiB。构建 8 GiB 镜像可执行 `sudo env SIZE_MIB=8192 ./build.sh "$PWD/out/r6s-8g.img"`。 |
| `KERNEL_FLAVOUR` | `arm64`（默认）或 `arm64-16k`。两种内核均使用 Debian arm64 用户空间。 |
| `LOADER_BIN`、`LOADER_SHA256` | 下文自行构建的可信 R6S 合并引导文件路径和预期 SHA-256。两者需一起提供。 |

### 从源码构建 U-Boot

默认使用上游 [U-Boot v2026.10](https://github.com/u-boot/u-boot/releases/tag/v2026.10)，对应提交 [5508406](https://github.com/u-boot/u-boot/tree/5508406582f6f7120dce0c4b3059819a41788db2)。如需单独生成引导文件，使用普通用户执行以下命令。

```bash
mkdir -p out
./scripts/build-uboot.sh "$PWD/out/u-boot-rockchip.bin"
```

[build-uboot.sh](scripts/build-uboot.sh) 按固定的 SHA-256 校验三份下载文件，使用 [nanopi-r6s-rk3588s_defconfig](https://github.com/u-boot/u-boot/blob/v2026.10/configs/nanopi-r6s-rk3588s_defconfig) 编译 U-Boot，并打包两份预编译固件。脚本检查板级配置和合并文件中的 FIT 镜像，打印校验值后清理临时编译目录。

要复用引导文件，输入可信构建过程打印的校验值。[loader.sh](scripts/loader.sh) 还会核对 U-Boot、DDR 和 BL31 的版本字符串，版本变化后请重新构建。建议先用备用 TF 卡测试，检查串口显示的启动来源。上游默认启动顺序中 eMMC 排在 TF 卡之前。

```bash
read -r -p '请输入 build-uboot.sh 打印的 SHA-256：' digest
sudo env LOADER_BIN="$PWD/out/u-boot-rockchip.bin" LOADER_SHA256="$digest" \
  ./build.sh "$PWD/out/r6s-upstream.img"
```

镜像构建程序会检查校验值及 FIT 中各组件的完整性，从 32 KiB 偏移处写入合并引导文件，打包后再逐字节回读比对。写卡时只使用完整的 `.img`。

### 检查版本与更新

**U-Boot、DDR 初始化固件和 BL31 需要单独更新。** Debian APT 会更新内核和 `firmware-realtek` 等打包固件。升级 `u-boot-tools` 只更新工具，不会改写 eMMC 或 TF 卡上的引导程序。

| 组件 | 默认构建使用的源码或固件 | 去哪里查更新 |
| --- | --- | --- |
| U-Boot | [v2026.10 源码树](https://github.com/u-boot/u-boot/tree/v2026.10) · [脚本下载的源码包](https://codeload.github.com/u-boot/u-boot/tar.gz/refs/tags/v2026.10) | [上游版本标签](https://github.com/u-boot/u-boot/tags)，正式版不带 `-rc` |
| DDR 初始化固件（`ROCKCHIP_TPL`） | [v1.24，2026-06-26 版，下载 .bin](https://raw.githubusercontent.com/rockchip-linux/rkbin/3e288fe814e059dd06833495f845cab04ac20a5c/bin/rk35/rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.24.bin) | 查看 Rockchip [RK3588MINIALL.ini](https://github.com/rockchip-linux/rkbin/blob/master/RKBOOT/RK3588MINIALL.ini) 的 `FlashData` |
| BL31 可信固件（`BL31`） | [v1.56，2026-03-27 版，下载 .elf](https://raw.githubusercontent.com/rockchip-linux/rkbin/3e288fe814e059dd06833495f845cab04ac20a5c/bin/rk35/rk3588_bl31_v1.56.elf) | 查看 Rockchip [RK3588TRUST.ini](https://github.com/rockchip-linux/rkbin/blob/master/RKTRUST/RK3588TRUST.ini) 中 `[BL31_OPTION]` 的 `PATH` |

在 R6S 上执行 `tr '\0' '\n' </proc/device-tree/chosen/u-boot,version` 只会显示本次启动的 U-Boot 版本。DDR 和 BL31 的版本需核对当次构建使用的 [build-uboot.sh](scripts/build-uboot.sh) 或串口启动日志。

两份固件均来自 [Rockchip 官方 rkbin 仓库的固定提交](https://github.com/rockchip-linux/rkbin/tree/3e288fe814e059dd06833495f845cab04ac20a5c/bin/rk35)。检查更新时，先读 [RK3588 更新日志](https://github.com/rockchip-linux/rkbin/blob/master/doc/release/RK3588_CN.md)，再按上表配置中的文件名到 [Rockchip 固件目录](https://github.com/rockchip-linux/rkbin/tree/master/bin/rk35) 核对。

升级任一组件时，在构建脚本中固定选定的版本或提交，核对文件名和 SHA-256，并同步修改相关版本检查。按上节重新构建 `u-boot-rockchip.bin`，先用备用介质验证 R6S 能正常启动。不要把单独的 DDR 或 BL31 文件直接写入启动介质。

## 根文件系统

默认根分区为 Btrfs，使用 `@` 子卷和 `compress=lzo`。独立的 `/boot` 分区保留 ext4。构建脚本使用 Debian 13 的 [mkfs.btrfs](https://manpages.debian.org/trixie/btrfs-progs/mkfs.btrfs.8.en.html) 离线创建子卷并写入文件，保留 SELinux 标签。两种内核均使用 4 KiB 文件系统扇区。

可选的 `6.12.122+deb13-arm64-16k` 内核会提示，使用 16 KiB 内存页读写 4 KiB 扇区的 Btrfs 仍属实验性支持。使用默认的 4 KiB 内核可避开这一组合。

## SELinux

镜像使用 [Debian 默认策略](https://packages.debian.org/trixie/selinux-policy-default)，开机进入强制模式。该策略默认提供 targeted 模式的功能。程序即使没有专用规则，也可能继承受限的进程域。两条启动路径都禁用 AppArmor，并在审计服务启动前将内核审计队列设为 8192。打包前离线设置文件标签，内核钩子更新启动文件时会恢复完整标签。镜像未添加自定义放行规则。

镜像不预装 `apparmor`。Debian 内核推荐安装这个包，[APT 优先级规则](config/no-apparmor.pref)将它排除在软件源升级之外，直接运行 `apt install apparmor` 也没有默认候选版本。为避免内核更新被一并搁置，[APT 配置](config/90r6s-apparmor)仅为 `apt` 命令选用 3.0 版依赖解析器。`apt upgrade` 仍会安装新内核和其他推荐包，`libapparmor1` 不受影响。

与 AlmaLinux 10 Server 核心策略、管理工具、审计服务和 Python 接口对应的包为 `selinux-policy-default`、`policycoreutils`、`selinux-utils`、`auditd` 和 `python3-selinux`。另装 `selinux-basics` 和 `policycoreutils-python-utils` 便于管理。以 root 身份运行 `getenforce`、`sestatus` 查看状态，运行 `ausearch -m AVC,USER_AVC -ts boot` 查看本次启动后的拒绝记录。

## 写入镜像

**写入镜像会清空目标盘。** 写入前先核对型号和容量。

- **TF 卡** — 用写卡工具将 `.img` 写入整张卡，开启写后校验。给 R6S 断电后再插卡。
- **eMMC** — 先从其他介质启动，卸载 eMMC 上的所有分区，再把镜像写入整个 eMMC。校验完成后关机、断电、拔出启动卡。

如果装好 eMMC 后还想保留 TF 启动卡，请为两块盘分别构建镜像。同一份镜像写出的文件系统 UUID 相同，同时接入时，U-Boot 和内核可能会选中不同的盘。

### 首次登录

1. 只接一根网线到可信的局域网，给 R6S 上电。在路由器的 DHCP 租约或已连接设备列表中查找 `nanopi-r6s`，记下它的 IP 地址。三个网口都会通过 DHCP 发送这个主机名。
2. 在终端执行 `ssh root@<设备的IP地址>`，把尖括号和其中的文字换成实际地址。如果路由器提供本地名称解析，也可以直接执行 `ssh root@nanopi-r6s`。
3. 输入初始密码 `changeme`。系统会强制修改密码。如果提示 `Current password:`，再输入一次 `changeme`，然后输入两遍新密码。输入时屏幕不会回显。
4. 改密后如果连接关闭，用新密码重新连接。若在保存前中断，下次登录仍须改密。

**初始密码公开，能连入 SSH 的其他人也能抢先改密。** [SSH 配置](config/10-root.conf) 允许 root 在所有网口使用密码登录，禁止空密码。镜像没有预设防火墙规则。改密前只接入受控网络，不要将 SSH 直接暴露到公网。

请使用启用了[键盘交互认证](https://manpages.debian.org/trixie/openssh-server/sshd_config.5.en.html#KbdInteractiveAuthentication)的客户端，OpenSSH 客户端默认支持。这样 PAM 可以在 SELinux 强制模式下处理密码验证和首次改密。仅启用 SSH `password` 认证方式的客户端无法登录。

构建时用 [`passwd --expire`](https://manpages.debian.org/trixie/passwd/passwd.1.en.html) 将 root 密码标为过期。[开机服务](config/r6s-firstboot.service) 在 SSH 启动前为本机生成缺失的主机密钥，重启会保留已设置的密码和密钥。

PAM 改密时会替换 `/etc/shadow`。[systemd 路径单元](config/r6s-shadow.path) 监测到变化后会触发 [`restorecon`](config/r6s-shadow.service)，恢复当前密码文件应有的 `shadow_t` 标签。每次开机也会执行这项检查。

可选的[调试串口](https://wiki.friendlyelec.com/wiki/index.php/NanoPi_R6S#Configure_parameters_for_serial_port)可用于排查网络问题或核对主机指纹。使用 3.3 V TTL、1500000 波特、8N1、无流控，断电时交叉连接 TX 和 RX，接上 GND，电源脚留空。登录后可运行 `ip -br address` 和 `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`。

### 扩容

根分区不会自动扩容。需要用满整块盘时，在另一台 Linux 设备上卸载两个分区，用 GParted 将备用 GPT 移到磁盘末尾，再扩展第二个分区和其中的 Btrfs 文件系统。保留两个分区的起始位置和文件系统 UUID。

## 网口

[udev](config/70-r6s-net.rules) 按硬件路径命名网口。NetworkManager 统一管理 IPv4 和 IPv6，并[将 DNS 配置交给 systemd-resolved](config/10-r6s-network.conf)。[构建脚本](scripts/configure.sh) 在 `/etc/NetworkManager/system-connections/` 下为每个网口生成一份自动连接配置，连接名与接口名一致。

| 面板标识 | 接口名 | 硬件路径和控制器 | 路由 metric |
| --- | --- | --- | ---: |
| WAN | `wan` | `0003:31:00.0` r8169 | 100 |
| LAN1 | `lan1` | `0004:41:00.0` r8169 | 200 |
| LAN2 | `lan2` | `fe1c0000.ethernet` SoC GMAC | 300 |

三个网口均通过 DHCPv4 获取 IPv4 地址（`ipv4.method auto`）。IPv6 默认使用 [`ipv6.method auto`](https://manpages.debian.org/trixie/network-manager/nm-settings-nmcli.5.en.html#ipv6_setting)，由 NetworkManager 处理路由通告（RA）。当上游通告带有自主配置标志（A）的 /64 前缀时，NetworkManager 通过 SLAAC 和 EUI-64 接口标识生成地址。上游设置受管标志（M）时，NetworkManager 会通过 DHCPv6 请求地址。

未接网线的接口不会拖慢启动。上表中的 metric 同时适用于 IPv4 和 IPv6。其他条件相同时，系统优先使用 metric 较小的路由。默认不开启网桥、转发、NAT 或 DHCP 服务端。

镜像预装提供 `nft` 命令的 `nftables` 包。`nftables.service` 默认不开机启动，`/etc/nftables.conf` 为空。新镜像启动后执行 `nft list ruleset` 应无输出。

```bash
nmcli device status
nmcli -f NAME,DEVICE connection show --active
nmcli -f ipv4.method,ipv4.route-metric,ipv6.method,ipv6.route-metric connection show wan
ip -4 route
ip -6 route
ip -6 address show scope global
resolvectl status
```

## USB 3.0

Debian 6.12.122 随内核提供的设备树禁用了下方的 USB 3.0 Type-A 接口。[启动钩子](scripts/zz-r6s-boot) 根据 [Linux 上游提交 0cc356c](https://github.com/torvalds/linux/commit/0cc356ce96d92155d98570f08e1229c509d2263c) 应用 [R6S 设备树补丁](config/r6s-usb3.dtso)，启用 `fc000000` 主控制器、配套的 USB 2.0 和 SuperSpeed 物理层（PHY），并关联 5 V 供电。另一路 `fcd00000` 控制器保持原状。

构建镜像、安装或卸载内核时，钩子仅对符合上述布局且未启用该接口的 Debian 6.12 设备树合入补丁。两条启动路径都读取生成的 `/boot/r6s.dtb`。`/usr/lib` 下的内核包原文件保持不变。内核已原生启用该接口时，钩子直接复制原设备树。

把支持 SuperSpeed 的 U 盘插入下方接口，检查实际加载的设备树和协商速率。前两项应为 `okay`、`host`，设备速率应为 `5000` Mbit/s。USB 2.0 设备的协商速率最高为 `480` Mbit/s。

```bash
for prop in status dr_mode; do tr '\0' '\n' <"/proc/device-tree/usb@fc000000/$prop"; done
grep -H . /sys/bus/usb/devices/*-*/speed
lsblk -o NAME,TRAN,SIZE,MODEL
```

## CPU 调频

镜像预装 `linux-cpupower`，默认启用 [cpupower-performance.service](config/cpupower-performance.service)。每次开机时，服务执行一次 `cpupower frequency-set -g performance`。执行成功后，服务状态显示为 `active (exited)`。

```bash
systemctl status cpupower-performance.service
cpupower frequency-info
grep . /sys/devices/system/cpu/cpufreq/policy*/scaling_governor
```

如果希望下次开机时沿用内核默认的调频策略，运行 `systemctl disable cpupower-performance.service`。这条命令不会改变当前的调频策略。

## zram

[systemd-zram-generator](https://manpages.debian.org/trixie/systemd-zram-generator/zram-generator.conf.5.en.html) 在开机时创建 `/dev/zram0`。[逻辑容量和内存占用上限](config/zram-generator.conf) 均为系统可见内存的一半。8 GB 版本通常显示约 3.9 GiB 的 swap。内存按需分配，不使用磁盘 swap 或写回设备。

压缩算法为 LZ4，swap 优先级为 5。`sysctl` 沿用 Debian 默认配置，包括 `vm.page-cluster` 和 `vm.swappiness`。

前三条命令分别显示预期容量、实际容量和[内存上限](https://docs.kernel.org/admin-guide/blockdev/zram.html)，单位为 MiB。[生成器 1.2.1](https://github.com/systemd/zram-generator/blob/v1.2.1/src/config.rs) 先将总内存换算成整数 MiB，再除以二。

```bash
awk '/^MemTotal:/ {print int($2/1024)/2, "MiB"}' /proc/meminfo
awk '{print $1/1048576, "MiB"}' /sys/block/zram0/disksize
awk '{print $4/1048576, "MiB"}' /sys/block/zram0/mm_stat
zramctl
swapon --show
sysctl vm.page-cluster
```

## U-Boot 和分区

[mmdebstrap](scripts/bootstrap.sh) 安装 Debian `minbase`、Debian arm64 内核、Realtek 固件、OpenSSH 和命令行工具。系统使用 Debian 官方软件源和安全更新源。

使用 [Rockchip 合并镜像](https://docs.u-boot.org/en/v2026.10/board/rockchip/rockchip.html) `u-boot-rockchip.bin`。[友善派编译脚本](https://wiki.friendlyelec.com/wiki/index.php/NanoPi_R6S#Download_scripts_and_image_files)生成的分离文件布局不同。

| 起始偏移 | 内容 |
| ---: | --- |
| 32 KiB | U-Boot，从第 64 个扇区开始，每扇区 512 字节 |
| 16 MiB | 512 MiB ext4，挂载到 `/boot` |
| 528 MiB | Btrfs 子卷 `@`，挂载到 `/`，启用 LZO 压缩，镜像末尾留出 1 MiB 存放备用 GPT |

U-Boot 默认读取 [extlinux.conf](https://docs.u-boot.org/en/v2025.10/develop/bootstd/extlinux.html)，备用启动脚本为 [boot.scr](config/boot.cmd.in)。安装和卸载内核时，[两个钩子](scripts/zz-r6s-boot) 都按 Debian 的 `/vmlinuz` 链接选择内核，支持 `-arm64` 和 `-arm64-16k` 两种后缀，并同步更新配套的内核、初始内存盘和 `/boot/r6s.dtb`。升级前用 `df -h /boot` 检查剩余空间。脚本报错时先修复再重启。启动后运行 `uname -r` 和 `getconf PAGESIZE`，默认页大小应为 4096 字节，`arm64-16k` 内核应为 16384 字节。

用 `findmnt` 查看 `/` 和 `/boot` 分别挂载在哪个设备上。

```bash
findmnt -no SOURCE,FSTYPE,FSROOT,OPTIONS /
findmnt -no SOURCE,FSTYPE /boot
btrfs subvolume show /
```

## 测试

构建时会自动检查[根文件系统](tests/check.py)、[主机密钥生成和密码保留](tests/firstboot.py)和[镜像文件](scripts/pack.sh)。还可以单独运行 `python3 tests/properties.py`，检查分区布局、zram 容量取整和首次设置中断后的处理。

写卡前可以用普通用户运行 [boot_vm.py](tests/boot_vm.py)。QEMU 会用不同的内存大小启动同一份临时镜像两次，测试串口登录、SSH 密码认证、主机密钥是否保留，以及 zram 容量是否随内存变化。

```bash
sudo apt-get install --no-install-recommends qemu-system-arm openssh-client iproute2 python3-pexpect cpio
sudo chown "$(id -u):$(id -g)" out/r6s-trixie.img
chmod 600 out/r6s-trixie.img
PATH="/usr/sbin:$PATH" python3 tests/boot_vm.py out/r6s-trixie.img
```

要实测首次 SSH 登录，在新的网络命名空间内运行以下命令。测试只在隔离的回环接口上转发 2222 端口，验证强制改密和中断重试。脚本还会检查三个网口实际启用的 NetworkManager 连接、DHCPv4 报文中的主机名、DNS、SLAAC 和路由优先级，再断开并重新连接 `wan`，验证 IPv4 和 IPv6 路由能否切换并恢复。主机需要支持用户命名空间。

```bash
PATH="/usr/sbin:$PATH" unshare -Urn python3 tests/boot_vm.py --network out/r6s-trixie.img
```

QEMU 直接启动内核。网络测试仅在初始内存盘的临时副本中加入虚拟网卡命名规则。测试会验证两个钩子能否重新生成预期的设备树，并通过模拟的 xHCI 控制器读取虚拟 SuperSpeed 存储设备。U-Boot 启动、物理网口对应关系、有状态 DHCPv6 和 USB 3.0 接口供电及速率还需要在板子上测试。

## 许可证

本仓库的脚本、配置、测试和文档采用 [MIT 许可证](LICENSE)。U-Boot、固件、Linux 内核和 Debian 软件包各自遵循原有许可证。
