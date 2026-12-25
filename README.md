# HiSTB 工作区

本仓库负责多个项目的版本引用、公共开发运行库、构建顺序和发布。
SDK、Debian、HisiELEC、EmuELEC、仙剑、reVC、NFS3 分别维护各自源码。
构建参数、依赖图和镜像容量规则见 [构建说明](docs/build.md)。
GitHub 托管 Ubuntu 的镜像构建、缓存及 Releases 自动发布见 [GitHub Actions](docs/github-actions.md)。
eMMC p7 deviceinfo 分区的记录格式、生成/校验/板上修改工具见
[deviceinfo 分区与修改工具](docs/deviceinfo.md)。

## 当前目录

- `sources/sdk`：SDK，公共内核、模块、固件、bootloader、板级配置、镜像后端。
- `sources/debian`：Debian 软件包基础系统和 rootfs 适配。
- `sources/hisielec`：Kodi、设置插件、主题和媒体产品层。
- `sources/emuelec`：ES、RetroArch、核心、系统运行时和 Ports 集成。
- `sources/sdlpal`：独立仙剑移植工程。
- `sources/revc`：独立罪恶都市移植工程，包含其专用 SDL2/GLES2 适配。
- `sources/nfs3`：独立极品飞车 3：热力追踪移植工程，包含 MV200 SDL2/GLES2 平台层。
- `sources/sdk/source/kernel/linux-6.12.y`：单独锁定的内核 Git 仓库。

现有检出目录保留原名，`sources/` 是稳定入口的符号链接，避免破坏已验证构建缓存
中的绝对路径。`scripts/workspace.py bootstrap` 可从旧布局建立这些引用；新检出也
可直接使用 `sources/` 实体目录。构建脚本通过注册路径定位项目，不依赖外层目录名。

## 构建

```sh
python3 scripts/workspace.py status
make menuconfig
make plan SYSTEMS="debian hisielec emuelec"
make emuelec REUSE_SDK=1
make sdlpal revc nfs3 REUSE_SDK=1 JOBS=4  # 独立游戏包，不参与 emuelec 镜像
make hisielec REUSE_SDK=1 REUSE_KODI=1
```

当前统一构建针对 MV200 / Linux 6.12；MV100 / 4.4 保留旧工程和构建入口。
`--plan` 不下载、不创建目录、不编译。SDK 与三个系统原 `build.sh` 继续兼容，
但统一调度逻辑只有工作区 `scripts/build.py` 一份。

HisiELEC 追加 Debian 基础系统的软件包，再进行自己的 rootfs 适配和 Kodi 组装；
单独构建 HisiELEC 不会先生成 Debian 分区包或整盘镜像。

仙剑、reVC 和 NFS3 先消费公共平台的工具链/sysroot，以及 `packages/runtime` 生成的
SDL2/ALSA 开发前缀，不读取 EmuELEC 的编译目录。三个游戏包均由各自独立仓库构建，
单独部署到设备，不进入 EmuELEC 系统镜像构建或发布包。EmuELEC 只提供公共 Ports
dispatcher、菜单扫描规则（只识别顶层 `.run` 入口）、控制器、音频会话锁和帧缓冲
恢复能力。reVC 的专用 SDL2
仅位于 reVC 包内；NFS3 使用公共 SDL2 的 Mali fbdev 构建，游戏数据由用户自备，
不进入仓库或安装包。

## 内部与外部系统切换

所有系统共用同一个启动介质顺序：USB → TF → eMMC。公共镜像打包器给每个 rootfs
注入 `/usr/sbin/histb-system-switch` 和两份 64 KiB bootargs 镜像
（`/etc/histb-bootargs-auto.bin`、`/etc/histb-bootargs-force-emmc.bin`）。
在 HisiELEC 或 EmuELEC 的关机菜单中执行“切换到外部/内部系统”会改写 eMMC p2
的 bootargs 并重启；从内部系统启动时由 `histb-resize-root` 自动恢复默认顺序，
因此切换只生效一次，之后重启重新按 USB → TF → eMMC 启动。详见
SDK [公共平台](https://github.com/wes-lin/HiSTBLinuxV100R005C00SPC060-6.12/blob/main/docs/common-platform.md)。

## 构建数据

| 目录 | 内容 |
| --- | --- |
| `configs/` | 可提交的产品默认配置与构建菜单 |
| `build.config`、`build.config.mk` | 本地生成/覆盖配置，不入库 |
| `cache/sources/` | 经过源码锁校验的共享下载归档 |
| `build/ports/`、`build/runtime/` | 独立原生游戏及其公共运行库构建树 |
| `staging/runtime/` | 按 ABI 隔离的 SDL2/ALSA 开发前缀 |
| `staging/ports/` | 各游戏的完整独立安装包 |
| `artifacts/images/<system>/` | 分区刷机包、唯一 USB/TF 通用镜像、版本及校验清单 |

现有 SDK `out/`、Kodi 和 EmuELEC 缓存继续保留，不把不同编译器/sysroot 的产物
合并到一个通用 lib 目录。后续清理以构建记录和 ABI 为单位进行，不按文件名猜测复用。

## 版本管理

`workspace.lock.json` 登记每个工程及独立内核的路径、远端和提交；各组件自己的
`SOURCES.lock` 管理上游源码。`scripts/fetch.py` 下载后验证 SHA-256，已有缓存
若校验失败会停止。独立游戏包通过 `package.json` 记录配方、编译器、C 运行库、
平台库和公共运行库身份，并校验全部安装文件后才能复用。

```sh
python3 scripts/workspace.py status       # 显示本地变化
python3 scripts/workspace.py verify       # 发布前严格检查提交和工作树
python3 scripts/workspace.py bootstrap    # 创建缺失引用/检出，不切换已有仓库
```

各工程在 GitHub `wes-lin` 下分别发布，`workspace.lock.json` 固定组件提交。
更新组件时先提交并推送对应仓库，再运行 `scripts/workspace.py lock`，把锁更新提交到
工作区。`verify` 同时检查提交身份与工作树；本地修改不会被自动重置。

公开仓库：[工作区](https://github.com/wes-lin/histb-workspace)、
[SDK](https://github.com/wes-lin/HiSTBLinuxV100R005C00SPC060-6.12)、
[Linux](https://github.com/wes-lin/linux-hi3798)、
[Debian](https://github.com/wes-lin/debian-for-hi3798)、
[HisiELEC](https://github.com/wes-lin/HisiELEC)、
[EmuELEC](https://github.com/wes-lin/emuelec-for-hi3798)、
[仙剑](https://github.com/wes-lin/sdlpal-for-hi3798)、
[reVC](https://github.com/wes-lin/revc-for-hi3798)、
[NFS3](https://github.com/wes-lin/nfs3-for-hi3798)。

构建不提交私人凭据、游戏资源或大型构建输出；设备相关的真实 MAC/SN 放在被忽略的
`build/deviceinfo.local`。
