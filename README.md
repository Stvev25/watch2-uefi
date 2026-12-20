# watch2-uefi

给 **OnePlus Watch 2（OPWWE231 / Snapdragon W5+ Gen 1 "monaco"）** 移植 UEFI 固件的起点工程。

这一版是 **stage 0：方案 + 脚手架**，不是可刷的固件。真正能点亮的固件要等 M1（调试通道）打通之后才有意义 —— 方案细节见 [`docs/porting-plan.md`](docs/porting-plan.md)。

## 目录

```
docs/porting-plan.md     移植方案：启动链、路线选择、M0–M6 里程碑、红线
tools/bootimg.py         boot.img header v0~v4 解析/打包（纯标准库，已自检）
scripts/dump_device.sh   解锁后的一键取证：变量、分区、哈希，产出可回滚的备份
```

## 为什么是"伪装成内核"

XBL / ABL 都是签名分区，动不了。ABL 里有个 `LinuxLoader.efi`，它只做一件事：按 boot header 把 kernel 读到内存然后跳过去。
所以我们要做的就是让自己的 UEFI 固件**看起来像一个 arm64 Linux Image**，占掉 `boot` 分区 —— Renegade Project 在骁龙 845 上就是这么干的。

## 快速开始

```bash
# 1) 工具自检
python3 tools/bootimg.py selftest

# 2) 看 stock boot.img 的头部（从手表 dump 出来之后）
python3 tools/bootimg.py info stock_boot.img

# 3) 把编译好的固件打成 boot.img（v4 / page 4096 / 4096 字节签名块）
python3 tools/bootimg.py pack \
    --kernel Monaco.fd \
    --cmdline "console=ttyMSM0,115200n8" \
    -o boot-uefi.img
```

刷写（**先做完 M0 的退路验证**）：

```bash
fastboot flash boot boot-uefi.img
fastboot reboot
```

## EDK2 侧（在你的机器上做，本环境没有 AArch64 工具链）

```bash
git clone --depth 1 -b edk2-stable202405 https://github.com/tianocore/edk2.git
cd edk2 && git submodule update --init --depth 1 -- BaseTools/Source/C
make -C BaseTools -j"$(nproc)"
. ./edksetup.sh

# 先用模板在 QEMU 里跑通 PrePi 流程，再往 monaco 上搬
build -a AARCH64 -t GCC5 -p ArmVirtPkg/ArmVirtQemuKernel.dsc -b DEBUG
```

替换顺序：`ArmPlatformLib`（内存映射）→ `SerialPortLib`（GENI UART）→ GIC/timer PCD → 重定位。
详见方案文档第 4 节。

## 用 GitHub Actions 编译（不需要本地工具链）

推上去就会编：`.github/workflows/build-uefi.yml` 在 `ubuntu-22.04` 上装 `gcc-aarch64-linux-gnu` + `acpica-tools`，
编 EDK2 `ArmVirtQemuKernel`（AArch64 / PrePi），再用 `tools/bootimg.py` 打成 `boot-uefi.img`，
两个文件都作为 artifact 上传（`monaco-uefi-debug`）。也可以在 Actions 页面手动 `Run workflow`。

```bash
git remote add origin git@github.com:<你的账号>/watch2-uefi.git
git push -u origin main
```

> 不要把 token 写进 url、脚本或 workflow。私有仓库用 `gh auth login` 或 credential helper，
> 公开仓库 Actions 免费。workflow 里也不需要任何 secret。

## 已核实与未核实

- 已核实：解锁方式、分区尺寸与 header v4、`fastboot boot` 不支持、刷坏 recovery 变砖的实例（见方案文档第 2 节来源）
- 未核实：UART 测试点是否存在、存储是 UFS 还是 eMMC、GIC/UART 基址、是否有可用 EDL firehose
- 本环境限制：没有 AArch64 交叉编译器，`apt` 源不可用，所以**没有在这里产出固件二进制**，只交付方案与可运行的工具
