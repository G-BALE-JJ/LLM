# LTCM manager 分阶段调度与 Prefill 全图重评

在 72 项、4 段、4 KiB 页和每 worker 2 MiB 的主配置下，建议将 `PIPELINE=2` 用作后续 1 GHz 实验基线。与上一轮通过时序的固定 8-cycle 方案相比，7 种形状的 TTFT 均下降，范围为 21.38% 至 36.77%。S1024 的 DMA 落地等待 p95 上升，分段限制也开始影响分配。保留原默认配置，复现时显式选择模式。

## 时序与吞吐

[RTL](../experiment/rtl/ltcm_manager/ltcm_manager.sv) 用一套分配状态机和一条独立的访问通路。分配按各状态最后一级寄存器就绪时间写回。pin、close、unpin 共享引用计数更新，每 6 cycles 可并发接纳一组兼容请求，同槽 close 优先于 pin。首段能覆盖整个请求时，地址计算与边界检查并行完成。跨段请求固定接纳时的目录视图，逐段查找，停用原翻译缓存。分配与回收仍互斥使用位图写端口，空闲时先处理可回收对象。回收锁定一个物理段后倒序归还，跨段重新选取。等待响应消费期间保持 valid 和数据稳定。

|主配置，同版源码与映射流程|固定步长 `PIPELINE=1`|分开调度 `PIPELINE=2`|
|---|---:|---:|
|最差建立裕量 ps|+8.7|+52.2|
|最差保持裕量 ps|+31.5|+31.5|
|建立 TNS ns|0|0|
|标准单元面积 µm²/worker|337,581|328,439|
|单页分配延迟 / II，cycles|63 / 64|26 / 27|
|连续两页分配延迟，cycles|63|31|
|前方 8 个单页空洞，两页分配延迟，cycles|127|95|
|首段翻译延迟 / II，cycles|15 / 16|5 / 6|
|跨两段样例翻译延迟，cycles|31|23|
|最后一次 unpin 写回后至首个回收页，cycles|8|8|
|同一段内连续回收 II，cycles|8|2|

延迟从握手采样沿计至响应可见，II 为连续接纳或归还的间隔。分配不含额外回收等待，响应及时接收。单页对象的回收仍需重新选槽。面积下降 2.71%，不含数据 SRAM 和系统端完成通知存储。[对照数据](../experiment/results/ltcm_ii_20261214/timing.csv) · [新版 STA](../experiment/results/ltcm_ii_20261214/verify/synth/d72-s4-p4096/timing.log) · [RTL 测试](../experiment/results/ltcm_ii_20261214/final-regress.log)

Yosys 0.23、ABC、OpenSTA 2.0.17，Nangate45 typical，1 ns 时钟，理想时钟树、BUF_X1 输入驱动、5 fF 输出、零接口延迟、功能态复位。无多周期例外。两版唯一未约束端点均为直接接零的 q_run_end_mask[0] 数据脚。新版关键路径从目录写槽号到段首地址寄存器。结论限于主配置布线前单角，尚无布线寄生、时钟偏斜与多角签核。

## 同构建全图对照

纯 Prefill，2 层、16 workers。标准模型 H2048、FFN8192，窄模型 H1024、FFN4096。各对使用相同的冻结任务图、权重、数值检查、统一 SRAM 准入、残差目录共享和 QK 工作区保护。TTFT 从请求开始计至首 token 写回确认，每 1,000 SST ticks 对应 1 cycle。HBM 列为 Prefill 逻辑读写字节数之和的变化，新版减对照。

|形状|固定步长 cycles|分开调度 cycles|减少 cycles|降幅|HBM 变化 B|
|---|---:|---:|---:|---:|---:|
|S17|1,867,707|1,468,351|399,356|21.38%|+669,184|
|S64|2,224,280|1,715,947|508,333|22.85%|+175,616|
|S65|3,667,321|2,639,371|1,027,950|28.03%|+206,208|
|S65 窄模型|1,848,349|1,416,373|431,976|23.37%|+302,848|
|S256|5,109,347|3,399,631|1,709,716|33.46%|+3,601,920|
|S512|7,923,951|5,182,765|2,741,186|34.59%|−10,617,344|
|S1024|17,163,927|10,852,717|6,311,210|36.77%|−87,957,504|

[配对结果](../experiment/results/ltcm_ii_20261214/pairs.csv) · [全量指标](../experiment/results/ltcm_ii_20261214/summary.csv)。历史 72 项架构模型 S1024 为 9,148,646 cycles，其 RTL 未通过 1 GHz。新版比该理想周期数多 1,704,071 cycles。这里的 36.77% 以通过时序的固定步长实现为对照。

### S1024 历史基线和统计口径

[12 月 12 日的 72 项实验](LTCM_DIRECTORY_72_20261212_ZH.md)已启用 `ltcm_rtl_timing`。三组复用同一个 program、schedule、residency 和 golden 文件。旧版采用功能 RTL 的单步周期，建立裕量 −3.4794 ns。对比旧版时还存在 SST 构建差异，下面给出观测值，不把差值全归到某条路径。

|S1024 指标|历史单步|固定步长|分开调度|
|---|---:|---:|---:|
|TTFT，cycles|9,148,646|17,163,927|10,852,717|
|单页分配 II，cycles|8|64|27|
|首段翻译 II，cycles|2|16|6|
|成功翻译请求|8,312,097|8,611,826|8,271,226|
|翻译反压次数|3,103,782|412,956,321|69,865,471|
|页容量拒绝次数|5,211,033|536,973|1,102,297|
|其中 DMA 落地页拒绝|5,210,217|536,020|1,101,335|
|DMA 遇到管理器忙，worker·cycles|9,070,759|39,885,472|22,093,424|
|受阻需求 DMA 落地等待 p95，cycles|90|64|77|
|分配器目录拒绝 / 分段拒绝|0 / 0|0 / 0|0 / 18|

以相同残差里程碑重算，新版比历史单步多出的 1,704,071 cycles 中，两层 Attention 区间增加 1,327,935，FFN 增加 379,901，Embedding 增加 5,760，末段减少 9,525。这些是时间区间差，无法据此单独分解各硬件改动的贡献。

[翻译入口](../src/sst/elements/golem/ltcm/ltcmManager.cc#L346)每次对合法范围调用 pin，若未处于接纳拍、对象或扩展尚未可见、在途额度已满或上一笔翻译未结束，就累加一次反压。重试可重复计数，多个 worker 也能同时计数。原计数器没有按上述原因拆分。

[DMA 落地端口](../src/sst/elements/golem/hybrid/networkMemory.h#L115)没有可复用落地页时尝试申请。管理器先判忙，再检验目录和页预算。失败后保留队首请求，下一次尝试重新计数。页预算包含受保护页、试分配和保留余量。以新版 worker 7 的任务 27087 为例，cycle 4,223,160 认领 Down C 时仍有保护页被借用，cycle 4,223,513 重试，cycle 4,223,544 取得授权，cycle 4,224,554 首次启动。该次拒绝对应 384 cycles 的首次拒绝至授权间隔。具体分支见[分配器](../src/sst/elements/golem/ltcm/ltcmManager.cc#L91)和[认领记录](../experiment/results/ltcm_ii_20261214/claims.csv)。

[历史全图汇总](../experiment/results/ltcm_directory_trim_20261212/summary.csv) · [历史各 worker 计数](../experiment/results/ltcm_directory_trim_20261212/runs/s1024-d72/trace.csv.ltcm.csv) · [两种分阶段方案](../experiment/results/ltcm_ii_20261214/summary.csv)

### S1024 的收益和代价

- 按 Embedding、两层残差写回和首 token 划分互不重叠的全图区间。两层 Attention 合计节省 3,232,146 cycles，两层 FFN 节省 2,882,448 cycles，其余节省 196,616 cycles。阶段是里程碑之间的墙钟周期，允许算子重叠。[阶段表](../experiment/results/ltcm_ii_20261214/stages.csv)
- 任务就绪到派发的正等待总量从 97,541,441 降至 59,001,065 task·cycles，提前派发另记。worker 服务总量从 261,577,115 降至 169,180,814 worker·cycles。SwiGLU 排队总量从 70,389,876 降至 43,595,779 task·cycles。PV 首读到 ACK 的 p95 从 467 降至 115 cycles，QK 同项从 668 升至 1,020 cycles。这些累计指标有并发重叠，不能与 TTFT 相加。[算子表](../experiment/results/ltcm_ii_20261214/operators.csv)
- HBM 读取减少 90,251,264 B，写入增加 2,293,760 B。LTCM 平均占用率从 41.44% 升到 42.32%，每 4096 cycles 采样并按持续周期加权的已发布驻留率从 21.63% 升到 21.90%。峰值目录占用从 47 升到 64 项。DMA 因分配器忙而等待的总量从 39,885,472 降至 22,093,424 worker·cycles，需求落地等待 p95 从 64 升到 77 cycles。
- S1024 新版有 1,102,297 次页容量拒绝，其中 DMA 落地 1,101,335 次，FFN 联合申请 411 次，输出 536 次，Down C 认领 15 次。相对对照的 536,973 次，增长主要来自 DMA。另有 9 个任务分别在联合申请和输出申请各遇一次分段拒绝，合计 18 次，9 个任务均完成。计数包含重试。14 个运行的分配器目录拒绝均为零。[拒绝归因](../experiment/results/ltcm_ii_20261214/pressure.csv)
- S512 从零增加到 2,600 次页容量拒绝，DMA 落地占 2,046 次，预取 472 次，FFN 联合申请 61 次，输出 20 次，工作区 1 次。页占用峰值达到 100%，目录峰值 65 项，已发布驻留率从 4.88% 增至 6.73%。后续优先检查 DMA 落地的页等待与碎片，当前数据不足以支持扩目录。

### 进展和验证边界

S1024 两版各有 32 笔 Down C 承诺。逐笔检查保护生效、首块写 ACK、认领完成和首次启动的先后顺序。每版各 15 笔发生一次页重试，首次被拒至成功认领最长从 1,287 降至 387 cycles。全部兑现且无未释放承诺。[逐笔证据](../experiment/results/ltcm_ii_20261214/claims.csv)

14 个运行均通过架构、KV、151,038 项累计张量逐位检查、页与目录、DMA 落地清账。两版主配置零延迟门级仿真各匹配 5,710 个 RTL 事件。新版 8 组几何的 RTL/SST 重放共匹配 49,623 个事件与 42,179 次物理页归还，另测同拍 pin、close、unpin 冲突和响应反压。[重放记录](../experiment/results/ltcm_ii_20261214/replay.csv) · [新版门级结果](../experiment/results/ltcm_ii_20261214/verify/check.log)

全图由 SST 执行，[14 份构建记录](../experiment/results/ltcm_ii_20261214/builds.csv)中实际加载的库相同。并行综合期间溯源记录包含三个 RTL 文件哈希，已用同一测试台复跑，按模式比较主配置的事件文件逐字节一致。该验证未覆盖所有可能输入。全图运行后仅对旧同步模式修正完成端口的行为，两个分阶段模式重新构建后均通过重放。[版本核对](../experiment/results/ltcm_ii_20261214/equivalence.log) · [同步模式补丁](../experiment/results/ltcm_ii_20261214/legacy-only.diff)

SST 用每个存活槽的一次关闭通知和 64 个在途 pin 的完成额度，分别按 close、unpin 的接纳节拍串行更新可回收时间。同步调用仍可提前看到失败原因，响应按自动接收建模。全图结果是经 RTL 校准的性能估计。配对比较衡量组合改动，不能单独归因给某一条流水线。

## 复现

从 LLM 根目录运行。分阶段模式使用 `experiment/ltcm_geometry.py --manager-pipeline split`，固定步长用 `--manager-pipeline fixed`。主配置另需指定 `--page-bytes 4096 --directory-entries 72 --segments 4`。全图对照使用[冻结输入脚本](../experiment/results/ltcm_ii_20261214/cases.py)。以下命令复核本机归档并在新目录验证新版。

```bash
(
  cd experiment/results/ltcm_ii_20261214
  python3 audit.py && python3 metrics.py && python3 pressure.py
)
cd experiment/rtl/ltcm_manager
eda=/data/jjgong/.cache/ltcm-eda
v=/data/jjgong/.cache/gm-alignment-tools/verilator-4.038/usr
export PATH="$eda/usrroot/usr/bin:$v/bin:$PATH" VERILATOR_ROOT="$v/share/verilator"
out=$(mktemp -d)
PIPELINE=2 bash map_timing.sh 72 4 "$eda/Nangate45.lib" "$out/synth/d72-s4-p4096"
bash replay_pipeline.sh "$out" 72 4 4096 split
bash check_mapped_72.sh "$out" "$eda/Nangate45.lib" split
```
