# 单层 Prefill 的阵列排程与输出窗口重叠

2026-12-17，工作树基于 abcf67a。**S1024 推荐候选为独立双组加输出列窗口提前推进**，TTFT 减少 198,720 cycles（4.20%）。S512 减少 142,417 cycles（5.21%）。S17 和 S64 有回退，保留现有默认排程。没有修改 TU、端口、广播时序、存储容量或模型精度。

## 单层口径和完整结果

从头生成单层 Program 和独立 golden，按 Replay 和 joint+role 重新编译。固定 16 Worker、4 Manager、d64、单 Worker 64 TU、单操作数上下文、LTCM 2 MiB、4 KiB/72 项/4 段、direct 时序、统一准入、QK 进展和共享残差目录。主形状 H2048/FFN8192，窄模型 H1024/FFN4096。wave 是本轮 joint+role 单层任务图上的原排程，和标准 CLI 的管理策略有差异。每种形状使用同一份输入、计划、独立参考和网络配置。所有时间为请求准入到首 token 写回 ACK 且所属 Manager 确认的完整 TTFT，含末归一化及全词表。1,000 SST ticks 为 1 cycle。Vanadis 完整目标软件执行成本仍暂缓。没有用两层数据外推。

|形状|原双波 wave|单组 single|独立双组 split|wave+seam|single+seam|split+seam|末列相对原排程降幅|
|---|---:|---:|---:|---:|---:|---:|---:|
|S17|1,010,298|1,010,298|1,010,298|1,020,473|1,020,473|1,020,473|−1.01%|
|S64|1,403,069|1,405,052|1,433,254|1,431,695|1,408,104|1,405,755|−0.19%|
|S65|1,625,467|1,634,299|1,635,976|1,621,474|1,633,238|1,615,133|0.64%|
|S65 窄|952,793|922,317|940,391|952,793|922,317|940,391|1.30%|
|S256|2,127,799|2,083,536|2,064,970|2,031,248|2,014,887|2,069,142|2.76%|
|S512|2,734,267|2,760,282|2,669,015|2,752,631|2,712,476|2,591,850|5.21%|
|S1024|4,726,330|4,597,045|4,542,548|4,641,768|4,639,571|4,527,610|4.20%|

共完成 52 组、467,396 项张量逐位校验。最初的 S17 冒烟测试使用改动前库，主表 S17 使用新构建 wave+repeat。其余 51 组使用同一构建，包括主表 42 组、5 组详细轨迹、S1024 复跑、3 组读序消融。S17 关闭开关、S1024 重复运行和详细观测均逐字节核对 trace.csv、任务、准入及 performance.json。逐组检查 KV、首 token、架构、资源清账、有效读者和 Down ACK。S1024 的 16 笔 C 保护全部认领，2,048 块校验通过。S512 有 8 个双读者组，同样核对 2,048 块。其余五形状没有该 Down 路径。

## 串行约束的实测结果

[逐命令结果](../experiment/results/tu_l1_20261217_01/final/commands.csv)按 Worker、任务区间、TE 请求号和编程 tag 关联。wave 的单层 FFN 共 196,080 个任务内相邻 Tile 间隔，其中 184,587 个等于 62 cycles。以 Worker 3 的 Gate 任务 25547 为例，上一块末组在 1,786,638 完成，下一块首组在 1,786,700 开始。完成通知 1、B 发射 1、B 广播 39、衔接 1、A 发射 1、A 分发 17、衔接 1、launch 发射 1，共 62 cycles，样本无传输排队。

- wave 只广播一次 B，两组 MAC 启动相差 20 cycles，典型 Tile 周期为 146。single 一次分发全部 A，占 33 cycles，空档 78，典型周期 142。
- split 每组独立编程，需两次 38 cycles 广播和两次 17 cycles 分发。阵列端口服务量从 73 增至 110 cycles。上一组完成后可在另一组计算期间重写已完成组。各组按自身完成回执检查，未提前覆盖。每组典型等待 61 cycles，同组启动周期 125。两组之间常见全空闲间隔仅 1 cycle，但不能解释为每个 TU 都只空闲 1 cycle。split+seam 的窗口内平均 Tile 周期分别为 Gate 137.20、Up 135.21、Down 134.82 cycles。
- [输出列窗口提前推进](../src/sst/elements/golem/attention/reuseWindowGemm.h)仅放宽已独立持有输出快照、全 K 输入保留或直接寻址、原 B 槽可跨窗口预取的投影。排除流式 K 窗、提前释放输入、阵列租用和初始 C 恢复。当前输出仍由原写回路径持有，下次 drain 和任务完成仍等 ACK。没有新增输出槽或绕过反压。默认关闭。
- 每 32 个 Tile 通常切换输出块，Gate/Up 每四个输出块才跨 N 窗。split 加 seam 后，Gate 的跨窗平均全空闲从 1,078.81 降为 99.11，Up 从 1,059.12 降为 100.71 cycles。Down 的 48 个跨 K 窗边界仍平均 649.52 cycles，需保持 FP32 部分和、末读与回收次序，后续单独研究。不能把各 Worker 等待之和计入 TTFT。
- 在 split+seam 上再试 FFN A 优先、B 需求顺序且本地前瞻收窄到 1、两者同时启用，S1024 分别为 4,544,061、5,573,874、5,509,540 cycles，均不采用。

## 全图取舍

S1024 的 wave → split+seam，Embedding 不变，Attention、FFN、尾段按连续里程碑分别节省 28,626、156,576、13,518 cycles。Wo 执行跨度 187,710 → 169,422，QK 783,731 → 783,479，PV 784,266 → 784,526，LM Head 936,877 → 939,495 cycles。LM Head 开始时间提前，执行跨度略增。TU 利用率 20.927% → 21.846%，HBM 总量同为 1,636,083,204 B，驻留路径读取同为 241,843,968 B。平均页占用 39.011% → 37.954%，已发布驻留率 16.374% → 16.005%。翻译反压从 306,775 增至 327,980。DMA 页拒绝均为零，非 DMA 页拒绝从 48 增至 50，增加的两次来自 C 认领重试，未出现目录或分段拒绝。S512 组合多 1 次 FFN 联合申请页拒绝。

S17 行数不足以分两组，三种基础排程退化为相同执行。S256 单组加 seam 更快。单形状只使用一个冻结输入，没有按结果自动切换策略。下一步建议保持同一排程做协作组时间线分析，单列伙伴等待和 Down 部分和开销。该轮未验证 ICCAD 路线图中逐核与协作规划算法的差异。

## 复现与证据

在项目根目录用新的输出目录执行，依赖本机 SST、MPI、SIMD 参考库和历史 provenance 指向的匹配 Merlin、memHierarchy、Ramulator 库。历史两层任务不参与执行。若只需 S1024，可缩减 shapes 列表。S17 冒烟与关闭开关的跨构建原始证据见现有目录，以下重跑均使用当前代码。

```bash
work=$(mktemp -d "$PWD/experiment/results/tu_l1.XXXXXXXX")
shapes=(s17 s64 s65 s65-h1024 s256 s512 s1024)
python3 experiment/static_prefill/tu_l1.py "$work" "${shapes[@]/%/:prepare}" --jobs 3
for s in "${shapes[@]}"; do
  python3 experiment/static_prefill/tu_l1.py "$work" "$s":{wave,single,split,wave+seam,single+seam,split+seam} --jobs 3 || exit 1
done
python3 experiment/static_prefill/tu_l1.py "$work" s17:wave+repeat s1024:{wave+repeat,wave+detail,single+detail,split+detail,wave+seam+detail,split+seam+detail,split+seam+afirst,split+seam+demand,split+seam+afirst+demand} --jobs 3
python3 experiment/static_prefill/tu_analysis.py "$work" "$work/final" --jobs 3
```

- [精简逐组结果](PREFILL_TU_L1_20261217.csv) · [实验入口](../experiment/static_prefill/tu_l1.py) · [核验入口](../experiment/static_prefill/tu_analysis.py)
- [全部指标](../experiment/results/tu_l1_20261217_01/final/summary.csv) · [阶段](../experiment/results/tu_l1_20261217_01/final/stages.csv) · [算子](../experiment/results/tu_l1_20261217_01/final/operators.csv) · [间隔](../experiment/results/tu_l1_20261217_01/final/gaps.csv) · [拒绝](../experiment/results/tu_l1_20261217_01/final/rejections.csv) · [库哈希](../experiment/results/tu_l1_20261217_01/final/libraries.json)
- 单组目录保存 manifest、schedule_env、provenance、complete、原始镜像和日志。4 组中断现场单独保留在 interrupted，已在 runs 下补跑，不计入完成数。工作目录约 222 GiB，复核时余量约 328 GiB。未删除历史结果或本轮实验数据。
