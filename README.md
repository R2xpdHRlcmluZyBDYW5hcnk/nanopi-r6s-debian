# NanoPi R6S · Debian 13 arm64

为 FriendlyElec NanoPi R6S（RK3588S）构建无桌面的 Debian 13 Trixie 原始磁盘镜像。输出适用于 TF 卡或 eMMC 整盘。仓库只保存源码、配置和测试。

默认用 Netplan 管理三个网口，均启用 DHCPv4、DHCPv6 和 IPv6 SLAAC。唯一的交换空间是按系统可见内存 50% 生成的 zram。

**首次启动需要调试串口。** 系统只提供 root 管理账户，出厂状态锁定，无默认密码、SSH 主机密钥或已授权公钥。首次在串口设置密码后，设备自己生成 SSH 主机密钥，启用 root 密码登录。请在可信网络上完成初始化。

## 1. 构建

建议使用独立的 Debian 13 arm64 或 amd64 Linux 构建环境，预留 10 GiB 可用空间。构建要访问 Debian 和 Armbian 软件源。临时目录位于 `/var/tmp`，需要可执行文件、设备节点、挂载命名空间和 chroot 支持。输出目录需支持硬链接。WSL2 建议在发行版的 Linux 文件系统中执行，不要把临时目录放到 Windows 盘。

```bash
sudo apt-get update
sudo apt-get install --no-install-recommends \
  git ca-certificates curl mmdebstrap debian-archive-keyring arch-test \
  systemd util-linux fdisk e2fsprogs u-boot-tools device-tree-compiler \
  binutils python3 python3-yaml
```

amd64 主机还需要能在 chroot 内透明执行 arm64 程序。原生 arm64 主机可跳过此步骤。

```bash
sudo apt-get install --no-install-recommends qemu-user qemu-user-binfmt
arch-test arm64
```

应看到 `arm64: ok`。若 WSL2 已安装 qemu 但还没注册处理器，确认 `/proc/sys/fs/binfmt_misc/status` 为 `enabled`，使用 Debian 提供的注册文件。

```bash
if ! test -e /proc/sys/fs/binfmt_misc/qemu-aarch64; then
    sudo sh -c 'cat /usr/lib/binfmt.d/qemu-aarch64.conf > /proc/sys/fs/binfmt_misc/register'
fi
arch-test arm64
```

在仓库根目录执行以下命令。目标必须是不存在的普通文件路径，构建脚本不会写入物理磁盘。

```bash
mkdir -p out
sudo ./build.sh "$PWD/out/r6s-trixie.img"
```

默认大小为 4096 MiB。可用 `sudo env SIZE_MIB=8192 ./build.sh "$PWD/out/r6s-8g.img"` 指定其他容量，允许范围为 3072 至 65536 MiB。构建成功后输出 SHA-256。镜像默认只允许构建用户 root 读取。软件包随 Trixie 安全更新变化，每次构建也会生成独立的磁盘与文件系统标识。

如果默认镜像站暂时不可达，可自行保存 [loader.sh 中指定的引导包](scripts/loader.sh)，再用 `sudo env LOADER_DEB=/绝对路径/引导包.deb ./build.sh "$PWD/out/r6s-local.img"`。脚本始终校验软件包和引导二进制文件的 SHA-256。不同版本不能通过此检查。

## 2. 写入与首次启动

1. 将生成的 `.img` 用支持原始磁盘镜像的写卡工具写入整张 TF 卡，并开启写后校验。写入会覆盖目标盘的分区表和数据，先按设备类型、容量、型号确认目标。不要把文件复制到卡上已有分区。
2. R6S 断电后插入卡。使用支持 1500000 波特率的 **3.3 V TTL** 转接器接调试串口，交叉连接 TX、RX，连接 GND，不接转接器的电源脚。终端设为 **1500000、8N1、无流控**。接好网线后给板子上电。引脚图和参数见 [FriendlyElec R6S 手册](https://wiki.friendlyelec.com/wiki/index.php/NanoPi_R6S#Configure_parameters_for_serial_port)。
3. 看到 `Set the root password to enable SSH` 后按提示输入两遍密码，输入过程不回显。中途断电时，下次启动会重新要求完成设密。首次设置完成后可在串口用 root 登录。
4. 用 `ip -br address` 或上游 DHCP 租约表查看 IP。可在串口用 `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` 核对首次连接时的服务器指纹，然后执行 `ssh root@分配到的IP`。

若写入 eMMC，请先用独立系统启动并确认 eMMC 的所有分区均未挂载。可通过读卡器或官方手册中的 USB 存储方式把 eMMC 作为目标盘。请按实际设备枚举操作，避免按固定盘符选择。完成校验后关机、断电、取出启动卡，再上电。原机引导程序的启动顺序可能影响从哪块介质启动。

镜像不自动扩容。写入更大介质后，可以用另一台 Linux 设备在目标分区均卸载的前提下，用 GParted 修复备用 GPT 位置并把第二个 ext4 分区扩展到剩余空间。不要更改第一个分区的起点、根分区起点或文件系统 UUID。**同一个镜像写出的两块盘具有相同 UUID，不要同时接入同一台 R6S 启动。** 需要两块独立启动盘时分别构建。

## 3. 三个网口

使用 [udev 拓扑命名](config/70-r6s-net.rules) 和 [Netplan 配置](config/10-r6s.yaml)。系统接口名与实机一致，均为小写。三个口均作为独立客户端，不预设静态 IP、MAC、网桥、NAT、转发或 DHCP 服务端。没有接网线的接口不会阻塞其他口启动。

| 面板标识 | Linux 接口名 | 板载控制器路径 | 自动配置 | DHCP 路由 metric |
| --- | --- | --- | --- | ---: |
| WAN | `wan` | `0003:31:00.0` · r8169 | DHCPv4、DHCPv6、SLAAC | 100 |
| LAN1 | `lan1` | `0004:41:00.0` · r8169 | DHCPv4、DHCPv6、SLAAC | 200 |
| LAN2 | `lan2` | `fe1c0000.ethernet` · SoC GMAC | DHCPv4、DHCPv6、SLAAC | 300 |

Netplan 使用 systemd-networkd，DNS 由 systemd-resolved 管理。多个口收到同等前缀的 DHCP 路由时优先使用较小的 metric。IPv6 的地址与默认路由还取决于上游路由通告（RA）。新版本内核若改变 PCI 域号或总线号，构建检查会报错，需要先核对设备树和实机路径。

**三个口默认都支持 IPv6 无状态地址自动配置（SLAAC）。** `accept-ra: true` 让 networkd 接受上游 RA。上游发布允许自主配置的 /64 前缀（A 标志）时，即使没有 DHCPv6 地址租约，接口也能生成 IPv6 地址。`dhcp6: true` 同时保留 DHCPv6 客户端。networkd 在用户空间处理通告，不能仅凭内核 `accept_ra` 的读数判定是否生效。可参考 [Netplan 的 DHCPv6 与 RA 选项](https://netplan.readthedocs.io/en/latest/netplan-yaml/) 以及 [networkd 的 UseAutonomousPrefix](https://www.freedesktop.org/software/systemd/man/latest/systemd.network.html#UseAutonomousPrefix=)。

```bash
networkctl status wan lan1 lan2
netplan get
ip route
ip -6 route
ip -6 address show scope global
resolvectl status
findmnt -no SOURCE /
findmnt -no SOURCE /boot
```

## 4. 安装内容与登录策略

- [mmdebstrap](scripts/bootstrap.sh) 使用 Debian 官方签名软件源和 `minbase`，加入 Debian `linux-image-arm64`、initramfs、Realtek 固件、systemd、Netplan、OpenSSH 及基本命令行工具。保留 Debian 安全更新源。仅安装无桌面基础系统、所列软件及其依赖，不移植现有设备的应用、配置或凭据。
- [首次设置服务](config/r6s-firstboot.service) 独占 `ttyS2` 执行 [本地设密程序](scripts/r6s-firstboot)。SSH 服务要求首次设置成功并存在 `/var/lib/r6s/password-set`，禁用 SSH socket 提前激活。不会给用户生成客户端密钥。
- [SSH 配置](config/10-root.conf) 显式启用 `PermitRootLogin yes` 和 `PasswordAuthentication yes`，禁止空密码。Debian 原先的 [OpenSSH 默认值](https://manpages.debian.org/trixie/openssh-server/sshd_config.5.en.html#PermitRootLogin) 限制 root 使用密码。镜像允许在所有已联网接口上进行登录，未预设防火墙。不要直接把 SSH 暴露到公网。
- 本仓库没有通过 SSH 或网络抢先注册首个管理员的功能。无可用串口时应先准备合适的串口转接器。

## 5. zram 交换空间

参照 [Armbian 的 zram 脚本](https://github.com/armbian/build/blob/main/packages/bsp/common/usr/lib/armbian/armbian-zram-config)，用 Debian 的 [systemd-zram-generator](https://manpages.debian.org/trixie/systemd-zram-generator/zram-generator.conf.5.en.html) 在每次启动时生成一个 `/dev/zram0`。详见 [设备配置](config/zram-generator.conf) 和 [交换页预读设置](config/90-r6s-zram.conf)。

- 逻辑容量和压缩数据占用内存的上限均为 `ram / 2`。[生成器 1.2.1](https://github.com/systemd/zram-generator/blob/v1.2.1/src/config.rs) 先将 `/proc/meminfo` 的 `MemTotal` 换算为整数 MiB，再除以二，因此结果可以包含 0.5 MiB。8 GB 板子上通常显示约 3.9 GiB。内存按需使用。镜像文件的大小不影响此值。
- 使用 LZ4 压缩，swap 优先级为 5，`vm.page-cluster = 0`。Debian 13 的目标内核支持 LZ4，未启用 Armbian 脚本优先选择的 LZO 系列 zram 后端。保留 Debian 的默认 `vm.swappiness`。
- 不创建 swap 文件、磁盘交换分区或 zram 写回设备。日志和 `/tmp` 沿用 Debian 设置。

启动后可对比计算值和实际值。`mm_stat` 第四列为内存上限，单位为字节。见 [Linux zram 文档](https://docs.kernel.org/admin-guide/blockdev/zram.html)。

```bash
awk '/^MemTotal:/ {print int($2/1024)/2, "MiB"}' /proc/meminfo
awk '{print $1/1048576, "MiB"}' /sys/block/zram0/disksize
awk '{print $4/1048576, "MiB"}' /sys/block/zram0/mm_stat
zramctl
swapon --show
sysctl vm.page-cluster
```

## 6. 启动链与维护

友善派的 [下载与编译脚本说明](https://wiki.friendlyelec.com/wiki/index.php/NanoPi_R6S#Download_scripts_and_image_files) 指向 `sd-fuse_rk3588`，其 [uboot-rockchip](https://github.com/friendlyarm/uboot-rockchip/tree/nanopi6-v2017.09) 属于厂商的分段引导流程。这里使用已在 R6S 上核对过的合并式 U-Boot 2025.10，来自 Armbian 的 `linux-u-boot-nanopi-r6s-vendor` 26.8.3。只提取 `u-boot-rockchip.bin`，不安装该包，不将第三方仓库加入目标系统。厂商的 `uboot.img` 或 `idbloader.img` 不能直接替代这个文件。另见 [U-Boot Rockchip 板卡文档](https://docs.u-boot.org/en/v2025.10/board/rockchip/rockchip.html)。

| 区域 | 起点 | 内容 |
| --- | ---: | --- |
| GPT 与引导预留区 | 0 | U-Boot 从第 64 个 512 B 扇区，即偏移 32768 B 开始 |
| 第一个分区 | 16 MiB | 512 MiB ext4，挂载到 `/boot` |
| 第二个分区 | 528 MiB | ext4 根目录，末尾留 1 MiB 容纳备用 GPT |

默认入口为 [extlinux](https://docs.u-boot.org/en/v2025.10/develop/bootstd/extlinux.html)，兼容入口为 [boot.scr](config/boot.cmd.in)。二者使用同一根分区 UUID。Debian 安装或删除内核时，[内核钩子](scripts/zz-r6s-boot) 会检查挂载位置、读取 `/vmlinuz` 当前指向的版本、同步配套的 `rk3588s-nanopi-r6s.dtb` 并刷新启动入口。升级前请检查 `df -h /boot`，出现钩子报错时应修复后再重启。

## 7. 验证和边界

可先在仓库根目录执行 `python3 tests/properties.py`。它穷举所有支持的镜像容量，证明布局模型中的 GPT、引导文件和两分区互不重叠。对以 KiB 表示的 `MemTotal` 除以 2048 的全部余数验证两个 zram 参数的取整误差小于 512 KiB。

同一脚本还枚举首次设密、失败、断电、重启的可达状态。前提是未改动默认服务和串口流程，密码与密钥操作能报告成功或失败，文件系统遵守同步写入保证。在这些条件下，SSH 可用时密码和主机密钥必须已就绪，每种中断状态都有完成初始化的路径。模型不涵盖存储介质损坏或硬件违反写入保证的情况。

构建过程自动执行以下检查，任一步失败均不发布目标文件。

- [目标系统检查](tests/check.py) 检查三口映射、DHCP、SLAAC、zram、Debian 软件包、SSH 初始状态、服务依赖、设备树、内核、启动脚本 CRC 和 U-Boot 装载内存区间。另在隔离环境中运行 `netplan generate`、`sshd -T` 和 systemd 单元校验。
- [首次启动测试](tests/firstboot.py) 在一次性副本中用伪终端驱动实际 ARM64 的 `passwd` 与 `ssh-keygen`，检查中断、重新设密、主机密钥生成和重复运行。临时密码与密钥不写入镜像。
- [打包检查](scripts/pack.sh) 对两个 ext4 文件系统运行只读检查，验证 GPT，逐对检查区间不重叠，并从最终文件逐字节比对引导、启动分区与根分区。

### 可选的两次开机测试

用 [boot_vm.py](tests/boot_vm.py) 可以在写卡前验证首次开机与第二次开机。只对自己构建的可信镜像执行此操作。先把输出文件的所有权转给当前用户，再用普通用户运行 QEMU。

```bash
sudo apt-get install --no-install-recommends qemu-system-arm
sudo chown "$(id -u):$(id -g)" out/r6s-trixie.img
chmod 600 out/r6s-trixie.img
PATH="/usr/sbin:$PATH" python3 tests/boot_vm.py out/r6s-trixie.img
```

测试脚本在临时目录复制镜像，使用 ARM64 `virt`、三条模拟串口和镜像内的 Debian 内核启动两次。默认不添加网卡，SSH 密码认证只走虚拟机内部回环地址。两次启动都要能在串口和 SSH 上用 root 登录，SSH 主机密钥必须一致。两次分配不同的虚拟机内存，验证 zram 容量和内存上限随之变化，并检查算法、优先级和磁盘写回状态。测试不会给原镜像设置密码。

如需验证三口自动获取地址，可在允许用户命名空间的 Linux 上执行下面的命令。测试在独立网络命名空间内模拟三个上游，将虚拟机内的网卡分别命名为 `wan`、`lan1` 和 `lan2`，检查 DHCPv4 租约、SLAAC 地址及 IPv4 和 IPv6 默认路由优先级。此项不验证实际插口对应关系或有状态 DHCPv6 地址分配。

```bash
PATH="/usr/sbin:$PATH" unshare -Urn python3 tests/boot_vm.py --network out/r6s-trixie.img
```

实机依据为同款板子的 Debian 13 arm64 内核、板级 U-Boot 和网口拓扑。此通用模板使用独立的 ext4 根分区和全新首次设密流程。模拟环境不能代替硬件测试。上板验收时应分别确认串口设密、DHCP 分配、SSH 首次登录、第二次开机密钥不变，并在 TF 和 eMMC 上分别核对实际根分区。

## 8. 许可证

本仓库原创脚本、配置、测试和文档采用 [MIT 许可证](LICENSE)。构建时下载的 U-Boot、固件、Linux 内核和 Debian 软件包分别适用各自的许可证。分发构建产物前，请核对所含组件的许可要求。
