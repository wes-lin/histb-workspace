# GitHub Actions 镜像构建

在 [Build MV200 images](https://github.com/wes-lin/histb-workspace/actions/workflows/build-images.yml)
选择 **Run workflow**。任务运行在 GitHub 托管的 `ubuntu-22.04`，不需要自建 runner
或个人 SSH 密钥，也不连接设备。

可以选择 `auto`、Debian、HisiELEC、EmuELEC 或全部系统，以及 eMMC 分区包、USB/TF 通用
整盘镜像或两者。每个系统单独构建，公共 SDK 先构建一次，随后复用。
每个任务使用源码锁中的准确提交，构建过程中不跟踪上游最新分支。

`auto` 会把当前 `workspace.lock.json` 与最近一次 Release 附带的
`workspace.lock.json` 对比：只有 SDK 或 Linux 内核提交变化才重编全部系统；
仅 `emuelec` 变化只构建 EmuELEC，仅 `hisielec` 变化只构建 HisiELEC，`debian`
变化同时重建 Debian 与 HisiELEC。无法读取上一个 Release（首次运行、无 Release
或附件缺失）时回退为构建全部系统。`all` 始终构建全部系统。

## 缓存

1. **下载缓存**保存锁定版本的工具链、Debian keyring 和应用源码归档。
   下载文件在使用前由对应配方校验，源码包仍必须匹配 SHA-256。应用下载缓存按系统
   独立保存，键只包含该系统自身的锁文件（HisiELEC 为 `sources.lock.json` 与 Kodi
   依赖/准备脚本，EmuELEC 为 `SOURCES.lock`、`ppsspp-sources.json` 与 `env.sh`）；
   恢复时允许用同类前缀回退，但每个归档仍逐个校验。
2. **SDK 编译环境缓存**保存 SDK/Linux 源码、工具链、厂商库、初始化目录及公共
   内核包。键只包含 SDK 和 Linux 提交、工具链锁（`scripts/ci/SOURCES.lock`）、
   构建目录身份和主机标识；CI 脚本或应用仓库的修改不会使 SDK 缓存失效，需要
   主动失效时递增 `scripts/ci/images.py` 中的 `SDK_CACHE_FORMAT`。
3. **基础镜像缓存**保存 `artifacts/debian-base/bookworm-arm64.img` 与
   `artifacts/hisielec-base/bookworm-arm64.img` 及其 `.json` 回执。Debian 基础
   镜像键来自 `configs/base/bookworm.json`、`make_base.py` 与 `rootfs/` 内容，
   按月份滚动；HisiELEC 基础镜像键额外包含父镜像 SHA-256 与
   `prepare-image-overlay.py` 的 `PACKAGES` 列表。基础镜像缓存只做精确匹配；
   `build.py` 仍会核对 profile 与 SHA-256，缓存的镜像不匹配时重新制作。

SDK 缓存只在完整编译和校验成功后保存；恢复时检查归档校验值、源码提交和公共包。
不使用前缀匹配来恢复其他版本的 SDK。SDK 和各系统之间使用同一个准确缓存键，避免
内核与模块混用。`metadata.json` 另存为独立的小缓存（键带 `-meta` 后缀）：SDK 任务
命中该小缓存时直接读取内核版本，不解包完整 SDK 缓存；完整缓存由各系统任务按需
恢复；两者都缺失时 SDK 任务从源码重建。

命中 SDK 缓存时保留它原来的 `6.12.0-YYYYMMDD` 日期版本。
源码或工具链变化后重新编译，日期后缀随实际构建更新。
缓存可能被 GitHub 淘汰；缺失时 SDK 任务会从源码准备环境并重建。
若缓存文件损坏，任务会拒绝使用，可在仓库 Actions 的 Caches 页面删除该项后重跑。

GitHub 的缓存容量与产物保留受账户规则限制。下载包、SDK 环境与基础镜像放在
cache，可下载镜像放在 artifacts；日志单独保留。镜像产物保留天数可在手动运行时
设置。镜像归档在任务内用 `zstd -3` 快速压缩，artifact 上传不再二次压缩。

## 首次构建

首次没有缓存，需要浅克隆源码、获取 SDK 的 Git LFS 文件、安装固定版本 GCC12，
从源码准备厂商用户库（含 zlib、FreeType、JPEG/PNG、OpenSSL 和音频编解码库）、
BusyBox rootfs、bootloader 支持库、BL31 和媒体驱动。
生产内核配置在 SDK 的 `configs/hi3798mv200/linux612_defconfig`；不依赖开发机的
`out/` 副本。后续构建可复用已校验的环境。

GitHub 托管任务有单任务时限，因此 SDK 和三个系统分成独立任务。
大体积镜像先打成 `.tar.zst`，保留文件权限，再由 artifact 服务上传。
每次构建明确禁用 ROM 注入，不读取个人游戏数据、SSH 密钥和设备设置。

## 下载与检查

成功任务的 Artifacts 中提供 `<system>-mv200`，包含 `.tar.zst` 和 SHA256 文件。
`main` 上的构建成功后，独立的 **Publish MV200 images** 工作流会自动将镜像发布到
[Releases](https://github.com/wes-lin/histb-workspace/releases)。不需要为发布重新编译。
解包后 `partitions/` 是 eMMC 刷机包，`<system>-mv200.img` 同时用于 USB 和 TF。
两个分区卷标为 `HISTBBOOT`、`SYSTEM`，具体容量与内核版本见 `manifest.json`。
`partitions/fastboot/` 为每种 Hi3798MV200 DDR reg 表各提供一份 fastboot 镜像，
板卡 DDR 配置与默认 `fastboot.bin` 不同时选择对应 `.bin` 写入 eMMC 的 1 MiB
fastboot 分区。

```sh
sha256sum -c emuelec-mv200.tar.zst.sha256
tar --zstd -xf emuelec-mv200.tar.zst
```

镜像打包后再检查文件系统、公共模块、启动文件和整盘结构，写入 `ci-validation.json`。
离线检查通过不等于已完成设备开机、画面、声音或实际游戏验证。

## 自动发布与补发

发布标签使用 `mv200-<内核版本>-<构建序号>.<构建重试序号>`，标签指向实际构建的
源码提交。附件包含各系统的 `.tar.zst`、`.sha256`，以及 `build-info.json` 和
`workspace.lock.json`，用于查看内核版本、源码锁和离线检查记录。

发布脚本先核实构建来自本仓库 `main` 且全部成功，检查产物完整性、SHA256、源码
提交及公共 SDK 一致性，再创建草稿。附件全部上传并核对后才公开 Release；失败
构建不会发布。只有发布任务持有 `contents: write`，编译任务仍使用只读权限。
发布记录中的 `workspace.lock.json` 同时是下一次 `auto` 构建判断系统变更的基准。

已有成功构建需要补发时，打开
[Publish MV200 images](https://github.com/wes-lin/histb-workspace/actions/workflows/publish-images.yml)，
选择 **Run workflow**，填写原构建页面 URL 最后的数字 `run_id`。原 Artifacts 必须
尚未过期。脚本可以继续未完成的发布草稿；已公开的同一构建会核对附件后返回已有
Release，不覆盖已发布文件。
