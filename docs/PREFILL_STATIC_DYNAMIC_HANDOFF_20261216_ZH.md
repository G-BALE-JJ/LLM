# Prefill 交接｜编译期静态规划、LTCM 动态分配与流水重叠

**2026-12-19 更新**　S1024 的 B5/B6 已在相同 HBM 末行输入下复跑。B6 的 TTFT 比 B5 多 21,487 cycles，差值主要出现在 LM Head。下一轮使用固定末行路径的留出输入。以下 12 月 18 日更新记录了 v0.2 基线及七形状对照。[统一 LM 输入路径报告](PREFILL_V02_FFN_COMMON_LM_ROUTE_20261219_ZH.md)

**2026-12-18 更新**　先读 [v0.2 单层 77 组结果](PREFILL_V02_PIPELINE_20261218_ZH.md)和[校准基线](PREFILL_PROJECTION_BASELINE_20261218_ZH.md)。后文 12 月 17 日的计算时序、配置、磁盘快照和会话建议已过时。最新对照和 77 组节点文件保存在 experiment/results/v02_pipeline_20261218_01，未获删除授权。优先使用现有轨迹，保持原同步依赖及 TU 架构。

**最新归档更新**　[295 组实验的无损归档和恢复命令](PREFILL_ARTIFACT_REVIEW_20261217_ZH.md)。部分运行的程序镜像、输出、参考、驻留观测和日志已移入归档，原路径缺失时先查清单。保留整个 compact_review_20261217_01 目录。下文早期空间与保留记录为历史快照。

**2026-12-17 清理后更新**　[第三批节点清理记录与恢复命令](PREFILL_NODE_CLEANUP_20261217_ZH.md)覆盖 100 组中的 94 组。已释放 109.09 GiB，清理后可用 158.45 GiB。下文原始保留状态及余量为实验完成时快照。完整节点复查前需按清单恢复。

**交接更新于 2026-12-17，工作目录为 `/data/jjgong/LLM`。** [ICCAD 路线图](ICCAD_PREFILL_RESEARCH_ZH.md)阶段 2 已完成跨组复核，阶段 3–4 已完成首轮受限 FFN 规划和留出实验。新一轮 [100 次完整运行](PREFILL_L1_PIPELINE_20261217_ZH.md)的稳定收益来自 LM 权重页对齐与现有直达，七形状等权 TTFT 几何平均降低 10.41%。B6 协作规划相对 B5 十对五胜五负，未采用。当前没有改标准配置，也未确立整机论文基线。

## 可直接复制给新会话

> 在 /data/jjgong/LLM 继续单层完整纯 Prefill 优化。先读 AGENTS.md、本交接文档、docs/PREFILL_L1_PIPELINE_20261217_ZH.md 和 docs/ICCAD_PREFILL_RESEARCH_ZH.md 的阶段记录。固定 TU、端口、时序、精度和原同步依赖。用户已明确暂不增加同步依赖，优先现有调度和布局优化，关键机制须经用户审批。先用已有轨迹核对 LM 权重页对齐和 B5/B6 差值。关注组间争用、最晚完成路径和 Down 的同窗 B 抵达、部分和换列。不要只优化组内累计时间。完整 Vanadis 调度成本暂缓。保留工作树和原始实验数据。归档后剩余磁盘约 836 GiB，启动新运行前逐项估算容量，禁止自动清理。

## 一、已完成与尚未完成

|事项|状态|已有证据与剩余工作|
|---|---|---|
|离线任务图编译、依赖与生命周期|已完成初版|[编译器](../experiment/static_prefill/compiler.py)和[图检查](../experiment/static_prefill/graph.py)已生成真实任务、读者、交换和 Tile 计划。私有 B 链只证明可复用性，**未绑定**跨任务物理工作区。|
|Attention 输出、Q 布局、QKV/RoPE、Norm、FFN 分块、末行与词表|已完成首轮消融|[历史两层 119 组](PREFILL_STATIC_DYNAMIC_RESULTS_20261216_ZH.md)已验证，选定组合已迁移到单层。并非所有旧变换都在单层逐项重测。|
|阶段 1 单层对照、TE/TU 排程和 N 窗重叠|已完成|[52 组报告](PREFILL_TU_L1_20261217_ZH.md)与[结果表](PREFILL_TU_L1_20261217.csv)。62 cycles 分解已由逐命令实测确认。split+seam 是对照候选，短序列存在退化。|
|阶段 2 共享组与写回|已复核并跨组验证|[原 49 组报告](PREFILL_OVERLAP_L1_20261217_ZH.md)和[配对差值](PREFILL_L1_COHORT_20261217.csv)。剔除原样本后 5/14 个组与路径组合出现翻转，17/28 个 TTFT 方向预测正确。|
|流水与 LM 尾段|已完成现有数据路径首轮优化|[按核交互时间线](PREFILL_L1_TIMELINE_20261217.html)。LM 权重页对齐加直达最稳定。Down 已分离同窗连续 K、同 K 窗换列和跨 K 窗的间隔。C 存取和回调尚未完全分开。|
|阶段 3–4 资源模型和规划器|首轮受限动作已实现|[规划器](../experiment/static_prefill/ffn_planner.py)、[同预算全图增量](PREFILL_L1_PLANNER_20261217.csv)。检查单读者第五对的页和目录预算，比较 B3 至 B6，含穷举、简化排序与留出输入。缺多窗口、跨组共享服务预测及更多留出验证。|
|阶段 5 目标软件执行与接口|按用户决定暂缓|[控制审计与恢复条件](PREFILL_STATIC_CONTROL_20261216_ZH.md)已记录隔离 RV64 实测。Guest 只提交和等待整请求，逐对象操作尚未闭环。差量描述符和未经校准的 Persistent 绑定继续停用。|
|阶段 6–7 联合 DMA 与论文验证|未完成|已测直达、页对齐和两种留出。仍缺固定驻留下的按需、固定距离、消费者驱动 B7 对照，B0–B2 和更广泛的输入、容量与成本验证。|

## 二、当前可比较的结果

所有新纯 Prefill 均用 **layers=1、decode=0**，从请求准入到首 token 写回 ACK 且所属 Manager 收到完成。包含 Final RMSNorm、完整 LM Head 和 argmax。直接读 performance.json 的 ttft_cycles，1,000 SST ticks 为 1 cycle。禁止跨层数折算。下表为单层 S1024，同一硬件与数值契约。

|方案|TTFT cycles|用途|
|---|---:|---|
|joint+role，原双波 wave|4,726,330|首轮排程参照|
|split+seam，即原路径 base|4,527,610|后续固定排程的配对起点，TU 利用率 21.846%|
|base 加 dma|4,401,435|现有 persistent_weights 从 1 切到 2。七形状等权几何平均耗时降低 3.66%，S256、S512 退化。|
|leader+peer+dma|4,380,015|按已观察到的 Worker 12/13 选组，仅为诊断样本，禁止把固定编号当成通用方案。|
|权重仅移址，原路径|4,498,029|LM 权重页内偏移仍为 2,048 B|
|权重页对齐，原路径|4,265,549|仅重定位只读 LM 权重，任务数与同步依赖不变|
|权重页对齐加直达，B3|4,244,495|下一轮强对照，保留手写驻留，未更改默认值|
|同样布局和直达，B5 / B6|4,245,977 / 4,258,755|B6 比 B5 多花 12,778 cycles|

原双波的典型间隔 62 cycles 含 39 广播、17 分发和 6 控制。split 将典型 Tile 启动周期从 146 降至 125。页对齐加直达与 base 的 LM 首发均为 3,586,812，HBM 均为 1,636,083,204 B。LM 跨度从 939,495 降至 656,396，第一批最长写回从 304,656 降至 13,957 cycles。读写仍过实际端口和 ACK。其他形状的 LM 可与尚未退休的 Down 竞争，不能只按算子顺序归因。

## 三、下一轮按此顺序推进

1. **优先复核与利用现有证据。** [100 次新运行汇总](PREFILL_L1_PIPELINE_20261217.csv)和[全图报告](PREFILL_L1_PIPELINE_20261217_ZH.md)已核对 2,218,164 个张量、1,312 笔 C 保护和 172,032 块读写 ACK。末段权重的逻辑地址目前有空洞，需在不改变其他资源下评估更紧凑的预布局。保持只读内容逐字节可逆，复核各形状不同的 HBM 分片。
2. **重估协作目标。** 先在 [B5/B6 逐组预测](../experiment/results/ffn_plan_l1_20261217_01/verified/final/prediction.csv)上检验组间争用与最晚完成路径。简化模型用两核成对排序即可达到小图穷举最优，不能声称 DP 有独立收益。用相同布局、相同动作、相同预算比强规则。保留原有单读者和双读者语义。KV4 和 S128 已作首轮留出，后续调参后须另留新输入。
3. **减少暴露的流水空档。** [Down 全部边界](../experiment/results/cohort_l1_20261217_01/operands/down_summary.csv)中 S1024 同窗 B 额外间隔合计 623,440 worker·cycles。1,984 次同一 K 窗换列全空闲合计 682,650 worker·cycles，另有 48 次跨 K 窗。先从已存在的权重槽、读序、C 保存与恢复轨迹检验可隐藏的部分，避免重复计时。不得增加同步依赖或 TU 操作数上下文。
4. **证据边界。** 目标处理器的整图扫描与调度成本尚未闭环。所有新机制均先明确状态、端口、竞争、反压、回退和完成语义，关键改动先审批。正式评测需保持全图逐位、KV、首 token、Down C 进展与资源归还校验。保留失败样本和对照，更新路线图。

## 四、工程现场和安全边界

- 当前 HEAD 为 `abcf67a`，有大量既有修改、未跟踪源码和历史删除。**新会话必须沿用当前工作树**。不要 reset、clean、覆盖或只按 HEAD 重建。最新实验依赖本机忽略目录中的冻结库和输入。交接检查时未发现运行中的 sstsim.x，归档后剩余约 836 GiB，启动前重查。
- 本轮[复跑入口与限制](PREFILL_L1_PIPELINE_20261217_ZH.md)覆盖 `cohort_l1_20261217_01`、`lm_columns_l1_20261217_01`、`lm_weight_l1_20261217_01`、`ffn_holdout_l1_20261217_01`、`ffn_plan_l1_20261217_01/verified` 和 `ffn_page_l1_20261217_01`。跨组及规划器用最终 final 表。9 个中断目录保留在规划器父目录。窗口化 GM/HBM 诊断另见 `lm_hbm_l1_20261217_01/final`，仅用于归因。完整证据见 [summary.json](../experiment/results/l1_pipeline_20261217_01/summary.json)。
- [单层入口](../experiment/static_prefill/tu_l1.py)生成图和输入。[上轮实验入口](../experiment/static_prefill/overlap_l1.py)默认读取 tu_l1_20261217_01 的 graphs、inputs、runs 和 build_seam，检查源与库哈希。[审核入口](../experiment/static_prefill/overlap_analysis.py)要求运行目录全部完成。前一轮 49 组看 final，screen、verified 为中间快照。历史 campaign.py 使用两层冻结图。普通 run.py 的默认管理策略也与本轮不同。
- 固定每 Worker 64 TU、每 TU 单份 A/B、2 MiB LTCM、4 KiB 页、72 项、最多 4 段、1R/1W 各 256 B/cycle、16 DMA 在途。保留实际 NoC/HBM、TE 私有 C、FP16、在线递推、K 顺序及 KV 语义。Down 首窗前保证 C、目录与需求 DMA，借用须能独立归还。只用已有接口和资源。任何关键机制改动先报批，当前禁止用 TU 架构变更优化。
- [12 月 16 日保留记录](PREFILL_STATIC_ARTIFACTS_20261216_ZH.md)已由[12 月 17 日清理记录](PREFILL_NODE_CLEANUP_20261217_ZH.md)更新。实查两层 119 组与上一轮单层 49 组的 runs 下节点文件均已清理，TU 单层 52 组保留 120 个节点文件。普通轨迹分析不需恢复。单节点诊断按 inventory 和保留的 program.bin、output.bin 恢复到新目录并核对哈希。旧报告中的清理前余量和保留说明仅为当时快照。此前清理授权已执行完毕。原始数据、日志、压缩件、中断现场和硬链接按 [AGENTS.md](../AGENTS.md) 保护，批量删除须重新列明范围并获确认。

### 首次只读检查

```bash
cd /data/jjgong/LLM
git status --short
df -h .
ps -C sstsim.x -o pid,etimes
head -40 AGENTS.md
tu=experiment/results/tu_l1_20261217_01
ov=experiment/results/overlap_l1_20261217_01
wc -l "$ov/final/summary.csv" "$ov/final/pair12.csv"
cat experiment/results/l1_pipeline_20261217_01/summary.json
cat experiment/results/ffn_page_l1_20261217_01/final/comparison.csv
sha256sum "$tu/build_seam/libhybrid.so"
python3 - <<'CHECK'
import json
from pathlib import Path
root = Path('experiment/results/overlap_l1_20261217_01/runs')
for case in ('s1024-base', 's1024-dma', 's1024-leader+peer+dma'):
    p = root / case
    cfg = json.loads((p/'manifest.json').read_text())['config']
    assert (cfg['layers'], cfg['decode']) == (1, 0)
    print(case, json.loads((p/'performance.json').read_text())['ttft_cycles'])
CHECK
```

已核对 libhybrid.so 的 SHA-256 应为 `d899627a4b6524f91c39e73f17176c396fcb339fcb59d3cf22dfba5acb82252e`。其余库见[构建记录](../experiment/results/tu_l1_20261217_01/final/libraries.json)。先查已有表和日志，确需新仿真时按[复现命令](PREFILL_L1_PIPELINE_20261217_ZH.md)选独立新目录，先估算保留空间。本轮含共享输入和中断现场的目录合计约 360 GiB。仅补缺失项，避免重写旧结果。

---

<details>
<summary>历史材料｜以下为早期两层分析、当时的待办和旧命令，当前进度及执行顺序以上文为准</summary>

## 2026-12-17 研究优先级｜跨算子统一解决阵列编程与计算的串行约束

**当前阶段固定 TU 硬件架构。** 保持每 Worker 64 个 TU、每个 TU 一份矩阵和输入上下文，以及现有端口、带宽、编程时序和 MAC 完成语义。排除 TU 双缓冲、新增锁存或旁路、扩展端口及修改 TU 控制逻辑。仿真中也不得提前覆盖在用操作数或人为缩短服务时间。下文历史方案涉及 TU 改动时，以此约束为准。

**P0 原始计划，首轮结果见文首。** 按用户决定，将阵列编程与 MAC 计算的串行约束作为 TE/TU 共性问题处理。先在共享执行路径上明确操作数何时可覆盖、传输端口如何仲裁、计算何时能启动，再统一评估调度方案。FFN 提供了可复核的实例。62 cycles 是当前 FFN 配置下的典型间隔，其他算子的间隔和主导瓶颈仍需实测。

|执行路径|需要对照的算子|重点区分|
|---|---|---|
|[ReuseWindowGemm](../src/sst/elements/golem/attention/reuseWindowGemm.h#L630)|Q/K/V、Wo、Gate/Up、Down|连续 Tile 的编程间隔、分组错峰、窗口切换与部分和保存恢复|
|同一 GEMM 路径的 Attention 短任务|QK、PV|单任务首发准备和输出排空、任务间 Softmax 依赖及 LTCM 授权等待|
|[ParallelNGemv](../src/sst/elements/golem/hybrid/parallelNGemv.h#L191)|LM Head|不同 TU 的编程与计算能否交错、单行并行度及权重供给|

统一验证时，按 Worker、TU 组和任务关联 B 编程、A 分发、MAC 启停及完成回执。分别统计同一 TU 的覆盖限制、不同 TU 的端口竞争和上游数据未就绪时间，避免把重叠等待重复计入。先比较已有调度方式，按算子解释收益与退化，以同构建完整 Prefill TTFT、数值一致性和 Down C 进展决定取舍。本次仅记录方向，涉及关键机制或硬件变更仍须另行审批。

## 2026-12-17 追加交接｜FFN 阵列编程和计算为何串行

**下一步优先查同一 Worker 相邻 Tile 之间的 62 cycles。** 12 月 16 日的编译、接口审计和 119 组全图验证已完成，原任务说明保留在本文后半部分。当前用 [S1024 joint+role](../experiment/results/prefill_static_dynamic_20261216_01/runs/s1024-joint+role/) 做诊断，纯 Prefill TTFT 8,106,237 cycles，TU 平均计算利用率 24.354%，DMA 页拒绝为零，仍有 105 次其他页拒绝。只读复核已有轨迹及对应代码，未改运行时、硬件、默认策略或重跑 SST。Vanadis 逐任务开销按用户决定暂缓。

### 先分清低利用率发生在哪里

[连续里程碑](../experiment/results/prefill_static_dynamic_20261216_01/complete/stages.csv)中，两层 FFN 共 4,422,705 cycles，占 TTFT 54.56%。按原生 TU MAC 区间与里程碑求交，第一、二层 Attention 利用率为 13.34%、12.38%，FFN 为 35.83%、35.31%。单独按两层首 QK 派发到最后一次 Online Update 退休统计，Attention 核心为 4.27%。LM Head 从首个 logits 任务派发到最后一个退休共 612,093 cycles，利用率 0.65%。这些算子区间会重叠。全图复算得到 2,021,564,416 TU·cycles，与 [tu_utilization.json](../experiment/results/prefill_static_dynamic_20261216_01/runs/s1024-joint+role/tu_utilization.json) 一致。

只看 1,056 个 Gate、Up、Down GEMM 各自的派发至退休区间，按每项 64 TU 的容量加权，40.60% 在计算，44.21% 是同一任务相邻 Tile 间该 Worker 的 64 个 TU 全空闲，12.69% 是两组错峰产生的未用容量，余下约 2.5% 在首发前、末次计算后及派发回执中。GEMM_WINDOW_FLOW 里的 wait_b_dma、wait_b_gm、wait_a 分别占上述任务时长的 1.36%、1.71%、0.08%。这些是调度器显式等待，可和 MAC 重叠。wait_array 约 39% 时经常正有 TU 在算，不能加到空闲时间中。即使 B 已经从 HBM 到了 LTCM，仍要完成阵列编程。

### 62 cycles 的可核对分解

每个 64×64×64 Tile 广播一次 B，A 按两组各 32 个 TU 分发。两组 MAC 各持续 64 cycles，第二组总比第一组晚 20 cycles 启动。以 Worker 0 的 Gate 任务 25928 为例，原生请求 10305、10306 分别于 2,095,953、2,095,973 启动，第二组于 2,096,037 结束。下一块首组请求 10307 于 2,096,099 启动，差值正好 62 cycles。典型首组到下一首组为 146 cycles，计算利用率为 64/146 = 43.84%。20 cycles 的错峰已计入 146，不能再算进 62。

|从上一块第二组 MAC 结束算起|cycles|依据|
|---|---:|---|
|完成通知到 GEMM 调度器|1|TE 的完成回调延迟，返回后 remaining_ 归零|
|B 命令发射和广播|1 + 39|8,192 B，入口 256 B/cycle，1 个启动周期、32 个数据周期、6 级二叉扇出到 64 个 TU|
|B 完成到第一组 A 命令提交|1|完成回调安排下一步，由调度器 tick 推进|
|A 命令发射和分发|1 + 17|32×64×2 = 4,096 B，启动 1 加传输 16|
|A 完成到 launch 提交，再到 MAC 启动|1 + 1|一次调度衔接和一次 TE 命令发射|
|合计|62|39 广播、17 分发、6 个控制及衔接周期|

**证据边界。** 本轮保留了 MAC 原生事件和任务汇总。62 和 20 是实测间隔，39 和 17 由端口模型计算，6 的细分按无阻塞路径的回调和 tick 顺序推导，尚缺逐命令时间戳独立确认。任务 25928 的 group_program 为 10,240 cycles，除以 256 次广播得到 40，与 1 + 39 一致。16 个 Worker 全图阵列统计的广播、分发入队拒绝均为零，这不能排除排队。参见 [GEMM 状态机](../src/sst/elements/golem/attention/reuseWindowGemm.h#L630)、[TE 发射与回执](../src/sst/elements/golem/tileengine/tileEngine.h#L2334)、[端口服务公式](../src/sst/elements/golem/array/computeArray.h#L734)和 [Worker tick 顺序](../src/sst/elements/golem/hybrid/hybridRuntime.cc#L5159)。

### 哪些间隔有额外等待

复核时按 [任务轨迹](../experiment/results/prefill_static_dynamic_20261216_01/runs/s1024-joint+role/trace.csv.tasks.csv) 的 task ID 对应 program.bin 输出 Tensor，在同 Worker 的 worker_start_cycle 至 worker_end_cycle 内匹配 [sst.log](../experiment/results/prefill_static_dynamic_20261216_01/runs/s1024-joint+role/sst.log) 的 array/compute，按 start_tick 排序。每 1,000 ticks 为 1 cycle。校验每条 client=32、历时 64 cycles，连续两条配成一个 Tile。同一任务内用下一对首组开始减当前对末组结束，每第 32 块之后另列边界，排除跨任务间隔。

|两层合计|窗口内次数|其中恰好 62|窗口内平均 cycles|每 32 块边界次数|边界平均 cycles|
|---|---:|---:|---:|---:|---:|
|Gate|126,976|122,279|65.07|3,584|235.15|
|Up|126,976|123,553|63.38|3,584|230.58|
|Down|126,976|123,786|63.22|4,064|343.98|

共 393,216 个 Tile，392,160 个任务内间隔，最短 62，平均 69.88 cycles，369,618 个恰好 62（94.25%）。每 32 块边界只占 2.86%，却贡献超出 62 的 3,090,741 worker·cycles 中的 2,370,722（76.70%）。Gate/Up 要切换输出列块，Down 还涉及部分和与 A 窗口，须分别核对 drain、restore、输出 ACK 和下一窗口就绪。不能把边界差额全部归给 HBM，也不能直接当作 TTFT 收益。

### 现有硬件能重叠到什么程度

1. **同一 TU 不能提前覆盖下一块 B 或 A。** 16 个 Worker 都报告 operand_banks=1、matrix_contexts=64、input_contexts=64。每 TU 各有一份矩阵和输入。模型在 [MAC 完成事件](../src/sst/elements/golem/tileunit/tileUnitArrayModel.h#L174) 才调用 [computeBank](../src/sst/elements/golem/tileunit/tileUnitArrayModel.h#L719) 读取当前内容，[非零 bank 被拒绝](../src/sst/elements/golem/tileunit/tileUnitArrayModel.h#L1006)。一次广播覆盖两组，所以 programB 必须等两组完成。四个 LTCM 权重槽可以预取，无法替代 TU 内的第二份操作数。不能利用 SST 在传输末尾才写宿主数组的实现细节，让传输提前穿过同一 TU 的计算期。
2. **不同 TU 组可尝试交错。** [已有开关](../src/sst/elements/golem/attention/reuseWindowGemm.h#L180)中 SCATTER_WAVE=1 强制两组。关掉它并令 ARRAY_GROUPS=2 后，第一组可在第二组计算时独立编程，但每块需两次 32 路 B 广播。单个 [阵列传输端口](../src/sst/elements/golem/array/computeArray.h#L926) 的 B+A 服务需求从 39+2×17=73 升至 2×(38+17)=110 cycles。增加的服务量和组间可重叠量需配对实测。若关掉 SCATTER_WAVE 且 ARRAY_GROUPS=1，则一次 64 路 A 分发需 33 cycles。按相同无阻塞口径首组间隔估计为 64+39+33+6=142 cycles，较 146 仅少 4，尚未实测。
3. **建议先核对逐命令轨迹。** 用原配置短区间同时记录 TE command_queue、array_compute、matrix_broadcast、input_scatter、输出读取，核对 62 的细分和超长边界。再比较默认、单组、独立双组三种已有排程。开关影响所有合资格 GEMM，需单列 QKV、QK/PV、Wo 的变化并以同构建全图 TTFT 评价。必须保持 K 顺序、FP16、末读写 ACK、原端口及 Down C 进展。若现有分组无法缩短稳定间隔，优先优化每 32 块边界的输出排空、部分和保存恢复和下一窗口数据准备，记录现有硬件下仍无法隐藏的延迟。

## 2026-12-16 原始交接（以下为历史任务与对照）

工作目录 `/data/jjgong/LLM`。原交接时上一轮 FFN 的 25 组实验已经结束，后续验证结果见文首链接。

## 1. 历史任务（已由文首进度表替代）

在现有硬件上，优先减少 LTCM 拒绝、提高有效数据复用、减少 HBM 往返，并降低完整纯 Prefill 的 TTFT。先做可离线验证的前端变换和控制接口审计。**第一项实现选 Attention 最终拼接的分布式映射**，同时建立原始依赖与存储生命周期检查，继而验证直接写最终布局、FFN 窗口、QKV 和尾段流水的交互。用全图结果选择方案。

用户确认采用静态规划加动态分配。9M 是历史性能参照，允许精确建模带来额外延迟。优先保证架构真实性、数值语义与 Down C 进展。差量任务描述符已暂停。新增硬件须先说明必要性、现有方案、成本及验证计划，取得用户明确同意后才实施。已同意的研究方向只授权现有架构内的工作。

### 开始前先做只读检查

从项目根目录执行。交接时 HEAD 为 `fd146a6`，工作树有大量既有改动、未跟踪源码和历史删除记录。当前工作树和已加载库的哈希比 HEAD 更能说明实验版本。保留现场，避免覆盖既有改动。

```bash
pwd
git status --short
df -h .
du -sh experiment/results/ffn_early_20261216
head -50 AGENTS.md
cat experiment/results/ffn_early_20261216/complete/summary.csv
```

交接时磁盘可用约 **45 GiB**。先估算每次运行的初始化镜像、输出镜像、日志、临时文件及保留总量。可先进行已有轨迹分析、小型离线图测试和代码实现。旧脚本有固定 OUT、已有结果跳过、独占建日志及原目录重写行为。给本轮创建独立输出和构建目录，例如 `experiment/results/prefill_static_dynamic_<日期>_<批次>/`。历史 program、golden、计划和初始化镜像可能有硬链接，修改前使用独立副本。

**数据保护优先。** [项目指引](../AGENTS.md)开头和用户最新指令要求保留原始数据，后文旧条款仍写着验证后自动删节点镜像，以最新保护要求为准。当前 run.py 已取消该删除。禁止自动清理原始镜像、日志、压缩副本和中断现场。确需删除时，先列路径、类型、数量、预计空间、分析和复现影响，获得明确确认，再记录实验与删除清单，执行后核对。空间不足时先完成可独立进行的工作。

## 2. 已验证事实与比较边界

主形状 S1024、H2048、FFN8192、2 层、32 Q heads、8 KV heads、d64、16 Workers、4 Managers。纯 Prefill 计时从请求开始到首 token 写回 ACK 且所属 Manager 收到完成确认。每 1,000 SST ticks 为 1 cycle。主机运行时间另记。累计 task·cycles、worker·cycles 和重叠区间均不能直接当作 TTFT 收益。

|S1024 方案|TTFT cycles|DMA 页拒绝|Gate/Up 回写任务|已发布驻留率|用途|
|---|---:|---:|---:|---:|---|
|历史单步|9,148,646|—|—|—|旧 RTL 未通过 1 GHz，仅作历史参考|
|direct|9,926,012|1,037,635|534|22.406%|正式配对对照，需显式配置|
|上一轮 7 对上限与 DMA 余量|9,798,752|0|576|21.657%|低拒绝对照|
|9 对、提前第二窗、共享权重直达|9,509,299|0|496|20.492%|布局消融|
|再加 Gate/Up 512 列分块|9,258,021|0|496|20.271%|最快 FFN 候选，控制成本待校准|

8,918,115 cycles 的早期 Persistent 结果依赖每项绑定 1 cycle 的假设及未计时的查找和描述符处理，已撤回基线建议。9,258,021 cycles 也仅是候选，完整组合只测过 S1024。该组合仍有 136 次非 DMA 页拒绝、7 次目录拒绝、8 次分段拒绝。S512 的既有对照仍有 1,664 次 DMA 页拒绝。拒绝包含重试。全图平均占用率、已发布驻留率、实际复用和空闲保留成本要分别统计。

- [完整 25 组汇总](../experiment/results/ffn_early_20261216/complete/summary.csv)、[生命周期](../experiment/results/ffn_early_20261216/complete/lifetimes.csv)、[区间](../experiment/results/ffn_early_20261216/complete/stages.csv)。18 组在父目录，7 组完整复跑在 replay 子目录。顶层同名未完成目录只作诊断。
- [正式对照轨迹](../experiment/results/ffn_early_20261216/s1024-base/trace.csv.tasks.csv)、[候选轨迹](../experiment/results/ffn_early_20261216/replay/s1024-packednineweight/trace.csv.tasks.csv)、[候选准入](../experiment/results/ffn_early_20261216/replay/s1024-packednineweight/trace.csv.admission.csv)。用 task ID 关联同一图的记录，跨图用逻辑 Tensor、区域及消费者匹配。wave 会重复。
- [direct 时序](LTCM_SINGLE_PREFILL_20261215_ZH.md)、[页拒绝来源](LTCM_PAGE_PRESSURE_20261215_ZH.md)、[驻留上限](LTCM_FFN_PRESSURE_20261216_ZH.md)、[最新 FFN 结果](LTCM_FFN_EARLY_20261216_ZH.md)、[已撤回的控制假设](LTCM_PERSISTENT_PREFILL_20261215_ZH.md)。

固定每 Worker 2 MiB LTCM、4 KiB 页、72 目录项、最多 4 段、1 读 1 写各 256 B/cycle、16 DMA 在途额度、64 TU、原 TE 私有 C 和 SFU 存储。direct 单页授权 8 cycles、II 9 cycles，翻译 II 1 cycle。保持原 NoC、HBM、FP16 舍入、在线 Softmax 递推、K 累加次序和 KV 提交语义。硬件参数以每次运行的 manifest 和 resolved_network 为准。

## 3. 逻辑规划和物理分配的接口

|阶段|责任|必须验证|
|---|---|---|
|Compiler 离线|生成 Tile 布局、Worker 映射、拓扑顺序、逻辑 Workspace ID、容量、读者集合、复用边、申请点和回退分支|地址覆盖、依赖无环、跨通道末读者、尾块和峰值资源预算|
|Manager Runtime|按实际就绪提交请求，记录授权 Handle，派发任务，处理拒绝、事件和关闭|指令、元数据存放、请求和回包路径、4 个 Worker 共享 Manager 的竞争|
|每 Worker 的 LTCM Manager|统一分配物理页、目录、分段，执行保护、认领、翻译、固定和回收|现有 RTL 限制、端口仲裁、反压、真实 ACK 和清账|

编译器只固定逻辑视图与对象关系。HBM 的布局由生产者和所有消费者描述符共同表达。LTCM 访问使用有效 Handle 加对象内偏移，物理页可分散。拒绝为各用途永久切分 SRAM。按 DAG 和完成事件复用，禁止按预测时间或最大任务编号覆盖对象。

### 编译器第一版交付

1. 从任务读写视图建立真实 RAW、WAR、WAW、状态递推、KV 提交、物理复用和通道顺序边。为每条边记录原因。先对可交换任务做静态拓扑重排，再按资源建立合法通道顺序。检查 DMA、TE、SFU 并发读者及跨 Worker 消费者。
2. 输出可审阅的软件 IR。每个对象至少包含逻辑 ID、Worker、用途、字节数、布局与步长、生产者、完整读者集合、触发依赖、复用前驱、准入属性和回退动作。ALLOC、REUSE、PROTECT、CLAIM、RELEASE、PREFETCH 是规划语义，落地前核实已有接口。避免假定已有对应 ISA。先用私有 B 工作区验证。既有离线分析得到 32 条链、17,408 个 QK/PV 任务，只有计划文件，尚未实现真实绑定。[前端原型](../experiment/persistent_prefill/frontend.py)
3. 复用条件包含同一物理所有者、大小与用途兼容、旧访问全部完成、借页归还保证和新写入范围合法。工作区可复用与数据仍有效分别判断。Q 内容复用还要核对地址、形状、步长和写入版本。Handle 关闭后须等物理回收，防止旧代号误用。
4. 必需工作区等待并保证进展。Down 首个片上 A 窗写入前保证 C 的页、目录和需求 DMA。仅允许能独立于 Down 完成并经 ACK 归还的临时对象借用保护页。第二窗可选，失败走首窗回收复用。Gate/Up 可回退 HBM，预取可延迟或取消。检查失败回滚、部分授权、重试和最终清账。

### 控制开销与硬件边界

[提前窗口判断](../src/sst/elements/golem/hybrid/hybridRuntime.cc#L2588)由宿主 C++ 在调度循环中执行。窗口号、资格、容量查询、代码分支、Handle 记录和重试检查缺少目标指令成本。16 笔实际提前授权耗时 79–139 cycles 是分配器服务延迟。窗口需 64 页，软件预检另留 16 页和 16 个目录项，门槛为 80 页、17 项。样本实际送入分配器的 headroom 为 1、1。把预检改为硬件请求余量 16、16 会改变失败路径和端口占用，须单独验证。

- 审查 [RTL 请求端口](../experiment/rtl/ltcm_manager/ltcm_manager.sv)、[分配器 SST](../src/sst/elements/golem/ltcm/ltcmManager.cc)、[LTCM 数据路径](../src/sst/elements/golem/ltcm/ltcm.cc)、[Guest](../software/native/apps/prefill_guest.cpp) 和 [RoCC](../src/sst/elements/golem/hybrid/prefillRoCC.h)。已有 Guest 覆盖整请求提交与等待。逐对象分配、回包、派发和释放接口需逐项查证。RTL 有状态输出不等于处理器已有读取指令。
- 列出 Manager、Worker、DMA 和分配器之间的请求格式、端口、带宽、队列容量、反压、ACK 和状态存放位置。每 Worker 72 个 64-bit Handle 仅裸表就需 576 B。重用逻辑 ID 时还要考虑代号、计数和在途状态。通过目标程序或实测校准模型测量指令、访存、争用、失败重试和可重叠部分。禁止用宿主机零成本执行或手填延迟刷新基线。
- 若需要新增寄存器、指令、FIFO、控制状态机或端口，先向用户提交必要性、替代方案、资源与验证计划。获批后依次完成可综合 RTL、Verilator 并发与反压验证、综合及 1 GHz STA、延迟与 II 测量、SST 同步及逐周期比对，再跑全图。接口不充分时继续可独立开展的编译期优化。

## 4. 串行化与流水重叠实验

以下观测来自 9,258,021 cycles 候选。先在 direct 上复核。算子区间允许重叠，收益以配对 TTFT 为准。

### P0 Attention 输出与 Wo

[program.py](../experiment/program.py#L295) 使用 `(head * ceil(rows/64)) % workers`。S1024 恰好为 16 个行块，最终拼接每层 512 个 64×64 Copy 全在 Worker 0。两层最早启动至最晚结束各为 360,617 和 408,219 cycles。Wo 已在拼接结束前开始。优先查两级 Copy 的生产者、目的区域和真实读者。

- 对照一保留 Copy，按生产者亲和、目的行块或负载均衡映射到现有 Worker。逐块验证目的区域互斥、远端访问路径、读写端口和 NoC 实际字节。
- 对照二让最后一次有效 Online Update 直接写最终矩阵。逻辑地址为 `base + (token * hidden + head * dim) * 2`。按每个因果 Query Band 的实际最后 KV Tile 选择生产者。验证输出步长、128 B 小分片代价、HBM 回退和末读 ACK。Wo 仅在实际输入片段可见后启动。
- 若消除中间 Tensor，保留独立逻辑 oracle、逐块观测和原输出覆盖证明。禁止通过删检查项取得通过。重新生成 schedule、residency、读者、交换与 GEMM 输入 Tile 元数据。修改 program.py 后还要检查 [Replay](../experiment/replay_pipeline.py) 是否沿用旧任务镜像。

### P0 FFN 和依赖

- [数据流生成](../experiment/dataflow_plan.py#L571)中的 lane_last 为同通道建立顺序边，Copy 可能同时约束两条通道。对每条候选边检查真实依赖与共享资源互斥，保留任务退休约束。重排前后记录已就绪却被前序任务阻塞的时间。
- 第一层第 5 对 Gate/Up 就绪至 SwiGLU 派发，偶数 Worker 约 89–90 万 cycles，奇数 Worker 192–200 cycles。16 次提前授权全部发生在奇数 Worker。偶数 Worker 兼任共享权重 Leader，额外 4×8 KiB 是待验证因素。逐次记录预检时的普通页、保护页、正在回收页、目录和失败原因，包括未提交给分配器的预检失败。分别测按角色规划驻留预算、调整生产顺序和窗口触发位置。
- Gate/Up 与 Down 共用 TE。禁止在前置 GEMM 尚未完成时引入等待 Down 消费的循环依赖。核实每块写 ACK、末读 ACK、关闭与复用顺序。若讨论按 K 窗交替执行，先证明已有上下文和部分和存储支持。
- [FFN 分块](../experiment/persistent_prefill/ffn_packed.py)把每块回退读分片从 64 降至 16，写回仍为 512。沿用已有控制组对照。[共享权重](../src/sst/elements/golem/hybrid/weightShare.h)经源端本地读、NoC 和目标本地写，核对暂存与控制成本。禁止假设跨 Worker 直接解引用 Handle。

### P1 全图其他候选

|方向|实验|约束与指标|
|---|---|---|
|QKV 和 RoPE|按 KV Head 组、行块交错生产 Q/K/V，优先满足首批 Attention|各 Projection 已使用 16 Workers。统计首批 QK 就绪与尾部负载，保持 KV 提交|
|RMSNorm 与 GEMM|已有逐块发布基础上重排跨行工作，检查可提前的输入读取|保持整行归约、舍入和写 ACK，统计实际 TE/SFU 重叠|
|Final Norm 与 LM Head|优先最后 Token 所在行组，检查前驱与双通道阻塞|现有末行 Norm 完成到 LM Head 首次启动仅 79 cycles，优化前移就绪时刻，保留其他行验证|
|LM Head|重新平衡词表尾块，测量既有 TU 与 DMA 额度下的完成偏差|当前最早与最晚 Worker 完成相差 166,254 cycles。保留完整词表和 argmax 顺序|

## 5. 实验执行与交付

1. 核对 [标准配置](../experiment/architecture.py)、[direct 候选入口](../experiment/persistent_prefill/early_window.py)、[静态驻留上限](../experiment/persistent_prefill/ffn_pressure.py)、[结果核验](../experiment/persistent_prefill/early_audit.py)。显式使用 4096/72/4、direct、统一准入、QK 工作区保护与残差目录共享。旧脚本仅作参考，特别注意 early_audit 的固定任务编号、固定 25 组及写入旧目录行为。新图需按逻辑对象做关联。
2. 先生成每个形状的任务与依赖统计、工作区计划和冲突检查。覆盖 S17、S64、S65、S65 窄模型 H1024/FFN4096、S256、S512、S1024。检查非整 Tile 尾块、无合资格窗口和回退。使用独立新目录，分批保留同一构建。SST 使用本机 MPI 套接字，遇到沙箱权限限制再按环境申请。
3. 一轮匹配的完整 Prefill 实验覆盖 direct、可复现的 FFN 候选、各独立变换及关键组合。重点比较分布式 Copy 与直接写、生命周期规划与窗口调度、拼接与 Wo、末行优先与词表均衡。仅对已具备开销依据的机制做正式评价。保持统一策略，记录未触发的分支与退化。相同任务图要求 program 与计划哈希一致，改图时保存原输入与逻辑 oracle 等价证明及变换清单。
4. 对每组验证逐位 Tensor、KV、首 token、架构审计、资源清账、无死锁、Down C 保护兑现。对关闭开关做基线轨迹回归。输出 TTFT、阶段区间、任务等待与重叠、TU 利用率、DMA 请求与反压、HBM 字节、页与目录峰值、分段和拒绝原因、已发布及实际消费的数据、保护区和空闲保留成本。用同构建对照解释收益与代价。
5. 交付前端和合规 Runtime 代码、可复现实验入口、架构接口与成本表、逐组结果和中文报告。记录候选去留、尚缺证据、源码与库哈希、磁盘余量和恢复命令。中断后先核对进程、日志、验证状态与已完成用例，只补缺失部分。遇到硬件审批或容量限制时，交付已完成的独立工作和具体阻塞点。

</details>

## 2026-12-20 Attention 对象级优化执行方案

本节是下一阶段的执行计划，覆盖目标、实现边界、观测、实验矩阵和验收标准。它取代“继续调一个统一 Attention headroom 数值”的做法。已有 `headroom/retry` 结果表明，S1024 的跨 KV tile `.out` 已能全部本地交接，继续改变 `ltcm_attention_directory_headroom` 不改变 TTFT、HBM 回读或拒绝计数。

### 目标和非目标

主目标是提高 **有效 Attention SRAM 驻留**，同时降低完整 L1 Prefill 的 TTFT。有效驻留必须在消费者真正读取前完成写 ACK，并且被完整 reader 集合消费。只提高 allocated pages 或 published resident bytes 而增加等待，不算收益。

每个候选必须同时满足以下硬门槛。

- `capacity_misses == 0`
- `directory_misses == 0`
- `segment_misses == 0`
- Down C 保护、需求 DMA 和 ACK 顺序全部通过
- 16 个 Worker 的分配、关闭、页归还完全清账
- Tensor bitwise、KV exact、architecture audit、accounting closed 全部通过
- TTFT 不得高于固定布局控制，正式候选要求至少降低 0.5%，诊断候选只记录结果
- Attention 相关 HBM 回读下降，或在回读不变时有效 resident byte-cycles 上升且 TTFT 不退化

非目标包括扩大 SRAM、增加 FIFO、增加端口、改变 TU 数量、改变 FP16/FP32 语义、改变 K 顺序、放宽 Down C 保护、使用宿主机零成本调度、删掉失败请求或把 HBM fallback 伪装成 SRAM 命中。

### 当前基线事实

当前零拒绝 S1024 配置是 72 项目录、4 段、4 KiB 页、`FULLY_PIPELINED` 访问、单页快速提交开启和 Gate/Up 前 6 对驻留。一次完整对象审计显示 Attention continuation 3,840 条全部本地完成，consumer HBM bytes 为 0，页/目录/分段拒绝均为 0，但出现 465,595 次 busy deferral。headroom=8、12、16 三组 TTFT 都是 4,807,388 cycles，说明统一 headroom 已经不是优化旋钮。

因此第一阶段不再扩展 `.out`。重点转向 `.out`、P、scale、score、PV、`.old` 的对象角色、消费者时间和 busy 原因。现有代码已经有 `attentionPOnly` 回退路径，但当前零拒绝运行没有触发，因为全量 continuation 能一次成功申请。后续要测量，而不是假设该路径有效。

### 阶段 A：对象级观测

先改 SST 轻量 trace，不改变准入行为。状态由 Hybrid Manager 的 `DynamicOutput`、`AttentionContinuation` 和 `TaskTimeline` 保存，LTCM Manager 仍只负责页、目录、段、pin、ACK 和回收。每个 Attention dynamic object 增加或导出以下字段。

```text
producer_task
consumer_task / full reader list
worker
role = out | P | scale | score | PV | old | other
bytes / page_count
reserve_cycle
reserve_result
allocation_grant_cycle
write_ack_cycle
first_reader_ready_cycle
first_reader_submit_cycle
last_reader_ack_cycle
close_cycle
physical_release_cycle
fallback_reason
busy_deferral_cycles
page_rejects / directory_rejects / segment_rejects
```

对象日志要和 `trace.csv.tasks.csv`、`trace.csv`、`trace.csv.admission.csv` 通过 task/object key 对拍。报告输出 `trace.csv.ltcm.csv.attention_objects.csv`，保留现有 `attention.csv` 作为 continuation 汇总。不能用 `resident_observed.bin` 作为运行时输入，它只能做验证证据。

### 阶段 B：`.out` 保持控制，P/scale 分级试验

因为 `.out` 已经全部本地完成，第一组正式试验保持 `.out` 行为不变，只改变 Attention 中间对象的驻留决策。优先级如下。

1. P 和 scale 只有在写 ACK 早于消费者 ready，且不会挤占 Down C/必需 DMA 额度时才驻留。
2. score 仅在现有 `direct_score` 路径无法直接访问，且其生命周期短于一个 QK/Softmax 消费窗口时尝试驻留。
3. PV 只有在真实 PV 消费者同 worker、reader 集合完整、且能够减少 HBM 回读时尝试驻留。
4. `.old` 只有在下一阶段明确存在复用 reader，且其释放时间早于下一必需工作区申请时才尝试驻留。

每个候选只打开一种 role，避免把收益和资源竞争混在一起。准入失败必须保留 HBM fallback，并记录原因。生产者任务不得因为可选驻留失败而阻塞必需计算，Down C 保护优先级高于所有 Attention 可选对象。

### 阶段 C：消费时间排序

对每个可选对象计算一个只使用已存在信息的优先级，不引入运行时复杂搜索。

```text
consumer_slack = first_reader_ready - write_ack_estimate
reuse_bytes = logical_HBM_bytes_saved_if_local
hold_cost = pages * expected_hold_cycles
entry_cost = 1 directory entry * expected_hold_cycles
```

只允许 `consumer_slack >= 0` 的对象进入本地候选。候选按 `reuse_bytes / (hold_cost + entry_cost)` 排序。ready queue 中已有消费者优先于未来消费者。预计释放周期取最后 reader close，不以 producer retire 代替。排序无法得到可信预计周期时直接 fallback，不使用宿主机假设。

这个排序可以先作为离线 planner 输出对象优先级，运行时只执行有限候选和真实 `reserveTask`，不新增硬件端口。若需要运行时保存额外状态，先列出寄存器/内存、写入端口、反压、ACK 和面积，再按架构审批规则处理。

### 阶段 D：实验矩阵

每个配置使用同一冻结 L1 输入、同一 SST/NoC/HBM 构建、同一 Manager 几何和同一 Down C 保护。

|组|`.out`|P|scale|score|PV|`.old`|目的|
|---|---|---|---|---|---|---|---|
|C0|原策略|原策略|原策略|原策略|原策略|原策略|固定控制|
|A1|保留|开启|关闭|关闭|关闭|关闭|验证 P 单独收益|
|A2|保留|关闭|开启|关闭|关闭|关闭|验证 scale 单独收益|
|A3|保留|关闭|关闭|开启|关闭|关闭|验证 score 单独收益|
|A4|保留|关闭|关闭|关闭|开启|关闭|验证 PV 单独收益|
|A5|保留|关闭|关闭|关闭|关闭|开启|验证 old 单独收益|
|B1|保留|P+scale|关闭|关闭|关闭|验证短链组合|
|B2|保留|P+scale|score|PV|关闭|验证 Attention 主链组合|
|B3|保留|按时间排序|按时间排序|按时间排序|按时间排序|按时间排序|最终候选|

第一轮跑 S512、S1024。若 A1–A5 都没有正收益，不扩大到全形状。若出现正收益，再补 S17、S64、S65、S256、S65-H1024 做泛化和负载边界。

### 每组输出和验收

每组必须输出以下 cycle 口径指标。

- TTFT、完整请求和最终 drain
- Attention 阶段起止周期、最晚 Worker、worker tail
- TU mean/peak occupancy，使用 `metrics.py` 的真实 `RESOURCE_INTERVAL`
- allocated LTCM byte-cycles、published resident byte-cycles、按 role 分解
- HBM read/write bytes，按 `.out/P/scale/score/PV/.old/other` 分解
- `capacity_misses`、`directory_misses`、`segment_misses`
- `trace.csv.admission.csv` 中 pages/directory/segments/busy 结果
- Down C protect/grant/ACK/close 顺序
- 对象首读、末读、关闭、物理归还周期
- bitwise tensor、KV、architecture audit、accounting closed

接受候选必须满足：零拒绝、Down C 保护无变化、完整正确性通过、有效 resident 增加或 HBM traffic 减少，并且 TTFT 不退化。局部 Attention 读回减少但 TTFT 变慢的候选直接拒绝。若多个候选 TTFT 接近，优先选择目录/页占用更低、对象 trace 更简单的候选。

### 实施顺序和复现入口

1. 在 `hybridRuntime.cc` 增加对象级 Attention trace，先用当前零拒绝配置重跑 S1024，核对 trace 与已有 3,840 continuation 完全一致。
2. 在已有 `dataflow_plan.py`/manifest 语义中生成 P、scale、score、PV、old 的对象角色和 reader 集合。没有完整 reader 集合的对象不进入本地候选。
3. 实现单 role 试验开关，保留 HBM fallback 和原有 ACK/close/release。
4. 用 `experiment/build.py` 构建同一 SST 库，先跑 S512/S1024 微测，再跑 full graph。
5. 生成 `attention_objects.csv`、`attention_role_summary.csv`、`attention_candidate_summary.csv` 和报告。
6. 对正收益候选跑 Verilator/LTCM replay、full graph validation 和静态资源核对，再决定是否更新默认策略。

当前不能把 `attention_headroom` 改成新的默认值，也不能把任何 role 直接加入驻留计划。只有阶段 B–D 的全图验收通过后才改变默认配置。
