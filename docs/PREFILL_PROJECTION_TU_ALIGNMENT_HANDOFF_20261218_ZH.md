# Projection 精度与 TU 时序对齐交接

2026-12-18。工作目录 `/data/jjgong/LLM`，当前 HEAD `3562377`。参照仓库 `/data/jjgong/RISC-V-CIM-Manycore-SST`，当前 HEAD `cc1b454`。

## 可复制给新会话

> 在 `/data/jjgong/LLM` 沿用当前工作树。先读 `AGENTS.md`、本交接和 `docs/tu_base_audit/README.md`。完成 Projection 与基底 TileMC v0.2 FP16 数值、K 包和 TU 完成时序对齐。A/B 为 FP16，乘积和中间累加保留 FP32，partial-C 跨 K Tile 和窗口保持 FP32，按原接口在最终 Projection 写回边界编码为 FP16。参考基底双 lane 归约及 partial-C seed 的加入顺序。修正当前未完成的补丁和独立 golden，先逐位、逐事件通过小规模验证，再跑单层 `decode=0` 的 S512、S1024，给出有效 TTFT 和可比对照。保留既有原始实验数据与中断现场。当前工作树里的 36-cycle 常数和 `projectionDotFp32()` 只是中间状态。真实内存后端运行时须让动态链接器找到 `/local/packages/dramsim3`。

## 数值与时序口径

- 以基底 `MultiPrecisionComputeUnit::dotPackets()` 和 `peTiming.def` 为参照。FP16 每个 32-bit 包有两个 lane。FP16 乘积保留 FP32 精度，偶、奇 K lane 分别用 FP32 累加，已有 FP32 partial-C 作为 lane 0 的初值，末尾用 FP32 合并两条链。逐位对齐要复用或精确复现这个顺序，包含多个 K Tile 和 C 的保存、恢复。普通 `TileUnit<float>::dot()` 逐 K 顺序累加，与这个契约存在顺序差异。
- 以一次 TU MV 从原生启动到完成事件为时序口径。FP16 `P = ceil(active_K / 2)`，完成延迟 `T = (P−1) × 1 + 5 = P+4` cycles。K64 为 32 包、36 cycles，K128 为 64 包、68 cycles。`P+1` 是基底表记录的独立点积启动间隔能力。当前单份操作数上下文的实际再发射仍受完成、TE 回调与传输约束。历史的 62-cycle 双波间隔和 125/146-cycle Tile 启动间距是其他口径。
- 在现有矩阵广播、输入分发、端口仲裁、反压及完成 ACK 上接入。先核对普通 Native GEMM 的 `configurePrecision()`、packed A/B 和 raw C 接口是否能安全用于 Hybrid 的分组发射与重叠路径。检查精度状态的作用域、队列内命令和完成事件读取状态的时机。历史 QK/PV 和 Projection 的数值路径不同，逐入口查明 QK/PV、混合 Decode 和普通描述符 GEMM 的受影响范围。先复用已有状态、端口与存储，架构改动按 `AGENTS.md` 审批。

## 当前工作树

| 文件 | 已落盘改动及待修项 |
| --- | --- |
| [tileUnit.h](../src/sst/elements/golem/tileunit/tileUnit.h) | 增加 `projectionDotFp32()`，逐 K 单链累加，并在点积内将操作数转为 FP16。仍有旧 `projectionCus_` 状态。需要改成与基底双 lane 和 seed 顺序一致的路径。 |
| [tileUnitArrayModel.h](../src/sst/elements/golem/tileunit/tileUnitArrayModel.h) | 去除了 Projection 宿主 SIMD 分支，标量分支改为 FP32。所有 `projectionFp16Context` 赋值仍为 `false`，所以新分支当前不可达，Hybrid Projection 实际落入普通 `dot()`。单独把标志改回 `true` 仍无法对齐基底归约顺序。 |
| [real_config.py](../experiment/real_config.py) 和 [sst_config.py](../experiment/sst_config.py) | `modeledComputeCycles` 从 64 改为 36。改动作用于相应配置下的满宽 legacy fallback，包含同样走 fallback 的其他命令。需要用实际精度与有效 K 驱动时序，避免用全局 36 代替 v0.2 路径。 |

现有构建产物 `experiment/build/libgolem.so` 和 `libhybrid.so` 的时间戳为 12 月 18 日 15:20，晚于上述头文件的 15:19。没有采集到该版的数值回归结果。后续用独立 `HYBRID_BUILD_DIRECTORY` 构建，记录源码与库哈希。现场检查没有运行中的 SST 或 `cc1plus`，磁盘可用约 797 GiB。启动前重新检查空间。工作树含既有删除和未跟踪材料，沿用当前工作树，保留 `docs/tu_base_audit/` 和此前全部实验数据。

## 已有实验与故障定位

实验根目录 `experiment/results/projection_fp32_tu36_20261218/`。

| 目录 | 状态 | 可用证据 |
| --- | --- | --- |
| `s512` | SST 初始化失败 | [sst.log](../experiment/results/projection_fp32_tu36_20261218/s512/sst.log) 记录 `memHierarchy` 加载时找不到 `libdramsim3.so`，随后 `MemNIC` 查找失败并触发 SIGSEGV。 |
| `s512_retry` | 补齐库搜索路径后仿真完成。数值验证失败 | [performance.json](../experiment/results/projection_fp32_tu36_20261218/s512_retry/performance.json) 记录 **2,940,594 cycles**。 [validation.json](../experiment/results/projection_fp32_tu36_20261218/s512_retry/validation.json) 仅有 785 / 7,249 个张量逐位一致，`cache_exact=false`，最早报告的差异出现在 K/V。该运行使用了早期普通 float 路径和旧 Projection golden，只保留为诊断记录。 |
| `s1024` | 运行被中断 | [sst.log](../experiment/results/projection_fp32_tu36_20261218/s1024/sst.log) 及事件、节点数据保留。现场没有 `output.bin`、`performance.json` 或 `validation.json`，尚无可报告的 TTFT。 |

`libdramsim3.so` 实际位于 `/local/packages/dramsim3`。`readelf -d` 显示所用 `libmemHierarchy.so` 的 `DT_NEEDED` 同时包含 `libdramsim3.so` 和 `libramulator.so`，且无 `RPATH` / `RUNPATH`。`experiment/run.py` 会将仓库内 Ramulator2 与 SST 元件目录加入子进程的 `LD_LIBRARY_PATH`，DRAMSim3 目录需随运行环境传入。原出错会话的 `LD_LIBRARY_PATH` 为空。即使运行选用 Ramulator2，动态链接器仍会在加载 `libmemHierarchy.so` 时解析 DRAMSim3 依赖。加上 `/local/packages/dramsim3` 后，`ldd` 两项都能解析，S512 也实际进入仿真。

```bash
cd /data/jjgong/LLM
export LD_LIBRARY_PATH="/local/packages/dramsim3:$PWD/deps/ramulator2-2.1${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
ldd build/hybrid-elements/src/sst/elements/memHierarchy/.libs/libmemHierarchy.so
```

## 接续顺序与验收

1. 在小规模对照里复核单 K Tile、非满 K 和跨 K Tile。至少包含能区分 FP16 逐步舍入、FP32 单链和双 lane FP32 归约的输入，及非零 partial-C seed 和 C 保存、恢复。覆盖 dense Projection 与 LM Head 的 GEMV 入口。按基底比对 FP32 中间值、最终 FP16、包数和 TU 原生启动至完成事件。现有 [基底审计](tu_base_audit/README.md) 的反例可作起点。该目录的旧 `dot.cc` 引用了已改名的旧函数，照抄命令前先检查接口。
2. 同步更新独立 golden。在 [program.py](../experiment/program.py:59) 检查默认 `fp16_gemm`、原 SIMD oracle [reference_gemm.py](../experiment/reference_gemm.py) 与 `reference_gemm.cpp`。同时核对完整图中 QKV、Wo、Gate/Up/Down、LM Head、KV 和首 token 的传导。保留旧数据，用新目录生成同输入、同种子和新数值契约的 oracle。`--source` 会复用旧程序和 oracle，须先验证其精度契约。维持逐位校验与架构审计。
3. 更新 [metrics.py](../experiment/metrics.py:146) 和启用时使用的 [pipeline_trace.py](../experiment/static_prefill/pipeline_trace.py:34)。两者仍硬编码 64 cycles 或 64,000 ticks。用可追溯的模式和有效 K 核对预期值，保留旧结果的 64-cycle 验证与事件计数检查。`run_prepared()` 仅在数值校验通过后调用 `summarize_tu_utilization()`，故 `s512_retry` 没有触发这个旧断言。
4. 小规模验证通过后，使用新的同批目录跑两组 `layers=1`、`decode=0` 全图，沿用标准入口 `python3 experiment/run.py --prompt 512 --layers 1 --decode 0 --out <新目录>`，S1024 同理。若只需 TU compute 事件，可加 `--compact-artifacts`，它会缩减其他资源轨迹，进行广播、分发或边界归因时保留所需事件。计时取 `performance.json` 的 `ttft_cycles`，请求准入到首 token 写回 ACK 且所属 Manager 收到完成。每 1,000 SST ticks 对应 1 cycle。逐组核对全图逐位、KV、首 token、Down C 进展、资源归还、HBM/DMA、TU 时序与利用率。
5. 需要归因时，以同一工作负载、任务图、端口和调度策略配对。旧数值与旧时序、新数值与旧时序、新数值与新时序各自按对应 oracle 验证。历史 split+seam 的 S512 为 2,591,850 cycles、S1024 为 4,527,610 cycles，入口与策略需先核对才可计算变化。完成后记录每组使用的源码、构建、配置、oracle、路径和证据。

更早的项目进度与原始数据恢复入口见 [Prefill 研究交接](PREFILL_STATIC_DYNAMIC_HANDOFF_20261216_ZH.md) 和 [阶段结果](PREFILL_L1_PIPELINE_20261217_ZH.md)。
