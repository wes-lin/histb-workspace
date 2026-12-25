# eMMC deviceinfo 分区与修改工具

Hi3798MV200 的 eMMC 第 7 分区（p7，46 MiB 起 4 MiB）保存板级身份信息：
MAC、SN、OUI、HW。本工作区提供宿主侧的生成/校验工具，镜像内提供板上读写工具，
两者使用同一种二进制布局。

## 分区与记录布局

p7 分区大小为 4 MiB，但只有开头 512 KiB 是记录区，其余全部填 `0xFF`：

| 范围 | 内容 |
| --- | --- |
| 0 … 0x52 | 六个连续 NUL 结尾字段（见下表），总长 `LENGTH=00000053` |
| 0x53 … 512 KiB | `0xFF` 填充 |
| 512 KiB … 4 MiB | `0xFF` 填充，修改工具从不触碰 |

六个字段按顺序排列：

| 序号 | 字段 | 格式 | 说明 |
| --- | --- | --- | --- |
| 1 | MAC | 12 位大写十六进制，无分隔符 | `AA:BB:CC:DD:EE:FF` 形式也会被规范化为 12 位 |
| 2 | SN | `%08x` | 8 位十六进制 |
| 3 | `MAGICNUM=deviceinfo` | 固定字符串 | 校验用，必须一致 |
| 4 | `LENGTH=%08x` | 8 位十六进制 | 从缓冲区开头到最后字段结尾 NUL 的字节数 |
| 5 | `OUI=%08x` | 8 位十六进制 | 以 `OUI=` 前缀保存 |
| 6 | `HW=%08x` | 8 位十六进制 | 以 `HW=` 前缀保存 |

示例（默认占位值的前 0x54 字节）：

```text
FFFFFFFFFFFF\0 1d000021\0 MAGICNUM=deviceinfo\0 LENGTH=00000053\0 OUI=00000003\0 HW=00000001\0
```

这个布局与 SDK `mkdeviceinfo` 完全一致，`tests/test_deviceinfo.py` 逐字节校验。

## MAC 合法性规则

两类工具都会拒绝以下 MAC：

- 全 `0xFF`（占位值 `FFFFFFFFFFFF`）或全 `00`；
- 组播地址（首字节最低位为 1，例如 `01:00:5E:...`）。

`FFFFFFFFFFFF` 是打包时的占位默认值。占位记录本身能通过镜像生成流程，
但板上 `get mac` / `validate` / `apply-mac` 会明确报错，网络接口将保持
内核/出厂默认 MAC（bootargs 中已不再设置 `ethaddr`）。

## 宿主侧工具：`scripts/deviceinfo.py`

在构建主机上运行，用于生成、校验、解码 512 KiB 的 `deviceinfo.img`。

```sh
# 从 KEY=VALUE 文本生成镜像
python3 scripts/deviceinfo.py generate --input <text> --output <image>
# 校验已有镜像（magic、length、字段、MAC 合法性、填充是否为 0xFF）
python3 scripts/deviceinfo.py validate --image <image>
# 打印字段
python3 scripts/deviceinfo.py decode --image <image>
```

输入文本为 `KEY=VALUE` 行，`MAC/SN/OUI/HW` 四个键**必须全部出现**，不接受未知键或
重复键，`#` 开头为注释。示例：

```text
MAC=AA:BB:CC:DD:EE:FF
SN=1d000021
OUI=00000003
HW=00000001
```

`SN/OUI/HW` 接受 1–8 位十六进制（可带 `0x`）；生成时统一写成 8 位小写。
仓库里的样例文件是 `configs/deviceinfo.example`（占位值）。

## 构建流程如何取用

真实值不应提交到仓库，放在被 Git 忽略的 `build/deviceinfo.local`：

1. `HISTB_DEVICEINFO_INPUT` 环境变量指定的文件；
2. 否则 `build/deviceinfo.local`（存在时）；
3. 否则 `configs/deviceinfo.example`。

调用点：

- SDK 6.12 平台包：`HiSTBLinuxV100R005C00SPC060-6.12/scripts/kernel612/build/platform-package.py`
  生成公共包中的 `deviceinfo.img`；
- EmuELEC 4.4 集成：`emuelec-for-hi3798/port/prepare-sdk-integration.sh` 在 MV200
  4.4 时生成 `image/emmc_image/deviceinfo.img`；6.12 平台改用公共包生成的
  `deviceinfo.img`，不在 EmuELEC 内另生成一份；
- 公共打包器 `scripts/images/package.py` 把 512 KiB 的 `deviceinfo.img` 放进
  `partitions/`，对应 `emmc_partitions.xml` 的 p7；CI 的 `scripts/ci/images.py`
  会比对分区包与公共包中的 `deviceinfo.img` 是否同一份。

因此改 MAC 的构建期做法是：写好 `build/deviceinfo.local`，重新打包，再更新目标
`partitions/deviceinfo.img` 和 `SHA256SUMS`。

## 板上工具：`/usr/sbin/histb-deviceinfo`

HisiELEC（Debian）和 EmuELEC 都安装了这个静态工具，默认操作
`/dev/mmcblk0p7`，也可用 `--device PATH` 或 `--image PATH` 指向别的分区/镜像文件。
它只对前 512 KiB 做读-改-写，不动分区其余部分，也没有擦除操作。

```sh
# 读取
histb-deviceinfo get mac                # 打印 AA:BB:CC:DD:EE:FF，占位值会报错
histb-deviceinfo get all                # 打印 MAC/SN/OUI/HW/MAGICNUM/LENGTH
histb-deviceinfo get SN|OUI|HW

# 修改单个字段（注意实际语法是 set FIELD VALUE）
histb-deviceinfo set MAC AA:BB:CC:DD:EE:FF
histb-deviceinfo set SN 1d000021
histb-deviceinfo set OUI 00000003
histb-deviceinfo set HW 00000001

# 整组导入/导出
histb-deviceinfo import /path/file       # KEY=VALUE，四个键都要有
printf 'MAC=...\nSN=...\nOUI=...\nHW=...\n' | histb-deviceinfo import -
histb-deviceinfo export -                # 输出 KEY=VALUE 到标准输出
histb-deviceinfo export /path/file

# 校验与上网口
histb-deviceinfo validate
histb-deviceinfo apply-mac eth0
```

`--help` 里的 `setFIELD VALUE` 是工具自身的文案笔误，实际命令是
`set MAC|SN|OUI|HW VALUE`。

注意：写入（`set`/`import`）是读-改-写，要求分区开头已经是一条**合法**记录。
如果 p7 全是 `0xFF` 或记录损坏，写入会报 `invalid deviceinfo image` 而失败；
这种情况先用 `dd` 写入一个合法的 `deviceinfo.img`（或整盘 `rootfs` 引导生成的初始
镜像），再使用 `import`/`set`。

```sh
dd if=deviceinfo.img of=/dev/mmcblk0p7 bs=512 conv=fsync
sync
```

## 启动时的 MAC 应用

- **HisiELEC（Debian）**：systemd 单元 `histb-deviceinfo-mac.service` 在
  `network-pre.target` 之前调用 `/usr/sbin/histb-deviceinfo-mac.sh eth0`，
  `apply-mac` 直接通过 `SIOCSIFHWADDR` 设置 MAC，不依赖 iproute2。
  该单元同时挂到 `multi-user.target` 和 `network-pre.target`：ifupdown 的
  `networking.service` / `ifup@.service` 只 `After=network-pre.target`，
  `network-pre.target` 本身没有任何单元 `Wants`，因此仅靠
  `WantedBy=network-pre.target` 不会在启动时被拉起。
- **EmuELEC**：`/etc/init.d/S81histb-network` 的 `apply_deviceinfo_mac` 在启动
  网络前读取 `histb-deviceinfo get mac`，用 `ifconfig hw ether` 设置。

两者都把失败当非致命：没有可用 MAC 时只记录日志，网卡保持默认 MAC（bootargs 不设置 `ethaddr`）。

## 常见操作

**查看当前记录**

```sh
histb-deviceinfo get all
histb-deviceinfo validate
# 在宿主上解码分区镜像
python3 scripts/deviceinfo.py decode --image artifacts/images/hisielec/partitions/deviceinfo.img
```

**在板上写入真实 MAC（不改镜像）**

```sh
printf 'MAC=AA:BB:CC:DD:EE:FF\nSN=1d000021\nOUI=00000003\nHW=00000001\n' \
  | /usr/sbin/histb-deviceinfo import -
/usr/sbin/histb-deviceinfo validate
reboot        # 重启后 histb-deviceinfo-mac / S81histb-network 会应用
```

**为新板预置 MAC（改镜像）**

```sh
cp configs/deviceinfo.example build/deviceinfo.local
# 编辑 build/deviceinfo.local 填入真实值
python3 scripts/deviceinfo.py generate \
  --input build/deviceinfo.local --output /tmp/deviceinfo.img
python3 scripts/deviceinfo.py validate --image /tmp/deviceinfo.img
# 把 /tmp/deviceinfo.img 作为 p7 写入，或重新构建后替换 partitions/deviceinfo.img
```

## 校验

```sh
python3 -m unittest tests.test_deviceinfo -v
```
