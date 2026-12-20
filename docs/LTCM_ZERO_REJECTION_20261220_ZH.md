# LTCM 零拒绝配置搜索结果

本轮验收条件是全图所有 LTCM 申请路径的页拒绝、目录项拒绝和分段拒绝均为零，RTL 在 1 GHz 下通过 STA，SST 使用同一 Manager 配置和真实延迟完成回放。

## 最终配置

```text
LTCM_MODE=FULLY_PIPELINED
SINGLE_PAGE_COMMIT=1
PAGE_BYTES=4096
DIRECTORY_ENTRIES=72
SEGMENTS=4
LTCM_CAPACITY=2 MiB
PHYSICAL_PAGES=512
PIN_LIMIT=64
BATCH=16
```

72 项、4 段、4 KiB 是此前已经验证过的容量方案。S512 最高实际目录占用为 68，独立准入核算最大需求为 69，因此 72 项保留 3 项余量。96 项只作为容量对照，不作为默认配置。

RTL 仍是五级访问前端加单页提前提交旁路。Pin、Unpin、Close 和地址翻译为 5 cycles latency、II=1。单页分配为 8 cycles latency、II=9。多页分配和回收继续使用原有 FSM 及共享写回资源。

## 时序和 RTL/SST 验证

72 项、4 段、4 KiB 配置使用 Nangate45、Yosys 0.23、ABC 和 OpenSTA，目标 1 GHz。

| 配置 | Setup slack | Hold slack | TNS | 面积 |
|---|---:|---:|---:|---:|
| 72 项、4 段、快速提交开启 | +42.3 ps | +18.6 ps | 0 | 354,845.064 µm² |
| 96 项、4 段、快速提交开启 | +43.1 ps | +18.6 ps | 0 | 399,384.370 µm² |

初始 72 项映射网表为 -0.1 ps。最终脚本固定使用驱动重尺寸阈值 9，重尺寸不改变 RTL 逻辑。两种配置均完成 Verilator 回归、4,096 次不等长分段翻译、并发访问、response backpressure 和门级事件对拍。

SST replay 使用同一 `libgolem.so` 和 `libltcmtest.so`。72 项通过 5,834 events、4,806 releases。96 项通过 5,931 events、4,830 releases。

## TileMC v0.2 全图结果

使用 L1、TileMC v0.2、16 workers、4 managers、同一冻结输入、同一 HBM/NoC 配置、统一 SRAM admission、QK workspace protection 和静态布局。每个零拒绝运行均通过 bitwise tensor、KV、architecture audit、accounting closed 和完整资源排空。

| 输入 | TTFT cycles | page reject | directory reject | segment reject | Peak entries | Peak pages |
|---|---:|---:|---:|---:|---:|---:|
| S17 | 1,007,522 | 0 | 0 | 0 | 31 | 86 |
| S64 | 1,123,961 | 0 | 0 | 0 | 34 | 148 |
| S65 | 1,539,798 | 0 | 0 | 0 | 35 | 180 |
| S65-H1024 | 757,862 | 0 | 0 | 0 | 31 | 116 |
| S256 | 1,776,732 | 0 | 0 | 0 | 41 | 312 |
| S512 | 2,475,920 | 0 | 0 | 0 | 50 | 488 |
| S1024 | 4,807,388 | 0 | 0 | 0 | 54 | 464 |

零拒绝通过三种独立计数核对。Manager 的 `capacity_misses`、`directory_misses`、`segment_misses` 均为零，`trace.csv.admission.csv` 中 `pages`、`directory`、`segments` 结果均为零，SST `LTCM_FFN` 计数中的 joint rejection 也为零。DMA trace 的 page、directory、segment cycles 均为零。

S1024 开启 residual directory sharing 后仍为零拒绝，TTFT 为 4,763,846 cycles。它比未开启 sharing 的 4,807,388 cycles 低 43,542 cycles。

此前 64 项、8 段的全量 Gate/Up 驻留方案虽然 TTFT 可达到 5,601,473 cycles，但存在 618,170 次页拒绝。这个结果不能作为零拒绝配置。

## 重要限制

零拒绝配置通过了本轮支持形状的完整 L1 Prefill。它通过减少 Gate/Up 驻留候选来消除拒绝，并把部分输出改走真实 HBM 路径。它不是在不改变驻留策略的情况下“免费消除拒绝”。HBM 流量、驻留率和计算利用率需要与原策略分别比较。

## 证据

- `docs/LTCM_ZERO_REJECTION_RESULTS_20261220.csv`
- `experiment/results/ltcm_zero_20261220_01/`
- `experiment/rtl/ltcm_manager/map_timing.sh`
- `experiment/static_prefill/ltcm_zero.py`
- `experiment/rtl/ltcm_manager/replay_ltcm_mode.sh`

实验原始目录、VCD、网表、SST 日志和历史结果均保留，没有删除实验数据。

## Attention headroom 消融

在零拒绝配置上重新运行 S1024，分别设置 Attention directory headroom 为 8、12、16。三组均为 3,840 条 continuation、3,840 条本地交接、consumer HBM bytes 为 0、页/目录/分段拒绝均为 0，TTFT 均为 4,807,388 cycles。因此在当前零拒绝、6 对 Gate/Up 驻留策略下，headroom 8/12/16 没有形成可观测差异，Attention 已被当前固定图和准入保护限制，继续调这个参数不会提高 SRAM 利用率。

下一步应改为按 Attention 对象的消费者时间做选择，而不是继续调统一 headroom。需要区分 `.out`、P、scale、score、PV 和 `.old`，记录每个对象的 reserve、写 ACK、首个 reader、最后 reader、close 和 HBM fallback，之后只允许预计能在消费者 ready 前完成且不挤占 Down C 的对象驻留。
