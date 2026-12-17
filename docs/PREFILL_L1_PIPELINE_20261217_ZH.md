# 单层 Prefill 流水与多核规划实验

**2026-12-17 清理后更新**　[第三批节点清理记录与恢复命令](PREFILL_NODE_CLEANUP_20261217_ZH.md)覆盖 100 组中的 94 组。已释放 109.09 GiB，清理后可用 158.45 GiB。下文原始保留状态及余量为实验完成时快照。完整节点复查前需按清单恢复。

**主要结果**　固定 TU 和全部任务依赖，LM Head 只读权重按 4 KiB 页对齐，配合已有权重直达。相对原 split+seam 的七形状 TTFT 比值几何平均为 0.89592，降低 **10.41%**。单层 S1024 从 4,527,610 降到 **4,244,495 cycles**。这是静态布局和已有 DMA 路径的组合收益。协作组规划的增量另行配对，不把这项改进计给规划器。

[交互式 LM 时间线](PREFILL_L1_TIMELINE_20261217.html) · [100 次新运行](PREFILL_L1_PIPELINE_20261217.csv) · [跨组预测](PREFILL_L1_COHORT_20261217.csv) · [B3 至 B6 配对](PREFILL_L1_PLANNER_20261217.csv)

本轮按用户意见保留原调度依赖，未增加同 Manager 的第二批发射屏障。所有新计划与对应原图的 `schedule.bin` 完全相同。下列实验保持单层、同构建、同形状、同数值输入和完整验证。页对齐改变物理布局，原始权重在新位置逐字节逆映射核对。未改变任何默认策略。

## 优先候选与对照

|形状|原布局原路径|原布局直达|权重页对齐原路径|权重页对齐直达|末列相对首列降幅|
|---|---:|---:|---:|---:|---:|
|S17|1,020,473|1,006,406|1,020,473|1,006,406|1.38%|
|S64|1,405,755|1,318,359|1,216,932|1,130,974|19.55%|
|S65|1,615,133|1,541,943|1,615,133|1,541,943|4.53%|
|S65 窄|940,391|838,744|828,796|771,752|17.93%|
|S256|2,069,142|2,079,615|1,758,262|1,787,286|13.62%|
|S512|2,591,850|2,594,499|2,434,812|2,385,591|7.96%|
|S1024|4,527,610|4,401,435|4,265,549|4,244,495|6.25%|

时间单位为 cycles。S17、S65 原本已对齐，复用对应的同图对照。其余五形状的两种路径分别缩短。按七形状等权计算，单独页对齐相对原路径降低 7.63%，相对原直达降低 7.00%。S256 的对齐原路径比对齐直达还快 29,024 cycles。整表使用统一规则，没有按形状择优。窄模型 H1024/FFN4096，其余 H2048/FFN8192。每个形状使用一份冻结输入，尚未证明任意长度的泛化。

### 改变的地址与开销

[静态放置](../experiment/static_prefill/lm_placement.py)在现有 4 个各 2 GiB 的 HBM 节点中移动唯一一份只读 `lm_head`，旧范围在新镜像置零。其余张量地址、任务数、目标 Worker、每任务 N 条带、K 顺序、读者和写 ACK 都不变。无新增端口、SRAM、缓冲区、DMA 额度或运行时拷贝。权重预排属于请求前准备，未计入 TTFT。代价是本轮实现保留了旧位置的地址空洞。S1024 的逻辑镜像从 1,532,383,748 B 扩到 2,113,949,696 B，不是新增物理 HBM。部署前仍需更紧凑的离线地址规划。

S1024 原权重从 649,091,072 B 起，页内偏移 2,048 B。每个 8 KiB packed B Tile 原先跨页拆成 2 KiB、4 KiB、2 KiB 三片。对齐后 64,128 个 Tile 的推导片段数从 192,384 降至 128,256。原路径普通读计数实际减少 64,128，直达路径的普通读计数不含映射直达分片。每片仍实际经过 HBM 和 NoC，到达已授权的 LTCM 位置，等落地写 ACK，再经原读端口、TE 和 TU 执行。对齐未绕过时序或许可检查。

|S1024|原路径|直达|
|---|---:|---:|
|原址|4,527,610|4,401,435|
|仅移址到 1,588,615,168 B，保持页内偏移|4,498,029|4,426,466|
|同一区域移至 1,588,613,120 B 页首|4,265,549|4,244,495|
|对齐减仅移址|−232,480|−181,971|

两种移址保持相同的起始 HBM 节点。此对照降低了大幅搬移本身的混杂影响。2 KiB 的差异也改变具体 DRAM 访问，尚不能将差值唯一分解成少一片的服务成本。所有物理字节、描述符和读者校验见[核验脚本](../experiment/static_prefill/lm_placement_check.py)、[输入审计](../experiment/results/lm_weight_l1_20261217_01/final/verified_inputs.json)及[配对表](../experiment/results/lm_weight_l1_20261217_01/final/placement.csv)。

### 流水和资源代价

- S1024 原路径、直达和两种对齐布局的 LM 首发都是 3,586,812。由原路径到页对齐直达，LM 跨度 939,495 → 656,396，首批最长写回 304,656 → 13,957，逐核最晚退休的极差 199,199 → 10,197。原路径和直达各自的对齐前后，LM 首发前已退休的 27,362 条任务轨迹一致。Final Norm 的其余行仍可并发，完整验证未缩减。
- 同一变化下 TU 计算利用率 21.84587% → 23.30303%，逻辑 HBM 保持 1,636,083,204 B，NoC 链路字节跳数 7,813,933,108 → 7,804,310,068。实际驻留路径读保持 241,843,968 B。平均占用率 37.9537% → 40.2128%，已发布比例 16.00462% → 17.05715%。占用比例受请求变短影响。页和目录峰值保持 496 页、52 项。两者 DMA 页拒绝均为零，非 DMA 容量拒绝均 50 次，目录与段拒绝均为零。拒绝计入重试。
- S256 的最晚 LM 核在原路径是 Worker 12，在直达是 Worker 4。页对齐使这两个核的首批派发相对全局首发的延后分别从 362,745 降至 37,908、642,041 降至 54,071。该形状的 Down 尚在并发，原路径最后 Down 退休从 1,498,617 提前至 1,173,780，直达从 1,775,616 提前至 1,187,647。相应逻辑 HBM 总量分别变化 −86,016、+48,384 B。不能用 S1024 的末段解释概括全部形状。

[完整指标](../experiment/results/lm_weight_l1_20261217_01/final/summary.csv) · [分算子](../experiment/results/lm_weight_l1_20261217_01/final/operators.csv) · [各核两批任务](../experiment/results/lm_weight_l1_20261217_01/final/lm_workers.csv) · [各 HBM 节点](../experiment/results/lm_weight_l1_20261217_01/final/hbm_nodes.csv)

## 测量口径和可复核证据

所有新实验执行一层 Transformer、零 Decode 的完整 Prefill。TTFT 直接读 `performance.json` 的 `ttft_cycles`，从请求准入到首 token 写回 ACK 且所属 Manager 收到完成，含全图全部任务、最终 RMSNorm、128,256 列词表与原 argmax。首 token 可能早于末尾清账，单独核对 `accounting_closed`。1,000 SST ticks 为 1 个加速器 cycle。除特别标明的主机统计外均为加速器 cycles。多核累计值另列 worker·cycles 或 task·cycles。

- 冻结构建来自 [TU 单层实验](PREFILL_TU_L1_20261217_ZH.md)，工作树基于 abcf67a。[库哈希](../experiment/results/tu_l1_20261217_01/final/libraries.json)中的 libhybrid.so 为 `d899627a4b6524f91c39e73f17176c396fcb339fcb59d3cf22dfba5acb82252e`。同一构建覆盖全部比较。每次核对源码、库、网络、形状和数值配置。保留分组排程 split+seam、静态 joint+role 和动态 LTCM。未替换标准入口的默认策略。
- 16 Worker、4 Manager。每核 64 TU，每 TU 一份 A/B 操作数。保持原广播、分发、MAC 完成和覆盖顺序。2 MiB LTCM，4 KiB 页、72 项、至多 4 段，1R/1W 各 256 B/cycle。使用现有 64 KiB TE 私有 C、四个 8 KiB B 槽、16 笔 DMA 额度和同一 NoC、HBM。直达读和需求 DMA 共用额度，直达读另限 8 笔。保持 FP16 边界、K 累加顺序、在线递推及 KV 提交。
- 原权重路径为 `persistent_weights=1`，已有共享权重走映射落地。直达为 `=2`，合格的非共享 packed B 也走映射落地。两者都禁用未校准的 Persistent 绑定。两种路径只在同形状、同静态变换下配对。比较不改 TU、RTL、SST、HBM 仲裁或软件运行时。离线规划仅产生既有描述符和驻留元数据，没有把拟合延迟写入模型。
- [控制审计](PREFILL_STATIC_CONTROL_20261216_ZH.md)的限制仍适用。宿主维护的任务选择、授权前检查及跨 Manager 软件同步尚无完整目标处理器执行成本。报告是已有数据路径上的同构建比较，不能用作整机实测或论文最终性能基线。所有节点镜像、组装输出、逐位验证和中断现场保留。对照输入、独立 golden 和初始化镜像仅作只读硬链接，SST 映射输出逐次独立且初始化时全字节核对。

## 流式就绪和资源竞争

[时间线重建](../experiment/static_prefill/group_timing.py)根据实际 `[HYBRID_WEIGHT_SHARE]` 的 epoch、leader、成员、请求和 release 建组，按任务 ID 与 [调度器](../src/sst/elements/golem/hybrid/hybridRuntime.cc#L5286)核对。两核的就绪分别取以下适用条件最早成立的周期。

1. 所有普通调度前驱均退休。
2. GEMM 任务级前驱均退休，且首个 A Tile 的全部写者已发布。RMSNorm 有首 Tile 写 ACK 时用实际 ACK，其余用退休。按 `ltcm_gemm_input_tiles.bin` 读取前驱与读者。
3. 对已获片上授权的 Down，使用 `ltcm_peer_activations.bin` 和 schedule 恢复所有成员、读者的外部前驱集，排除本组内部 SwiGLU。等待外部前驱全部退休和全部目标首块写 ACK。双读者必须核对两份 ACK。启动后的每个 K 仍需各自写入可见。

两核中较晚的就绪时刻为组就绪。较早者到组就绪为伙伴输入时间差，其中可能同时存在本核通道或资源不足。组就绪到派发还包括准入、仲裁和发射等环节。两段均不可直接计作可省的 TTFT。[原路径对照数据](../experiment/results/lm_columns_l1_20261217_01/final/readiness.csv)如下。

|形状|FFN 权重组对数|Down 提前派发任务|Down 两核最大就绪差|Down 组就绪至派发累计 task·cycles|
|---|---:|---:|---:|---:|
|S1024|264|16|14|7,555|
|S512|136|16|13|1,676|
|S256|72|16|13|2,926|
|S17、S64、S65、S65 窄|0|0|无共享组|无共享组|

S1024 的 Gate、Up、Down 输入时间差合计 8,885、1,656、100 task·cycles。Gate 有 48 个任务的时间差与失败检查次数不同。原始 `ready_cycle` 只表示普通 DAG 条件，`cohort_denials` 是失败检查次数。所有 Down 都能在部分 SwiGLU 未退休时启动，不能用所有 DAG 前驱的最大周期覆盖流式条件。S256 存在权重共享，但无相同的单读者 Down 窗口。

### 第五块 Gate 的空间账目

[预算模型](../experiment/static_prefill/window_budget.py)从单层张量、完整读者、既有目录合并、角色和固定资源推导第一轮开启第二窗的空间。每核的长存残差和 RMS2 各占 64 页、4 项，合计 128 页、8 项。保留的 A 和首个 Down A 窗各 64 页。Down 和当前 Up 的 B 环共 16 页，尚在关闭的 Up C 占 16 页。Down 的 FP32 C 共 512 KiB，扣除现有 TE 私有 64 KiB，保护 448 KiB 即 112 页及 1 项。分发核还要为两个共享环预留 16 页及 2 项。Gate 和 Up 每个保留输出占 16 页及 1 项。

|角色|第五块 Gate|普通空页|可用目录项|是否满足 80 页和 17 项门槛|
|---|---|---:|---:|---|
|分发核|回写|80|55|是|
|分发核|保留|64|54|否|
|伙伴核|回写|96|57|是|
|伙伴核|保留|80|56|是|

此处 Up 保留。门槛含第二窗的 64 页与 1 项，以及 16 笔 DMA 余量。普通页不含 C 保护。该模型以当前对象的释放顺序为前提，容量只给出必要条件，不能证明段布局和实际授权。[预检和实际请求](../src/sst/elements/golem/hybrid/hybridRuntime.cc#L2595)仍由原逻辑处理，不合格时按末读与回收顺序继续。程序核查 C 保护、认领、借页类型、每块写 ACK、末读、关闭和最终归还。

### 跨组方向预测

[实验设计](../experiment/results/cohort_l1_20261217_01/design.json)在启动前保存，SHA-256 为 `925abfca45d59f25e8e85437b0f03535a38e46b9f47ecf222841769352428169`。按实际权重组逐组改变两核各自第五块 Gate 的候选资格，其余 14 核保持原配置。每个权重路径共享一份对照，新增 42 次干预与 2 次原图重复。两次重复逐字节匹配原执行的任务、准入、HBM 写、窗口、Down 读写、性能和计划。每个干预核的 Gate 要么写 65,536 B，要么没有 HBM 写，Up 均保留。计入旧的 6 个干预样本，共审核 50 次执行中的 800 个窗口，普通页、目录项和提前授权判断全匹配。

原样本 12/13 在训练前已知，单列且不计预测成绩。各列皆为**分发核保留减回写**的 TTFT 差，负数表示保留更快。预注册预测沿用首行的四个符号。对照复用且输入相同，不能把 28 个差值当成独立随机试验。

|组|原路径伙伴保留|原路径伙伴回写|直达伙伴保留|直达伙伴回写|
|---|---:|---:|---:|---:|
|12/13 旧样本|−13,446|+9,499|+17,845|−62,449|
|0/1|−11,984|+9,269|+70,661|−6,262|
|2/3|−22,954|−14,542|+43,733|+52,732|
|4/5|−6,207|−27,201|+25,474|−1,012|
|6/7|−34,079|−19,234|+34,557|+8,121|
|8/9|−10,412|−70,608|−11,891|+8,921|
|10/11|−10,421|−7,745|+22,332|+38,771|
|14/15|−37,114|+36,745|+3,873|+34,836|

- 7 个新组的 14 个组与路径组合里，5 个出现翻转，4 个翻转方向符合预测。只有 0/1 在两条路径上都复现旧样本。8/9 的直达翻转方向相反。TTFT 符号命中 17/28，LM 首发前的符号命中 10/28，组内最晚 Down 退休的符号命中 16/28。
- 27/28 的 LM 跨度变化绝对值大于首发前变化，27/28 与 TTFT 差同号。两路径间对应的 FFN 权重组时间线逐项相同。改变伙伴影响全图的现象存在，现有证据不支持把 TTFT 符号归结为伙伴输入等待。
- 让分发核保留使它的第五对 SwiGLU 等待增加 819,231 至 832,675 cycles。静态空间门槛可预测，这段长等待不代表首 token 会推迟同样的周期数。

[配对差值](../experiment/results/cohort_l1_20261217_01/final/contrasts.csv) · [翻转](../experiment/results/cohort_l1_20261217_01/final/flips.csv) · [窗口账目](../experiment/results/cohort_l1_20261217_01/final/budget.csv) · [组时间线](../experiment/results/cohort_l1_20261217_01/final/groups.csv) · [各核末退](../experiment/results/cohort_l1_20261217_01/final/lm_workers.csv)

## Down 窗内与跨窗

[分析脚本](../experiment/static_prefill/pipeline_trace.py)将 Down 每个 `(task, nt, kt)` 的操作数事件与同核实际阵列 MAC 启动配对。S1024 有 65,536 个 Tile，每个有两个组的 64 cycles MAC。每个任务首块无前驱，剩下 65,520 个间隔。下表的启动周期指前后两个 Tile 的第一组开始之差，全阵列空闲指本次首组开始减前次末组完成的非负部分。[分项](../experiment/results/cohort_l1_20261217_01/operands/down_summary.csv)和[本地端口](../experiment/results/cohort_l1_20261217_01/operands/down_ports.csv)可复核。

|S1024 原路径|间隔数|平均启动周期|全阵列空闲 worker·cycles|B 较晚且超出原有重叠的次数|B 对应的额外启动间隔 worker·cycles|
|---|---:|---:|---:|---:|---:|
|同窗连续 K|63,488|134.82|686,928|8,381|623,440|
|切换 N，K 窗不变|1,984|468.08|682,650|0|0|
|切换 K 窗|48|773.52|31,177|48|13,231|

每次按实际时序核对。以 P 表示上一次第一组 MAC 开始，D 为需求时刻，B 为本地读完成，下一次第一组启动的参照时刻为 `F=max(P+125,D+61)`。同一 TU 必须等上次 MAC 结束。需求周期已就绪与本周期才回调可见对应的调度衔接相差 1 cycle。B 额外间隔为 `max(0,B+62−F)`。S1024 所有间隔的残差为零。该式核验既有时序，未修改仿真。跨 K 的 B 本地读 ACK 到需求平均相差 274.65 cycles，表内 13,231 另含每次晚到带来的 1 cycle 衔接。

- 同窗 B 的 623,440 中，271,813 位于 B 写入目标槽完成前，351,627 位于写入完成后至本地读可见。前者含传递、等待和落地，后者含发起、翻译、排队和本地读。B 的 131,072 个本地读片段合计服务 2,359,296 cycles，排队 842,966 cycles。C 的 5,376 个本地读片段服务 96,768 cycles，排队 31,047 cycles。这些端口累计量含已隐藏的部分。
- S512 双读者路径计入全部 N 组。同窗 31,744、同 K 窗换列 768、K 窗变化 240 次。最后一项包括在新的 N 组重新从首 K 窗开始。单一事件有 2 cycles 残差，任务 8461、nt=4、kt=7 的 A 读较晚，对应此任务 `wait_a=2`。未把它记入 B。该形状的 C 存储方式与 S1024 不同。
- [分离 C 排空与恢复](../experiment/static_prefill/down_c_timing.py)先核对两次运行的程序、性能、任务、准入、窗口、写出和 ACK 轨迹一致，再按同核 Down 服务区间关联 TE 命令 tag 和阵列回执。S1024 共 2,032 次边界，[逐次记录](../experiment/results/cohort_l1_20261217_01/operands/c_boundaries.csv)与[按存储汇总](../experiment/results/cohort_l1_20261217_01/operands/c_summary.csv)。48 次跨 K 窗从末 MAC 到需求共 15,018 cycles。其中阵列排空和恢复各 3,120，二者之间 8,586，其余 192 为衔接。中间段平均 178.88 cycles，含 C 写、读、换窗与控制，缺少独立的全部 C 写返回时间。不能全部计作 C 单一端口服务。
- 864 次 LTCM 到 LTCM 的部分和换列平均全空闲 435.41 cycles，96 次私有到私有平均 327 cycles。两者处于不同列位置和并发负载下。当前固定私有容量只覆盖四块。不得据此假设额外私有 C 或无开销提前恢复。

## LM 写回如何阻塞第二批

[窗口化诊断](../experiment/static_prefill/lm_trace.py)和[事务核验](../experiment/static_prefill/lm_transport.py)只启用已有 GM、HBM 区间观测。三个 S1024 请求各匹配 23 项文件，含任务轨迹、原始输出镜像、驻留观测、验证、性能、程序和独立 golden。每个请求 32 个 LM 任务，Worker 0 两个输出本地保留，其余 30 个 HBM 写拆成 89 个 GM 片段和 7,512 笔 32 B 后端写。用 4 KiB 轮转地址逆映射、事务序号和实际时间检查覆盖与因果。

|S1024 样本|最长写请求至 Worker 完成|对应 Worker 和批次|最后返回片段的末笔事务从后端接收到首命令|首命令至后端回调|
|---|---:|---|---:|---:|
|原权重路径|304,656|2，第一批|304,453.6|0|
|直达|211,422|5，第二批|134,323.2|76,831.2|
|12 保留、13 回写加直达|29,001|9，第二批|28,518.4|0|

[逐任务](../experiment/results/lm_hbm_l1_20261217_01/final/lm_write.csv) · [分片](../experiment/results/lm_hbm_l1_20261217_01/final/fragments.csv) · [窗口内读命令](../experiment/results/lm_hbm_l1_20261217_01/final/sampled_reads.csv) · [逐文件哈希](../experiment/results/lm_hbm_l1_20261217_01/final/checks.json)

以 Worker 2 任务 27610 为例，写请求 4,022,432，最后一个 4 KiB 片段在节点 3 完成，Worker 完成于 4,327,088。65 cycles 在 GM 提交前，107.8 在发出至后端首次尝试，接收后至首条命令 304,453.6，后端回调至 GM 回包 29.021，余下 0.579 到 Worker 完成。下一批任务须在本核首批退休之后启动。这解释了为何相似的首批末次 MAC 周期可能伴随相差很大的第二批起点。

[后端](../src/sst/elements/memHierarchy/membackend/ramulator2Backend.cc#L410)的完成定义取 Ramulator 回调。首命令与回调可以在同 tick，无法据此推出物理写恢复耗时为零。[读写选择](../deps/ramulator2-2.1/src/ramulator/controller/controller_base.cpp#L403)受写队列水位和读队列状态影响。已有证据定位到后端接收后的等待，未逐周期测得通道读写模式、行冲突和刷新各自的因果份额。未修改内存控制器水位或仲裁。

**追踪限制**　通用运行器在验证成功后尝试统计完整 TU 占用率，因只选 GM/HBM 窗口而停止。三组原始诊断目录及日志均保留。独立核对输出后仅将这三组用于事务归因，未补造主机耗时、完整运行标记或 TU 占用率。通用性能表使用对应完整对照。编译器旧组合之一缺少环境快照，按同驱动哈希、调度和同构建回放后检验全部匹配文件。

## 输出列重排消融

[列区间分配](../experiment/static_prefill/lm_columns.py)保持 32 个任务、每个任务原有 TU 数和 K 顺序不变。把部分第二批列区间放在词表低地址，配对更新权重和输出的起点。目标是缩小第一批跨页写回数，平手时再看第二批。没有收益则保留原图。所有列依旧按原位置供 argmax 读取。[七形状结果](../experiment/results/lm_columns_l1_20261217_01/final/alignment.csv)中变化量为重排减原图。

|形状|首批页片段变化|原路径 TTFT 变化|直达 TTFT 变化|
|---|---|---:|---:|
|S17|45 → 30|−16,518|+23,402|
|S64|45 → 30|−19,696|+451|
|S65、S65 窄|45 → 45|0|0|
|S256|45 → 30|+1,461|−25,335|
|S512|30 → 30|0|0|
|S1024|45 → 30|−33,858|+46,626|

等权 TTFT 比值几何平均在原路径为 0.99470，直达为 1.00309。三个未触发形状复用同图结果，不重复计为新运行。S1024 原路径首批最大写回仍达 268,513 cycles。S256 原路径有 8 个 Down 在 LM 首发后退休，直达有 6 个。两对首发前的任务退休记录均逐字节归一核对。原路径 residual2 写及 Final Norm 读各少 32,768 B，直达 residual2 读多 20,480 B。因并发执行，不能假定所有前序算子在 LM 首发前已经清空。[并发变化](../experiment/results/lm_columns_l1_20261217_01/final/concurrent_changes.csv)

## B3 至 B6 的受限动作与校准

[规划器](../experiment/static_prefill/ffn_planner.py)只在单读者、同核持有输入、Down 为 64×2048×8192 且 Gate/Up 为 64×512×2048 的完整条带上工作。第 1 至第 8 对保留已有决定，第 9 至第 16 对共 16 个对象，每核恰好两个 64 KiB 候选名额。这是同预算的候选资格，运行时依旧可拒绝或回写。没有增加常驻 SRAM。每个候选有四个 16×512 SwiGLU 读者。通过原地址加列偏移以及真实消费者列表定位，不用训练任务号作为新图任务号。

|策略|利用的信息和实际动作|
|---|---|
|B3|同构建手写 joint+role。晚段为第 9 对的 Gate 和 Up|
|B4|以省下的写回重读字节除以占用页周期为目标。对象大小和读取次数相同，在全回写训练轨迹上按从生产者退休到末读退休的时长升序，落在第 16 对。与旧 tail 控制的候选、程序和全部计划对照|
|B5|本核独立。按每个对象的原输出等待减本核同形状本地输出等待中位数排序。做相同状态扩展的独立加和求解，并断言每核结果与单独排序相同|
|B6|同一组的两核对相同 weight epoch 做联合选择，用较晚的本地 GEMM 完成时刻估计汇合收益。合法候选、名额、平手规则和遍历预算与 B5 相同|

[训练轨迹](../experiment/results/overlap_l1_20261217_01/runs/s1024-drop)仅取 S1024、8 个 KV 头、种子 11、原权重路径、晚段全回写。未使用新 7 组的 TTFT 选策略。校准的本地 `wait_output` 中位数为 577 cycles，248 个早段实际保留输出均为此值。用 `HYBRID_GEMM_DIAGNOSTIC.end` 取本地完成，早于[权重组的完成与释放回执](../src/sst/elements/golem/hybrid/weightShare.h#L60)。`GEMM_WINDOW_FLOW.wait_output` 包含输出未完时的等待。训练数据只用于离线排序。所有主动传递仍走原硬件路径。

令每侧本地结束为 E，估计可隐去的等待为 S，是否保留为 x。B6 对每个 epoch 的打分是 `max(E₁,E₂) − max(E₁−x₁S₁,E₂−x₂S₂)`。B5 对同一选择使用 `x₁S₁+x₂S₂`。固定原轨迹，状态由序号及两侧已选数构成，每次最多四个动作。只有相同已选数的前缀才比较分值。输出资格不预支物理页或端口。该简化目标未推演新计划改变后的共享队列、组间相位、回收延迟与末段竞争，不能把分值之和视为 TTFT 预测。

- [校准记录](../experiment/results/ffn_plan_l1_20261217_01/profile.json)和[求解记录](../experiment/results/ffn_plan_l1_20261217_01/search.json)中每组 B5/B6 各 340 次可行转移。每组小图的独立参照穷举 `C(16,2)²=14,400` 种组合。8 组全部达到简化目标最优。5 组改变对象选择。按同一 B6 目标评估，B4、B5、B6 分别累计 17,456、18,368、23,971 组·cycles。
- [配对排序上界](../experiment/static_prefill/paired_bound.py)对每侧有 u 个单独保留的情形，分别取前 2−u 个共同保留收益及每侧前 u 个独占收益，再对 u 取最大。放宽了三个列表互斥条件，构成上界。8 个实际组中，直接选择共同保留收益最大的两个 epoch 就达到上界，与 B6 逐对象相同。[逐组核对](../experiment/results/ffn_plan_l1_20261217_01/paired_bound.csv)有证据支持简化排序。人工小图反例中配对排序只能取得 35，最优为 65，故不能推广成无条件定理。
- 本次主机累计观测为提取校准数据 531,689,090 ns，B4 排序 60,448 ns，B5 求解 1,558,686 ns，B6 求解 1,785,898 ns，穷举 391,657,729 ns。进程截至搜索完成的峰值 RSS 为 94,828 KiB。单次主机观测包含 Python 解释器开销，独立于加速器时间。不含整图序列化、输入准备和 SST。B5 可直接排序，无需在实际部署中保留双侧枚举。
- 预留输入中本轮使用 S128 和 S1024、4 个 KV 头，两者种子均改为 23。前者有 FFN 权重组，未触发单读者对象选择，保留原计划。后者层宽、FFN 和核数不变，使用相同逻辑决策，不用其测量重新拟合。该测试同时改变 KV 头数与输入，不能分离二者。S2048 等仍为预留形状。
- 同一组的跨核差额用实际 release 和后续派发闭合。每次从两侧较早派发到较晚本地 GEMM 完成，再到较晚退休，最后到下一对的首次派发。每组 16 次任务加 15 个衔接间隔等于该组晚段跨度。不同组的跨度会重叠。比较保留所有反例，不把求解器内部目标改善当成加速证据。

### 规划器的全图结果

下表均为 1,024 token、单层完整 TTFT。将输出列重排和权重页对齐分开，只有标明重排的行改变输出列区间。原路径与直达在各自的同构建行内比较。

|输入|LM 布局及路径|B3|B4|B5|B6|B6 减 B5|
|---|---|---:|---:|---:|---:|---:|
|原输入|原布局，原路径|4,527,610|4,504,886|4,519,433|4,514,080|−5,353|
|原输入|原布局，直达|4,401,435|4,402,187|4,417,331|4,438,838|+21,507|
|原输入|列重排，原路径|4,493,752|4,549,282|4,524,106|4,486,112|−37,994|
|原输入|列重排，直达|4,448,061|4,432,187|4,400,513|4,440,390|+39,877|
|留出 KV4|原布局，原路径|4,582,101|4,559,449|4,464,737|4,407,259|−57,478|
|留出 KV4|原布局，直达|4,454,744|4,446,191|4,491,515|4,445,597|−45,918|
|留出 KV4|列重排，原路径|4,567,968|4,555,970|4,489,238|4,534,352|+45,114|
|留出 KV4|列重排，直达|4,423,228|4,429,687|4,461,171|4,433,579|−27,592|

原输入四对的 B6/B5 几何平均为 1.00107，留出为 0.99515。留出对 B3、B4 分别降低 1.14%、0.94%。跨这两个输入和上述四种背景，B6 比 B5 快 5/8，几何平均降低 0.19%。两份输入不能代表形状分布。未改变第 9 对前的规则，不能据此称为通用多核算法验收。

|B6 减 B5|训练输入|留出 KV4|
|---|---:|---:|
|晚段生产跨度合计，组·cycles|−7,987|−15,727|
|晚段全组跨度合计，组·cycles|−8,055|−15,573|
|最后 Gate/Up 退休|+116|−3,625|
|最后 Down 退休|+5,539|+2,252|
|首个 LM 派发|+2,497|−871|
|五个选择变化组的局部改善数|4|3|
|八组预测绝对误差均值，cycles|2,170|2,749.25|

在同一输入中，这几项前段指标在四个背景下相同。训练输入中策略未变的 10/11、12/13 组也分别多花 2,638、2,683 个生产 cycles。留出输入的 0/1、4/5 组预测收益为正，实际多花 1,104、1,742 cycles。组外干扰和决定末次退休的那条路径需要建模。观测到的局部差值不构成对 TTFT 的直接因果估计。

[36 组全图汇总](../experiment/results/ffn_plan_l1_20261217_01/verified/final/summary.csv) · [独立增量](../experiment/results/ffn_plan_l1_20261217_01/verified/final/comparison.csv) · [排名与误差](../experiment/results/ffn_plan_l1_20261217_01/verified/final/prediction.csv) · [真实驻留、回退和最后读者](../experiment/results/ffn_plan_l1_20261217_01/verified/final/suffix_tasks.csv)

### 以最强通用布局复查协作增量

复用训练输入和完全相同的 FFN 决策，只改变 LM 只读权重布局。核对同一策略移址前后的计划、输入与 LM 首发前退休记录。末两列为 B6 相对 B5 的增量，单位 cycles。

|页对齐后的路径|B3|B4|B5|B6|TTFT 差|LM 跨度差|
|---|---:|---:|---:|---:|---:|---:|
|原路径|4,265,549|4,300,588|4,253,013|4,270,426|+17,413|+14,896|
|直达|4,244,495|4,259,343|4,245,977|4,258,755|+12,778|+10,259|

[交叉消融](../experiment/results/ffn_page_l1_20261217_01/final/comparison.csv)中 B6 两次都劣于 B5。加上上面八对，B6 五胜五负，TTFT 比值几何平均为 0.99919。没有稳定增量。页对齐直达下手写 B3 最快，保留它作为下一轮强对照。当前证据支持先改善布局与供数，继续研究组间资源依赖，不采用新的默认驻留策略。未对 KV4 留出输入重复权重页对齐矩阵，该组合的泛化仍待核验。

### 交付与保留

- [汇总审计](../experiment/results/l1_pipeline_20261217_01/summary.json)按唯一运行路径计数。44 次跨组实验、8 次输出列重排、12 次只读权重放置、2 次留出对照、28 次受限规划、6 次交叉验证，共 100 次完整运行。历史控制复用及 3 份局部追踪不重复计入。2,303,600 个任务，2,218,164 项张量逐位通过，KV、首 token、架构和资源清账均通过。1,312 笔 Down C 保护兑现，172,032 个 A Tile 逐项核对写入、末读和关闭。DMA 页拒绝和目录、段拒绝均为 0，非 DMA 容量拒绝合计 3,686 次，含重试。
- [86 项回归测试](../experiment/results/l1_pipeline_20261217_01/tests.log)通过。既有 test_attention_concurrent.py 在读取临时 manifest 时发出 ResourceWarning。逐位检查与对照不依赖该文件。
- 规划器两批父进程曾以状态 143 退出，9 个中断用例原样保留，控制台未显示信号来源。检查进程后只补跑未完成项。最终使用 [verified 目录](../experiment/results/ffn_plan_l1_20261217_01/verified/resumed.json)，其中 8 个已验收用例链接原目录。部分高并发启动因空间余量检查停止，按较低并发补齐预注册矩阵。以最终项目列表和完整审核为准。
- 本轮目录合计约 360 GiB，含与历史图共享的只读硬链接。完成时文件系统剩余约 24 GiB，复跑前重新检查空间。保留全部输出、节点镜像、日志、诊断记录和中断现场。未使用先前任何清理授权。新建全量实验需要另备空间。可直接读取本机已完成的 final 表，不用重跑 SST。

## 复跑入口

下列命令从项目根目录执行。只用新目录，依赖本机冻结图、SST、Merlin、memHierarchy、Ramulator2 和 SIMD 参考库。所有图都使用 L1；若从空环境开始，先按[单层准备流程](PREFILL_TU_L1_20261217_ZH.md)构建匹配图及 split+seam 对照，按[首轮实验](PREFILL_OVERLAP_L1_20261217_ZH.md)恢复训练和参照用例。核对可用空间后按需运行各段。本轮各矩阵的原始记录无需重跑即可分析。

```bash
root=$(mktemp -d "$PWD/experiment/results/l1_research.XXXXXXXX")
tools=experiment/static_prefill
ov=experiment/results/overlap_l1_20261217_01
python3 "$tools/cohort_l1.py" "$root/cohort" --design
python3 "$tools/cohort_l1.py" "$root/cohort" --jobs 4
python3 "$tools/cohort_analysis.py" "$root/cohort" "$root/cohort/final"
python3 "$tools/pipeline_trace.py" "$root/operands" "$ov"/runs/{s1024-trace,s512-trace,s1024-tail+trace}
python3 "$tools/down_c_timing.py" "$root/operands"

for c in s1024-base s1024-dma s1024-leader+peer+dma; do
  python3 "$tools/lm_trace.py" "$ov/runs/$c" "$root/hbm" || exit 1
done
python3 "$tools/lm_transport.py" "$root/hbm" "$root/hbm/final"
python3 "$tools/lm_columns.py" "$root/columns" --design
python3 "$tools/lm_columns.py" "$root/columns" --jobs 3
python3 "$tools/cohort_analysis.py" "$root/columns" "$root/columns/final"
python3 "$tools/lm_placement.py" "$root/weights" --jobs 2
python3 "$tools/lm_placement_check.py" "$root/weights" "$root/columns" "$root/weights/final"

for s in s128 s1024-kv4; do
  python3 "$tools/holdout_l1.py" "$root/holdout" "$s" || exit 1
done
python3 "$tools/plan_l1.py" "$root/planner" --design --lm "$root/columns" --hold "$root/holdout"
python3 "$tools/paired_bound.py" "$root/planner" "$root/planner/paired_bound.csv"
python3 "$tools/plan_l1.py" "$root/planner" --jobs 3
python3 "$tools/plan_analysis.py" "$root/planner" "$root/planner/final"
python3 "$tools/ffn_page.py" "$root/cross" --design --placement "$root/weights" --planner "$root/planner"
python3 "$tools/ffn_page.py" "$root/cross" --jobs 2
python3 "$tools/ffn_page_check.py" "$root/cross" "$root/cross/final"
python3 "$tools/l1_evidence.py" "$root/evidence" --cohort "$root/cohort" --columns "$root/columns" \
  --weights "$root/weights" --planner "$root/planner" --holdout "$root/holdout" --cross "$root/cross"
python3 "$tools/plot_lm.py" "$root/timeline.html" "$root"/{columns,cohort,planner,weights,cross}/final
python3 -m unittest discover -s experiment/tests
```
