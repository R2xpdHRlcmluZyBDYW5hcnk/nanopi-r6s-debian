# NanoPi R6S Debian 13 arm64

[English](README.md)

为 NanoPi R6S（RK3588S）构建无桌面的 Debian 13（Trixie）镜像，可写入 TF 卡或 eMMC。

**首次开机需要 3.3 V TTL 串口转接器。** 先在串口设置 root 密码，之后就可以通过 SSH 登录。

## 构建镜像

在 arm64 或 amd64 的 Debian 13 上构建。预留至少 10 GiB 磁盘空间，并确保能访问 Debian 和 Armbian 软件源。

```bash
sudo apt-get update
sudo apt-get install --no-install-recommends \
  git ca-certificates curl mmdebstrap debian-archive-keyring arch-test \
  systemd util-linux fdisk e2fsprogs u-boot-tools device-tree-compiler \
  binutils python3 python3-yaml
```

在 amd64 上还要安装 QEMU，才能在 chroot 中运行 arm64 程序。安装后运行 `arch-test`，应显示 `arm64: ok`。

```bash
sudo apt-get install --no-install-recommends qemu-user qemu-user-binfmt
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

默认生成 4 GiB 的镜像并输出 SHA-256 校验值。脚本不会覆盖已有文件，生成的镜像默认只有 root 可读。

输出目录要支持硬链接。脚本使用 `/var/tmp` 作为临时目录，需要能执行程序、创建设备节点、在独立的挂载命名空间中挂载文件系统，以及运行 `chroot`。

| 环境变量 | 用法 |
| --- | --- |
| `SIZE_MIB` | 镜像大小，范围为 3072 至 65536 MiB。构建 8 GiB 镜像可执行 `sudo env SIZE_MIB=8192 ./build.sh "$PWD/out/r6s-8g.img"`。 |
| `LOADER_DEB` | 本地 U-Boot 软件包路径。版本见 [loader.sh](scripts/loader.sh)，脚本会校验软件包和解包后引导文件的 SHA-256。 |

## 写入镜像

**写入镜像会清空目标盘。** 写入前先核对型号和容量。

- **TF 卡** — 用写卡工具将 `.img` 写入整张卡，开启写后校验。给 R6S 断电后再插卡。
- **eMMC** — 先从其他介质启动，卸载 eMMC 上的所有分区，再把镜像写入整个 eMMC。校验完成后关机、断电、拔出启动卡。

如果装好 eMMC 后还想保留 TF 启动卡，请为两块盘分别构建镜像。同一份镜像写出的文件系统 UUID 相同，同时接入时，U-Boot 和内核可能会选中不同的盘。

### 首次登录

1. 断电接好[调试串口](https://wiki.friendlyelec.com/wiki/index.php/NanoPi_R6S#Configure_parameters_for_serial_port)。TX 和 RX 交叉连接，接上 GND，转接器的电源脚留空。使用 **3.3 V TTL，1500000 波特，8N1，无流控**。
2. 接入可信网络，给 R6S 上电。看到 `Set the root password to enable SSH` 后输入两遍密码，输入时屏幕不回显。
3. 在串口用 `root` 登录，运行 `ip -br address` 查看地址，也可以在上游 DHCP 服务器上查租约。
4. 使用 `ssh root@<ip-address>` 连接。首次连接时，可在串口执行 `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` 核对主机指纹。

镜像里的 root 账户初始锁定，不预置 SSH 密钥。[首次启动服务](config/r6s-firstboot.service) 在 `ttyS2` 上运行。设置密码后，[脚本](scripts/r6s-firstboot) 生成 SSH 主机密钥并写入 `/var/lib/r6s/password-set`。如果在写入该文件之前中断，下次开机会再次提示设置密码。

[SSH 配置](config/10-root.conf) 覆盖了 [Debian 对 root 登录的默认限制](https://manpages.debian.org/trixie/openssh-server/sshd_config.5.en.html#PermitRootLogin)，允许 root 在所有网口使用密码登录，禁止空密码。镜像没有预设防火墙规则，**不要将 SSH 直接暴露到公网**。

### 扩容

根分区不会自动扩容。需要用满整块盘时，在另一台 Linux 设备上卸载两个分区，用 GParted 将备用 GPT 移到磁盘末尾，再扩展第二个 ext4 分区。保留两个分区的起始位置和文件系统 UUID。

## 网口

[udev](config/70-r6s-net.rules) 按硬件路径命名网口。[Netplan](config/10-r6s.yaml) 使用 systemd-networkd 管理网络，DNS 由 systemd-resolved 处理。

| 面板标识 | 接口名 | 硬件路径和控制器 | 路由 metric |
| --- | --- | --- | ---: |
| WAN | `wan` | `0003:31:00.0` r8169 | 100 |
| LAN1 | `lan1` | `0004:41:00.0` r8169 | 200 |
| LAN2 | `lan2` | `fe1c0000.ethernet` SoC GMAC | 300 |

每个网口都独立运行 DHCPv4 和 DHCPv6 客户端，并接收 IPv6 路由通告。未接网线的接口不会拖慢启动。其他条件相同时，系统优先使用 metric 较小的路由。默认不开启网桥、转发、NAT 或 DHCP 服务端。

SLAAC 需要上游路由器通告带有自主配置标志（A）的 /64 前缀。[Netplan](https://netplan.readthedocs.io/en/latest/netplan-yaml/) 已设置 `accept-ra: true`，即使没有 DHCPv6 租约，[networkd](https://www.freedesktop.org/software/systemd/man/latest/systemd.network.html#UseAutonomousPrefix=) 也能根据通告生成 IPv6 地址。

```bash
networkctl status wan lan1 lan2
netplan get
ip route
ip -6 route
ip -6 address show scope global
resolvectl status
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

[systemd-zram-generator](https://manpages.debian.org/trixie/systemd-zram-generator/zram-generator.conf.5.en.html) 在开机时创建 `/dev/zram0`。[逻辑容量和内存占用上限](config/zram-generator.conf) 沿用 [Armbian 的默认比例](https://github.com/armbian/build/blob/main/packages/bsp/common/usr/lib/armbian/armbian-zram-config)，均为系统可见内存的一半。8 GB 版本通常显示约 3.9 GiB 的 swap。内存按需分配，不使用磁盘 swap 或写回设备。

压缩算法为 LZ4，swap 优先级为 5，[`vm.page-cluster = 0`](config/90-r6s-zram.conf)。`vm.swappiness` 沿用 Debian 默认值。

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

构建脚本从 Armbian 的 `linux-u-boot-nanopi-r6s-vendor` 26.8.3 软件包中提取 `u-boot-rockchip.bin`（U-Boot 2025.10）。[友善派编译脚本](https://wiki.friendlyelec.com/wiki/index.php/NanoPi_R6S#Download_scripts_and_image_files)和 [U-Boot 源码](https://github.com/friendlyarm/uboot-rockchip/tree/nanopi6-v2017.09)生成的 `idbloader.img`、`uboot.img` 是分开的，不能直接替换这个 [Rockchip 合并镜像](https://docs.u-boot.org/en/v2025.10/board/rockchip/rockchip.html)。

| 起始偏移 | 内容 |
| ---: | --- |
| 32 KiB | U-Boot，从第 64 个扇区开始，每扇区 512 字节 |
| 16 MiB | 512 MiB ext4，挂载到 `/boot` |
| 528 MiB | ext4，挂载到 `/`，镜像末尾留出 1 MiB 存放备用 GPT |

U-Boot 默认读取 [extlinux.conf](https://docs.u-boot.org/en/v2025.10/develop/bootstd/extlinux.html)，备用启动脚本为 [boot.scr](config/boot.cmd.in)。安装或删除内核时，[zz-r6s-boot](scripts/zz-r6s-boot) 会更新启动文件并复制对应的 `rk3588s-nanopi-r6s.dtb`。升级前用 `df -h /boot` 检查剩余空间。脚本报错时先修复再重启。

用 `findmnt` 查看 `/` 和 `/boot` 分别挂载在哪个设备上。

```bash
findmnt -no SOURCE /
findmnt -no SOURCE /boot
```

## 测试

构建时会自动检查[根文件系统](tests/check.py)、[首次设置密码](tests/firstboot.py)和[镜像文件](scripts/pack.sh)。还可以单独运行 `python3 tests/properties.py`，检查分区布局、zram 容量取整和首次设置中断后的处理。

写卡前可以用普通用户运行 [boot_vm.py](tests/boot_vm.py)。QEMU 会用不同的内存大小启动同一份临时镜像两次，测试串口登录、SSH 密码认证、主机密钥是否保留，以及 zram 容量是否随内存变化。

```bash
sudo apt-get install --no-install-recommends qemu-system-arm
sudo chown "$(id -u):$(id -g)" out/r6s-trixie.img
chmod 600 out/r6s-trixie.img
PATH="/usr/sbin:$PATH" python3 tests/boot_vm.py out/r6s-trixie.img
```

要测试三个虚拟网口的 DHCPv4、SLAAC 和默认路由，在独立的网络命名空间内运行下面的命令。主机需要支持用户命名空间。

```bash
PATH="/usr/sbin:$PATH" unshare -Urn python3 tests/boot_vm.py --network out/r6s-trixie.img
```

QEMU 直接启动内核，测试脚本在虚拟机里给网口命名。U-Boot 启动、物理网口对应关系和有状态 DHCPv6 地址分配还需要在板子上测试。

## 许可证

本仓库的脚本、配置、测试和文档采用 [MIT 许可证](LICENSE)。U-Boot、固件、Linux 内核和 Debian 软件包各自遵循原有许可证。
