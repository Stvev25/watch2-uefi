#!/usr/bin/env bash
# 在"有 AArch64 工具链"的机器上跑：拉 EDK2、编 BaseTools、编一个 PrePi 架构的
# AArch64 固件（ArmVirtQemuKernel 模板），用来验证工具链和后续改造的起点。
#
# 依赖（Debian/Ubuntu）：
#   sudo apt install build-essential python3 uuid-dev acpica-tools \
#                    gcc-aarch64-linux-gnu binutils-aarch64-linux-gnu
#
# 用法：./scripts/build_edk2.sh [EDK2_DIR]
set -euo pipefail

EDK2_DIR="${1:-$HOME/edk2}"
PREFIX="${CROSS_PREFIX:-aarch64-linux-gnu-}"
EDK2_TAG="edk2-stable202405"

need() { command -v "$1" >/dev/null 2>&1 || { echo "缺少 $1，先装依赖（见脚本头注释）"; exit 1; }; }
need git; need make; need python3; need iasl; need "${PREFIX}gcc"

echo "== 1/4 获取 EDK2 ($EDK2_TAG) =="
if [[ ! -d "$EDK2_DIR/.git" ]]; then
  git clone --depth 1 -b "$EDK2_TAG" https://github.com/tianocore/edk2.git "$EDK2_DIR"
fi
cd "$EDK2_DIR"
git submodule update --init --depth 1 -- BaseTools/Source/C 2>/dev/null || true

echo "== 2/4 编译 BaseTools =="
make -C BaseTools -j"$(nproc)"

echo "== 3/4 初始化环境 =="
# shellcheck disable=SC1091
. ./edksetup.sh BaseTools >/dev/null

echo "== 4/4 编译 ArmVirtQemuKernel（PrePi 架构，可被 bootloader 当 kernel 加载） =="
GCC5_AARCH64_PREFIX="$PREFIX" \
  build -a AARCH64 -t GCC5 -b DEBUG -p ArmVirtPkg/ArmVirtQemuKernel.dsc -n "$(nproc)"

FD="Build/ArmVirtQemuKernel-AARCH64/DEBUG_GCC5/FV/QEMU_EFI.fd"
if [[ -f "$FD" ]]; then
  ls -lh "$FD"
  cat <<EOF

成功：$EDK2_DIR/$FD

下一步（改造顺序，见 docs/porting-plan.md 第 4 节）：
  1. 复制 ArmVirtPkg -> MonacoPkg，改 PLATFORM_NAME / FLASH_DEFINITION
  2. 换掉 ArmVirtMemInfoLib：DRAM base/size 按 monaco 实际值填
  3. 换掉 SerialPortLib：Qualcomm GENI SE UART，不是 PL011
  4. 改 GIC / timer 的 PCD（基址、CNTFRQ）
  5. 打开重定位（PrePi 必须能自己搬家，因为 boot header v4 不给 kernel_addr）

打包：
  python3 tools/bootimg.py pack --kernel "\$FD" --out boot-uefi.img
EOF
else
  echo "编译没产出 $FD，回头检查 build 日志"
  exit 1
fi
