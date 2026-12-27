# MV200 / Linux 6.12 构建

工作区的 `Makefile`、`configs/`、`scripts/build.py` 管理全部系统的构建。
SDK 生产公共平台包和镜像工具；各系统仓库提供应用与 rootfs 适配。
仓库路径与提交由 `workspace.lock.json` 登记，目录说明见 [工作区入口](../README.md)。

## 命令

在工作区根目录执行：

```sh
make menuconfig
make plan SYSTEMS="debian hisielec emuelec" OUTPUTS="partitions disk"
make all SYSTEMS="debian hisielec emuelec" OUTPUTS="partitions disk" JOBS=4
make debian emuelec JOBS=4
make sdlpal revc nfs3 REUSE_SDK=1 JOBS=4  # 独立游戏包，可选，不进入 emuelec 镜像
```

`make menuconfig` 写入工作区的 `build.config`。无交互终端时使用 `make defconfig`；
新增配置项后可用 `make oldconfig`。本地覆盖写入 `build.config.mk`，示例在
`configs/build.config.mk.example`。优先级为命令行变量、覆盖文件、菜单配置。
生成的本地配置不入 Git。

`make plan` 只预览，不能与真实构建目标混用。多个构建目标的共同依赖只执行一次。
SDK 和三个系统的 `build.sh` 保留兼容转发，例如：

```sh
bash build.sh all --plan
bash build.sh hisielec -j 4 --reuse-sdk --reuse-kodi
```

`--reuse-sdk` 校验已有公共平台包；`--reuse-kodi` 跳过 Kodi 主程序编译，仍打包、
检查应用及插件；`--reuse-emuelec` 跳过应用编译，仍组装并审计 rootfs。
修改应用源码后应去掉对应复用选项。`REBUILD_BASE=1` 强制重新制作基础系统。
只有 Debian 软件包基础系统的制作/扩展需要 root，调度器为该步骤调用 sudo。

## 依赖关系

```mermaid
flowchart TD
  SDK[SDK 公共平台] --> Debian[Debian 镜像]
  Base[Debian 软件包基础系统] --> Debian
  Base --> HBase[追加 HisiELEC 软件包]
  SDK --> HBase
  SDK --> Kodi[Kodi 应用]
  HBase --> Hisi[HisiELEC 镜像]
  Kodi --> Hisi
  SDK --> Runtime[公共 SDL2 / ALSA]
  Runtime --> PAL[SDLPAL 可选独立包]
  Runtime --> VC[reVC 可选独立包]
  Runtime --> NFS[NFS3 可选独立包]
  SDK --> Emu[EmuELEC 镜像]
```

HisiELEC 扩展软件包基础系统，不依赖完整 Debian 成品镜像。公共运行库输出在
`staging/runtime/`，三个游戏的独立安装包输出在 `staging/ports/`，由各自仓库构建
并单独部署到设备；它们不属于 `emuelec` 镜像依赖。EmuELEC 只提供公共 Ports
dispatcher、前端菜单扫描规则与会话管理。

## 镜像输出

每个系统输出到 `artifacts/images/<system>/`：

| 选择 | 内容 |
| --- | --- |
| `OUTPUTS=partitions` | `partitions/`，eMMC 分区刷机包、XML 与校验文件 |
| `OUTPUTS=disk` | `<system>-mv200.img`，USB 和 TF 共用的整盘镜像 |
| `OUTPUTS=rootfs` | raw ext4 根文件系统 |

默认同时生成 `partitions disk`。启动分区卷标为 `HISTBBOOT`，系统分区为 `SYSTEM`。
`manifest.json` 和 `SHA256SUMS` 记录实际版本、容量及文件身份；离线校验不代替上板验收。
平台唯一输出为 SDK 的 `out/hi3798mv200_6.12/platform/bookworm/kernel-candidate/`，
所有系统使用同一日期版本的内核、模块、固件、bootloader 与启动参数。

Debian / HisiELEC 根文件系统按实际内容估算：12% + 48 MiB 余量，向上取
16 MiB 整数倍，下限 512 MiB。EmuELEC 初始根文件系统为 768 MiB，保留原有
主题资源和至少 64 MiB 空闲。整盘镜像的 FAT32 引导分区默认为 64 MiB。
首次启动由公共 `histb-resize-root` 扩展根分区和文件系统到介质剩余容量；该公共启动
核心同时负责在内部系统启动时恢复默认 bootargs，使一次性的系统切换不会影响后续启动。

分区包的 `partitions/` 除 `fastboot.bin`、`hi_kernel.bin`、`bootargs.bin` 和
`emmc_partitions.xml` 外，还包含 `bootargs-force-emmc.bin` 与
`emmc_bootargs_force_emmc.txt`。`partitions/fastboot/` 按 Hi3798MV200 的每个 DDR
reg 表各提供一份 fastboot 镜像，板卡 DDR 配置与默认镜像不同时选择对应 `.bin`
写入 eMMC fastboot 分区。每个系统的 rootfs 都注入
`/usr/sbin/histb-system-switch`、`/etc/histb-bootargs-auto.bin` 和
`/etc/histb-bootargs-force-emmc.bin`；关机菜单的“切换到外部/内部系统”调用该工具，
重启后只生效一次，详见 [SDK 公共平台](https://github.com/wes-lin/HiSTBLinuxV100R005C00SPC060-6.12/blob/main/docs/common-platform.md)。

## 常用配置

| 变量 | 作用 |
| --- | --- |
| `SYSTEMS` / `OUTPUTS` / `JOBS` | 系统、输出种类、并行编译数 |
| `WORK_ROOT` | 下载缓存、构建目录及成品的根目录 |
| `SDK_ROOT` | 覆盖 SDK 注册路径 |
| `DEBIAN_SLIM` / `HISIELEC_SLIM` | 清理 rootfs 中可再生缓存和部分文档 |
| `DEBIAN_SIZE_MIB` | `auto` 或固定 Debian rootfs 容量 |
| `DEBIAN_EXTRA_PACKAGES` | 基础 Debian 系统追加软件包 |
| `HISIELEC_BASE_SIZE_MIB` | HisiELEC 工作基础镜像大小，不决定最终容量 |
| `EMUELEC_TF_PACKAGE` | 是否另外生成 TF 应用目录包 |
| `EMUELEC_ROMS_TAR` | 仅向 USB/TF 整盘镜像注入 ROM 归档；`none` 禁用 |
| `REUSE_SDK` / `REUSE_KODI` / `REUSE_EMUELEC` | 复用已编译产物 |
| `REBUILD_BASE` | 强制重建 Debian 软件包基础系统 |

`EMUELEC_ROMS_TAR` 未指定时可使用工作目录中的 `roms.tar.gz` / `roms.tar.xz`。
eMMC 分区包不注入 ROM；带 ROM 的整盘镜像容量按解包内容扩大。
公共镜像接口详见 [SDK 打包工具](https://github.com/wes-lin/HiSTBLinuxV100R005C00SPC060-6.12/blob/main/scripts/images/README.md)。
基础 Debian 系统准备见 [软件包构建](https://github.com/wes-lin/debian-for-hi3798/blob/main/docs/from-packages.md)。
若宿主 keyring 太旧，可用 `HISIELEC_DEBIAN_KEYRING` 指定有效 Debian archive keyring。

## 检查

```sh
python3 -m unittest discover -s tests -v
python3 -m unittest discover -s sources/debian/tests -v
python3 -m unittest discover -s sources/hisielec/tests -v
```

仓库发布检查使用 `python3 scripts/workspace.py verify`。存在未提交修改或未设置
远端的组件时，严格发布检查会失败；这与本地编译能否成功是两个独立结果。
