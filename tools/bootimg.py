#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Android boot.img (header v0~v4) 解析 / 打包工具。

用途：OnePlus Watch 2 (OPWWE231 / monaco) 的 boot / init_boot / vendor_boot
都是 header v4 镜像，移植 UEFI 时需要把 EDK2 固件伪装成 "kernel" 塞进 boot.img。

只依赖标准库。

用法:
  python3 bootimg.py info    stock_boot.img
  python3 bootimg.py unpack  stock_boot.img -o out/
  python3 bootimg.py pack    --kernel fw.bin --ramdisk ramdisk.img --cmdline "..." -o new_boot.img
  python3 bootimg.py selftest
"""

import argparse
import os
import struct
import sys

MAGIC = b"ANDROID!"
PAGE = 4096
NAME_SIZE = 16
ARGS_SIZE = 512
EXTRA_ARGS_SIZE = 1024
V3_CMDLINE_SIZE = 1536
V4_SIGNATURE_SIZE = 4096


def align(n, page=PAGE):
    return (n + page - 1) // page * page


def _u32(buf, off):
    return struct.unpack_from("<I", buf, off)[0]


class BootImage:
    def __init__(self):
        self.header_version = 0
        self.page_size = PAGE
        self.kernel = b""
        self.ramdisk = b""
        self.second = b""
        self.dtb = b""
        self.recovery_dtbo = b""
        self.signature = b""
        self.cmdline = ""
        self.os_version = 0
        self.name = ""
        self.kernel_addr = self.ramdisk_addr = self.second_addr = self.tags_addr = 0
        self.header_size = 0

    # ---------------- 解析 ----------------
    @classmethod
    def parse(cls, data):
        if len(data) < 44 or data[:8] != MAGIC:
            raise ValueError("不是 Android boot image（magic 不匹配）")
        return cls._parse_real(data)

    @classmethod
    def _parse_real(cls, data):
        img = cls()
        header_size = _u32(data, 20) if len(data) >= 24 else 0

        if header_size in (1580, 1584):
            # ---- v3 / v4 ----
            img.header_size = header_size
            img.header_version = _u32(data, 40)
            if img.header_version not in (3, 4):
                raise ValueError("header_size 声明为 v3/v4，但 header_version=%d" % img.header_version)
            img.kernel_size = _u32(data, 8)
            img.ramdisk_size = _u32(data, 12)
            img.os_version = _u32(data, 16)
            cmdline = data[44:44 + V3_CMDLINE_SIZE].split(b"\x00", 1)[0]
            img.cmdline = cmdline.decode("utf-8", "replace")
            img.page_size = PAGE
            off = align(header_size, PAGE)          # 4096
            if img.header_version >= 4:
                img.signature = data[off:off + V4_SIGNATURE_SIZE]
                off += V4_SIGNATURE_SIZE
            img.kernel = data[off:off + img.kernel_size]
            off += align(img.kernel_size, PAGE)
            img.ramdisk = data[off:off + img.ramdisk_size]
            img.raw_size = len(data)
            return img

        # ---- v0 / v1 / v2 ----
        img.kernel_size = _u32(data, 8)
        img.kernel_addr = _u32(data, 12)
        img.ramdisk_size = _u32(data, 16)
        img.ramdisk_addr = _u32(data, 20)
        img.second_size = _u32(data, 24)
        img.second_addr = _u32(data, 28)
        img.tags_addr = _u32(data, 32)
        img.page_size = _u32(data, 36)
        img.header_version = _u32(data, 40)
        img.os_version = _u32(data, 44)
        img.name = data[48:48 + NAME_SIZE].split(b"\x00", 1)[0].decode("utf-8", "replace")
        img.cmdline = data[64:64 + ARGS_SIZE].split(b"\x00", 1)[0].decode("utf-8", "replace")
        # 按结构体顺序计算 extra_cmdline 的偏移
        pos = 8
        pos += 4 * 8          # kernel_size..page_size
        pos += 4              # header_version
        pos += 4              # os_version
        pos += NAME_SIZE      # name
        pos += ARGS_SIZE      # cmdline
        pos += 32             # id
        extra_args = data[pos:pos + EXTRA_ARGS_SIZE].split(b"\x00", 1)[0].decode("utf-8", "replace")
        if extra_args:
            img.cmdline = (img.cmdline + extra_args).strip()
        img.header_size = pos + EXTRA_ARGS_SIZE

        page = img.page_size or PAGE
        off = align(img.header_size, page)
        img.kernel = data[off:off + img.kernel_size]
        off += align(img.kernel_size, page)
        img.ramdisk = data[off:off + img.ramdisk_size]
        off += align(img.ramdisk_size, page)
        img.second = data[off:off + img.second_size]
        off += align(img.second_size, page)
        if img.header_version >= 1:
            img.recovery_dtbo_size = _u32(data, off)
            off += 4
            img.recovery_dtbo = data[off:off + img.recovery_dtbo_size]
            off += align(img.recovery_dtbo_size, page)
        if img.header_version >= 2:
            img.dtb_size = _u32(data, off)
            off += 4
            img.dtb = data[off:off + img.dtb_size]
        img.raw_size = len(data)
        return img

    # ---------------- 打包 ----------------
    def build(self):
        if self.header_version < 3:
            raise ValueError("本工具只负责生成 v3/v4（手表是 v4）")
        hv = self.header_version
        cmd = self.cmdline.encode("utf-8")
        if len(cmd) > V3_CMDLINE_SIZE:
            raise ValueError("cmdline 超过 1536 字节")
        hdr = MAGIC
        hdr += struct.pack("<III", len(self.kernel), len(self.ramdisk), self.os_version)
        hdr += struct.pack("<I", 1580 if hv == 3 else 1584)
        hdr += b"\x00" * 16                      # reserved[4]
        hdr += struct.pack("<I", hv)
        hdr += cmd.ljust(V3_CMDLINE_SIZE, b"\x00")
        assert len(hdr) in (1580, 1584), len(hdr)

        out = bytearray(hdr.ljust(PAGE, b"\x00"))
        if hv >= 4:
            sig = self.signature or b""
            out += sig.ljust(V4_SIGNATURE_SIZE, b"\x00")[:V4_SIGNATURE_SIZE]
        out += self.kernel.ljust(align(len(self.kernel)), b"\x00")
        out += self.ramdisk.ljust(align(len(self.ramdisk)), b"\x00")
        return bytes(out)


def describe(img):
    lines = [
        "header_version : %d" % img.header_version,
        "header_size    : %d" % img.header_size,
        "page_size      : %d" % img.page_size,
        "kernel_size    : %d (%.2f MiB)" % (len(img.kernel), len(img.kernel) / 1048576),
        "ramdisk_size   : %d" % len(img.ramdisk),
        "os_version     : 0x%08x" % img.os_version,
        "cmdline        : %r" % img.cmdline,
        "file_size      : %d" % getattr(img, "raw_size", 0),
    ]
    if img.header_version >= 4:
        lines.append("signature      : %d bytes, all_zero=%s"
                     % (len(img.signature), set(img.signature) <= {0}))
    else:
        lines += [
            "kernel_addr    : 0x%08x" % img.kernel_addr,
            "ramdisk_addr   : 0x%08x" % img.ramdisk_addr,
            "second_size    : %d" % len(img.second),
            "dtb_size       : %d" % len(getattr(img, "dtb", b"")),
        ]
    if img.kernel[:4] in (b"\x1f\x8b\x08\x00", b"\x04\x22\x4d\x18"):
        lines.append("kernel_magic   : gzip/lz4 compressed")
    elif img.kernel[56:60] == b"ARM\x64"[:4] or img.kernel[0x38:0x3C] == b"ARMd":
        lines.append("kernel_magic   : raw arm64 Image")
    return "\n".join(lines)


def cmd_info(args):
    data = open(args.image, "rb").read()
    img = BootImage._parse_real(data)
    print(describe(img))
    return 0


def cmd_unpack(args):
    data = open(args.image, "rb").read()
    img = BootImage._parse_real(data)
    os.makedirs(args.out, exist_ok=True)
    for name in ("kernel", "ramdisk", "signature", "second", "dtb"):
        blob = getattr(img, name, b"")
        if blob:
            p = os.path.join(args.out, name + ".bin")
            open(p, "wb").write(blob)
            print("wrote %s (%d bytes)" % (p, len(blob)))
    open(os.path.join(args.out, "cmdline.txt"), "w").write(img.cmdline + "\n")
    return 0


def cmd_pack(args):
    img = BootImage()
    img.header_version = 4
    img.kernel = open(args.kernel, "rb").read()
    img.ramdisk = open(args.ramdisk, "rb").read() if args.ramdisk else b""
    img.cmdline = args.cmdline or ""
    img.os_version = args.os_version
    if args.signature:
        img.signature = open(args.signature, "rb").read()
    blob = img.build()
    open(args.out, "wb").write(blob)
    print("wrote %s (%d bytes)" % (args.out, len(blob)))
    return 0


def cmd_selftest(_args):
    import random
    random.seed(0)
    cases = [
        (b"A" * 1, b"", ""),
        (bytes(random.randrange(256) for _ in range(5000)), bytes(range(256)) * 3, "console=ttyMSM0,115200"),
        (b"\x00" * PAGE, b"B" * PAGE, "androidboot.hardware=monaco"),
    ]
    for i, (k, r, c) in enumerate(cases):
        img = BootImage()
        img.header_version = 4
        img.kernel, img.ramdisk, img.cmdline = k, r, c
        blob = img.build()
        assert len(blob) % PAGE == 0
        p = BootImage._parse_real(blob)
        assert p.kernel == k, "case %d kernel mismatch" % i
        assert p.ramdisk == r, "case %d ramdisk mismatch" % i
        assert p.cmdline == c, "case %d cmdline mismatch: %r" % (i, p.cmdline)
        assert p.header_version == 4
        print("case %d ok: kernel=%d ramdisk=%d total=%d pages" % (i, len(k), len(r), len(blob) // PAGE))
    print("selftest passed")
    return 0


def main():
    ap = argparse.ArgumentParser(description="Android boot image v0~v4 工具")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("info"); s.add_argument("image"); s.set_defaults(func=cmd_info)
    s = sub.add_parser("unpack"); s.add_argument("image"); s.add_argument("-o", "--out", default="out")
    s.set_defaults(func=cmd_unpack)
    s = sub.add_parser("pack")
    s.add_argument("--kernel", required=True)
    s.add_argument("--ramdisk")
    s.add_argument("--signature")
    s.add_argument("--cmdline", default="")
    s.add_argument("--os-version", type=lambda x: int(x, 0), default=0)
    s.add_argument("-o", "--out", required=True)
    s.set_defaults(func=cmd_pack)
    s = sub.add_parser("selftest"); s.set_defaults(func=cmd_selftest)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
