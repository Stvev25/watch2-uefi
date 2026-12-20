# OnePlus Watch 2（SW5100 / monaco）UEFI 移植方案

> 版本：stage 0（可行性 + 脚手架）
> 目标设备：OnePlus Watch 2 `OPWWE231`（2R 同平台），Qualcomm Snapdragon W5+ Gen 1，平台代号 `monaco`，Wear OS 5 / Android 14

---

## 1. 先说结论

**能搞，而且比手机上做 UEFI 简单的地方在于：这块表的 bootloader 已经可以解锁。**
难点不在 EDK2 本身，而在三件事：

1. **有没有调试输出**（串口测试点，或者能被 halt 的调试通道）。没有它，UEFI 移植等于闭眼改代码。
2. **平台参数从哪来**（GIC / timer / DDR / PMIC / 显示初始化序列），这些 Qualcomm 不会公开。
3. **砖了怎么救**。这块表**没有 `fastboot boot`**，每次试错都是真刷分区。

---

## 2. 设备事实（已核实）

| 项 | 值 |
|---|---|
| SoC | Snapdragon W5+ Gen 1，平台 `monaco`；另有 BES2700 MCU 跑 RTOS（独立 4GB eMMC） |
| 系统 | Wear OS 5 / Android 14，系统版本形如 `A.192.260910` |
| 内存/存储 | 2GB RAM + 32GB |
| boot 分区 | 96 MiB，header v4，内容是未压缩的 arm64 `Image`（stock 约 44 MiB） |
| init_boot | 8 MiB，header v4，gzip 的 initramfs（split-GKI，里面没有 kernel） |
| vendor_boot | 96 MiB，header v4，含 vendor ramdisk、dtb、GKI 模块 |
| recovery | 68 MiB，header v4 |
| 解锁 | `fastboot flashing unlock` 可用；Developer Options 里没有 OEM unlocking 开关，需先把 `sys.oem_unlock_allowed` 置 1 |
| 已知限制 | **没有 `fastboot boot`**；`fastboot flash recovery` 刷坏后可能再也进不去 fastboot（已有实例） |

内核源码树（上一轮分析的那份）对应 `OPWW234_11_A.30`，`msm-5.4` + GKI，`drivers/clk/qcom/gcc-monaco.c`、`dispcc-monaco.c` 这些文件就是这块平台的脚印。

---

## 3. 启动链：我们只能改最后一跳

```
PBL (ROM)  →  XBL (Qualcomm UEFI, 签名)  →  ABL (签名, 内含 LinuxLoader.efi)  →  boot.img header v4  →  kernel
                                                     ↑
                                              我们插在这里
```

- `xbl` / `abl` 都是签名分区，改不了。刷自编译 XBL 需要过 secure boot，现实上不可能。
- `ABL` 是 UEFI 应用（CodeAurora 上有源码），它按 boot header 把 kernel 读进内存然后跳过去。
- 所以路线只有一条：**把自己的 UEFI 固件伪装成"内核"，占掉 boot 分区**。这就是 Renegade Project 在骁龙 845 手机上做的事。

```
三种路线对比
A. Payload 替换 boot 分区     不改任何签名分区，可回刷           → 选它
B. 刷自编译 XBL              需要破 secure boot                 → 不可行
C. Android 里跑 UEFI 应用     只是玩具，碰不到固件层             → 没意义
```

---

## 4. 技术路线：用 PrePi 架构，不要从零写 SEC/PEI

EDK2 里 `EmbeddedPkg/PrePi` 就是为"被别的 bootloader 当 kernel 拉起来"设计的：
入口时 MMU 关、cache 关、`x0` 传 DTB 指针，PrePi 负责自解压/重定位 → 拉起 DXE Core → 后续一切照常。

现成最接近的模板是 **`ArmVirtQemuKernel.dsc`**（AArch64，PrePi 架构，可被 `-kernel` 直接加载），
把它当骨架，替换四样东西：

1. `ArmPlatformLib`：内存映射（DRAM base/size）、主核判断
2. `SerialPortLib`：Qualcomm GENI SE UART（不是 PL011），基址要实测
3. GIC / generic timer 的 PCD（基址、`CNTFRQ`）
4. 重定位相关：v4 header 里没有 `kernel_addr`，加载地址由 ABL 决定 → 固件必须是位置无关、能自搬移的

**不要**第一天就去写完整的 DSC/FDF。先把模板在 QEMU 里跑通，再逐个替换，出错时才知道是哪一层的问题。

---

## 5. 里程碑（每阶段都有验收标准）

### M0 情报与退路（0.5–1 天）
- `fastboot getvar all` 存档（当前槽位、分区表、是否 A/B）
- 全分区 dump，至少 `boot / init_boot / vendor_boot / xbl / abl / devinfo`
- **做一次"无害改动"的刷写验证**：给 cmdline 加一个字节再刷回，确认能正常开机、能回刷 stock
- 验收：能明确回答"刷坏 boot 之后，我怎样回到 stock"

### M1 打通"看得见"的通道（1–3 天，卡点）
- 拆机找 UART 测试点（TX/RX/GND），115200 8N1；Qualcomm 平台一般有
- 备选：内核里有 `drivers/oplus/dap_swd`，暴露 `/dev/swd`，ioctl 支持 halt / reset / 读写内存 —— 这是一条**能 halt CPU、直接读内存**的调试通道，配合 sensorhub 走 SWD。能不能用它调试 AP 侧，需要实测
- 备选：ramoops/pstore，从 Android 侧读上次启动的日志
- 验收：能看到任意一行自己打印的字符

### M2 Hello UEFI（约 1 周）
- ArmVirtQemuKernel 改名/裁剪，串口先打 `Hello from Monaco`
- 顺带打印 DTB 地址、内存映射、`CNTFRQ_EL0`、当前 EL
- 打成 boot.img v4（`tools/bootimg.py`），`fastboot flash boot`
- 验收：串口出现自己的输出，且能从 UEFI 里正常 `reset`

### M3 平台化（2–4 周）
- 异常向量、MMU/cache 属性、GIC 初始化、timer 中断
- DDR 频率/PMIC 电压：payload 阶段 ABL 已初始化过，但睡眠/降频路径要自己接
- 验收：UEFI 能稳定跑、能进 Boot Manager 菜单

### M4 存储与外设（数周）
- 确认存储是 UFS 还是 eMMC（决定 UEFI 里用哪个驱动）
- 分区读写、USB（如果有可用口）、按键/表冠（`pat9125` 光学传感器走 `REL_WHEEL`）
- 验收：能从 boot 分区读出一个文件

### M5 显示（数周）
- MDSS + DSI panel；panel 初始化序列从 stock 内核的 panel driver 或 ABL 的开机 logo 反推（既然 ABL 能显示充电图标，说明 DSI 初始化在 ABL 里有现成的）
- 先点亮纯色，再接 GOP/SimpleFB
- 验收：屏幕能显示 UEFI 画面

### M6 引导其它系统
- UEFI Shell、加载 EFI 应用、Linux EFI stub（需要 ACPI 或 DT）
- 验收：从 UEFI 引导一个非 Android 的 payload

---

## 6. 打包与刷写细节

- boot header v4：`header_size` 1580/1584（v4 为 1584），page 4096，header 后跟 **4096 字节签名块**，再是 kernel/ramdisk
- v4 **没有 `kernel_addr`**：加载地址由 ABL 决定，固件必须支持重定位
- cmdline 只有 1536 字节
- **没有 `fastboot boot`**：只能 `fastboot flash boot xxx.img`，失败就靠 M0 的退路
- 只动 `boot`；`init_boot` / `vendor_boot` / `recovery` 保持原样，减少变量
- 刷之前先确认有没有 A/B 槽（`fastboot getvar current-slot`），刷错槽等于刷了个寂寞

---

## 7. 红线

1. 不碰 `xbl` / `abl` / 分区表 / `devinfo`
2. 不重新上锁（`fastboot flashing lock`），锁回去可能再也解不开
3. 电池小，长时间挂 fastboot 记得供电
4. 每次刷写前把当前分区完整读出来（`fastboot fetch` 或 root 下 `dd`），不要依赖"我记得原样"

---

## 8. 需要你提供的东西（决定这件事能不能往下走）

| 材料 | 用途 |
|---|---|
| `fastboot getvar all` 输出 | 分区表、槽位、版本、安全状态 |
| 全分区 dump（至少 boot/init_boot/vendor_boot/xbl/abl/devinfo） | 反推 ABL 的加载行为、header 细节、DTB |
| 拆机照片 / 测试点位置 | 找 UART，决定 M1 可行性 |
| 能否进 EDL、有没有对应 firehose | 最终救砖手段 |

没有 UART 也没有 EDL 的话，我建议**不要开始**：任何一次刷写失败都可能变成一块砖。

---

## 9. 参考资料

- Renegade Project：把 EDK2 伪装成 Linux 内核，由 ABL 加载（edk2-msm 的思路）
- Qualcomm ABL 里的 `LinuxLoader.efi`（CodeAurora 有源码）
- EDK2 `EmbeddedPkg/PrePi`、`ArmVirtPkg/ArmVirtQemuKernel.dsc`
- OnePlus Watch 2 的 root / 分区备份 / 启动链逆向工作（sn0wbite 项目，XDA）
- Nura Wiki 上的设备页（分区尺寸、header v4、`fastboot boot` 不支持、刷 recovery 变砖的记录）
