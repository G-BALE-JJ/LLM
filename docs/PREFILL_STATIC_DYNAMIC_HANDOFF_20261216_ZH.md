# Prefill 交接｜编译期静态规划、LTCM 动态分配与流水重叠

> 2026-12-16 更新　[本轮实现与联合结果](PREFILL_STATIC_DYNAMIC_RESULTS_20261216_ZH.md)和[编译复查入口](../experiment/static_prefill/README.md)已整理。按本轮决定，目标 CPU（Vanadis）的完整调度成本暂缓接入。已把接口缺口、隔离实测、复查命令和后续验收要求记录在[控制开销审计](PREFILL_STATIC_CONTROL_20261216_ZH.md)。本轮以固定硬件 SST 全图比较为准。

交接日期 2026-12-16。工作目录 `/data/jjgong/LLM`。本文件可直接交给新会话执行。上一轮 FFN 的 25 组实验已经结束。本轮待完成的是编译器实现、控制接口审计和新一轮联合验证。

## 1. 新会话任务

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
