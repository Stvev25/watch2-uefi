#!/usr/bin/env bash
# OnePlus Watch 2 取证 / 备份脚本（M0 阶段用）
# 前提：bootloader 已解锁（fastboot flashing unlock），系统里 adb 可用。
# 产出目录：./dump/<时间戳>/
#
# 用法：  ./scripts/dump_device.sh
#         FASTBOOT=1 ./scripts/dump_device.sh     # 只跑 fastboot 部分
set -uo pipefail

TS="$(date +%Y%m%d-%H%M%S)"
OUT="dump/$TS"
mkdir -p "$OUT"

log() { printf '\033[1m[%s]\033[0m %s\n' "$(date +%H:%M:%S)" "$*"; }
have() { command -v "$1" >/dev/null 2>&1; }

# 分区名以 by-name 软链接为准；下面这份清单按已知布局整理，缺失的会被跳过
PARTITIONS=(
  boot init_boot vendor_boot recovery
  xbl abl xbl_config aop uefi tz hyp keymaster devcfg
  dtbo vbmeta vbmeta_system vbmeta_vendor
  devinfo persist modem modemst1 modemst2 fsg
  misc metadata super
)

# ---------------------------------------------------------------- fastboot
if have fastboot; then
  log "采集 fastboot 变量"
  fastboot getvar all >"$OUT/fastboot-getvar-all.txt" 2>&1 || true
  grep -iE 'current-slot|slot-count|unlocked|secure|product|version' "$OUT/fastboot-getvar-all.txt" | sed 's/^/    /' || true
else
  log "没装 fastboot，跳过 fastboot 部分"
fi

[[ "${FASTBOOT:-0}" == "1" ]] && { log "完成（仅 fastboot）"; exit 0; }

# ---------------------------------------------------------------- adb
if ! have adb; then
  log "没装 adb，无法读取分区内容。做完 fastboot 部分就够了。"
  exit 0
fi

if ! adb devices | grep -q "device$"; then
  log "没有 adb 设备，先 adb 连上再跑"
  exit 1
fi

log "检查 root"
if ! adb shell 'su -c id' 2>/dev/null | grep -q 'uid=0'; then
  log "需要 root 才能 dd 分区（按 sn0wbite 的方法打 Magisk 补丁 root 后再来）"
  exit 1
fi

log "检查 by-name"
BYNAME="/dev/block/by-name"
adb shell "ls $BYNAME" >"$OUT/by-name.txt" 2>/dev/null || true
if [[ ! -s "$OUT/by-name.txt" ]]; then
  BYNAME="/dev/block/bootdevice/by-name"
  adb shell "ls $BYNAME" >"$OUT/by-name.txt" 2>/dev/null || true
fi
log "分区列表已存 $OUT/by-name.txt"

mkdir -p "$OUT/partitions"
for p in "${PARTITIONS[@]}"; do
  if ! grep -qx "$p" "$OUT/by-name.txt" 2>/dev/null; then
    continue
  fi
  log "dump $p"
  # 先取真实大小，避免 dd 出错时得到半截文件
  sz=$(adb shell "blockdev --getsize64 $BYNAME/$p 2>/dev/null" | tr -d '\r')
  [[ -z "$sz" ]] && sz=$(adb shell "cat /sys/class/block/$(adb shell readlink -f $BYNAME/$p | xargs basename | tr -d '\r')/size" | tr -d '\r')
  if [[ -n "${sz:-}" && "$sz" =~ ^[0-9]+$ ]]; then
    adb exec-out "su -c 'dd if=$BYNAME/$p bs=1M count=$(( (sz + 1048575) / 1048576 ))'" \
      >"$OUT/partitions/$p.img" 2>/dev/null || log "  $p 读取失败"
    truncate -s "$sz" "$OUT/partitions/$p.img" 2>/dev/null || true
  else
    adb exec-out "su -c 'cat $BYNAME/$p'" >"$OUT/partitions/$p.img" 2>/dev/null || log "  $p 读取失败"
  fi
done

log "计算哈希"
( cd "$OUT" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum >SHA256SUMS )

log "同时抓一份内核与系统信息"
{
  adb shell 'uname -a; getprop | sort' 2>/dev/null
} >"$OUT/system-info.txt" 2>/dev/null || true

log "完成：$OUT"
log "把 $OUT/partitions/ 里的 boot.img 交给工具分析：python3 tools/bootimg.py info $OUT/partitions/boot.img"
