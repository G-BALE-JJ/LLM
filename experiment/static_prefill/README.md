# 静态 Prefill 编译和验证

这个目录包含项目自研的离线任务图编译器原型。输入是现有 Program/Replay 生成的纯 Prefill 描述符、manifest 和独立 golden，输出是新的标准任务镜像、依赖表、LTCM 计划和可审阅的 IR。执行端继续使用原 SST Runtime。不会生成 RISC-V 指令、创建物理页、在运行时重排矩阵或替换默认策略。

## 单层实验

当前单层 Projection 采用 v0.2。请按[复现说明](../../docs/PREFILL_V02_PIPELINE_20261218_ZH.md)使用 [v02_l1](v02_l1.py)、[v02_matrix](v02_matrix.py) 和 [v02_audit](v02_audit.py)。只读查看可以直接打开[逐组结果](../../docs/PREFILL_V02_RUNS_20261218.csv)。历史冻结图及旧构建只用于回放。

12 月 17 日的纯 Prefill 使用 [tu_l1.py](tu_l1.py) 的单层图与同构建对照，见[单层配置](../../docs/PREFILL_TU_L1_20261217_ZH.md)。当时的[流水与协作报告](../../docs/PREFILL_L1_PIPELINE_20261217_ZH.md)包含全部复现命令和[交互式时间线](../../docs/PREFILL_L1_TIMELINE_20261217.html)。仅分析先看 `experiment/results/l1_pipeline_20261217_01/verified.csv`。下列入口均保留已有依赖、TU 和调用端默认设置。

|目的|生成和执行|独立核验|
|---|---|---|
|共享组预注册和第五块 Gate 配对|[cohort_l1.py](cohort_l1.py)|[cohort_analysis.py](cohort_analysis.py)、[group_timing.py](group_timing.py)、[window_budget.py](window_budget.py)|
|Down 同窗、换列和部分和|已有被动轨迹|[pipeline_trace.py](pipeline_trace.py)、[down_c_timing.py](down_c_timing.py)|
|LM 读写及地址布局|[lm_trace.py](lm_trace.py)、[lm_columns.py](lm_columns.py)、[lm_placement.py](lm_placement.py)|[lm_transport.py](lm_transport.py)、[lm_placement_check.py](lm_placement_check.py)|
|B3 至 B6 和页对齐交叉验证|[holdout_l1.py](holdout_l1.py)、[plan_l1.py](plan_l1.py)、[ffn_page.py](ffn_page.py)|[plan_analysis.py](plan_analysis.py)、[ffn_page_check.py](ffn_page_check.py)、[l1_evidence.py](l1_evidence.py)|

复跑应选新目录并按可用空间控制并发。完整实验保留独立的节点输出、组装输出、日志和验证，已有原始数据及中断现场不得覆盖。以下旧入口用于两层存档复查。

## 快速复查

从项目根目录运行，选一个新目录。以下命令只做编译和离线验证，不启动 SST。

```bash
work=$(mktemp -d "$PWD/experiment/results/prefill_static_review.XXXXXXXX")
python3 experiment/static_prefill/compiler.py --workspace "$work" --policies direct static joint joint+role
python3 -m unittest discover -s experiment/tests
```

如果已经有一个兼容的原始 direct 请求，用下面的入口生成可执行的独立任务镜像。该图应为最终 Replay 版本，使用 4 Manager、16 Worker、两层、d64、标准 packed 权重、当前 QK lookahead、精确依赖和 4 KiB/72/4 direct 配置。支持的七种形状见 [inputs.py](../persistent_prefill/inputs.py)。不应把已消除 Copy、已变换 Q 布局或带 Decode 的图再作为源图。

```bash
python3 experiment/static_prefill/compiler.py --workspace "$work" \
  --source experiment/results/ffn_early_20261216/s1024-base --policies static joint joint+role
```

## 运行与复现

需要本机 SST、Open MPI 的本地套接字权限、已保留的七个原始输入和旧对照的网络库。每次启动检查网络与 Ramulator 哈希。构建放在新工作区。完整图的 init 和 out 文件各四个，按页写成独立可寻址的稀疏文件。可共享的只读 init 在启动前与新输出逐字节核对，SST 只映射自己私有的 out。原始节点、日志、组装输出及观察记录默认全部保留。建议分批，先核对磁盘。下列命令不自动删除任何实验数据。

```bash
python3 experiment/static_prefill/campaign.py --workspace "$work" --jobs 3 \
  s1024:direct s1024:static s1024:joint s1024:joint+role
python3 experiment/static_prefill/verify.py "$work" --output "$work/recompiled" --jobs 2
python3 experiment/static_prefill/audit.py "$work" --output "$work/summary"
python3 experiment/static_prefill/image_inventory.py "$work" "$work/inventory"
```

- 同一构建比较七种形状时，将上方形状名依次换为 s17、s64、s65、s65-h1024、s256、s512、s1024。也可传入多个 `形状:策略`。基准 direct 原样读取已有冻结输入。S1024 的 ffn 对照使用 replay/s1024-packednineweight，其他形状使用各自的 direct 源图。verify.py 统一从未变换的 direct 图重建，包括 ffn 的打包与裁剪。
- 每次只向新目录生成文件。中断后先核对正在运行的进程、`logs/`、`runs/*/sst.log`、`validation.json`、`host_timing.json` 和 `complete.json`。已完成的相同用例可跳过。遇到残缺结果时保留原目录，只在另一新工作区重跑缺失用例，并先核对库与输入。verify.py 可以在源码未变化时向原验证目录补充新用例。audit.py 每次用新的输出目录。
- 每组复查读取真实任务 ID，交叉核对两条退休轨迹、完整输入、逻辑 oracle、KV、架构、流量、回收、末读 ACK 和 Down C 的保护/认领。时间列单位为 cycles，1,000 SST ticks 为 1 cycle。墙钟时间为主机秒。task·cycles、worker·cycles 和重叠长度与 TTFT 分开。
- 如果按明确授权清理过节点，保留相应 inventory JSON、program.bin 和 output.bin。可用 `python3 experiment/static_prefill/image_inventory.py --restore "$work/inventory/s1024-static.json" "$work/restored-s1024-static"` 在新目录恢复原始节点并校验 SHA-256。该工具从原始输入和真实组装输出重建，完全不读取 golden。

## 方案口径

|策略|含义|
|---|---|
|direct|原冻结控制，验证原任务、输入、网络、准入及任务轨迹逐字节一致|
|static|只改离线计划。最终 Copy 跟随第一级 Copy，完整 Q 块使用按 head 布局，符合条件的 Gate/Up 输出按 64×512 排列。单读者 Down 的共享权重 Leader 保留前 6 对、其余保留前 7 对。双读者的完整保留输入不再另做 RMS2 副本。末行优先并平衡 LM 第二波。原运行时控制开关不变|
|joint|同样的拼接、Q 布局、重复副本裁剪与尾段，合入已有 FFN 9 对上限、DMA 借页预算、提前第二窗和共享权重直达，单独列为联合候选|
|joint+role|在 joint 上对单读者、共享权重 Leader 的第五对 Gate/Up 仅保留 Up 作为驻留候选。Gate 沿用原 HBM 路径，为第二窗留出普通页|
|spread / owner / single / inline|最终 Copy 跟随第一级、两级都跟随在线更新、只保留一次 Copy、最后在线更新直写。按因果行块核对生产者、独占区间和 Wo 读者|
|headq / pack|离线转换 Q 或 Gate/Up 地址和步长，逆排逐位验证。统一策略只在存在至少一个完整 Q 块时启用 headq|
|limit / budget / cap7|统一前 7 对、按 Leader 角色限额并裁去重复 RMS2 副本、前 7 对加已有 DMA 借页预算|
|ffn / role / rolepair / upfirst|旧 FFN 候选、第五对 Leader 少留 Gate、第五对两块均落 HBM、同对内先 Up 后 Gate|
|sharedA|识别双 Worker 连续复用的完整 Gate/Up 输入，跳过额外的 RMS2 副本计划，保留原 HBM 生产者和正常需求读|
|qkv / stripe / norm|按 KV 组排序投影与 RoPE、再将合格全宽 Q/K/V 分成两组 N 块、按行带重排 Norm。保持每个 GEMM 的 K 和 KV 提交|
|last / lm|末 token 所在归约先行、第二波词表块均衡，保留所有行、词表和 argmax 次序|

独立变换用 `+` 组合。统一策略 static、joint 和 joint+role 作为完整名称使用。编译器拒绝未识别的参数或互斥的拼接方式。组合方案不保证单项收益可加。

## 审计文件

- `compile.json`、`attention_tiles.json`、`original_task_ids.json` 记录规则展开、变换前 ID、两级 Copy 及最终生产者和所有 Wo 读者。原始 ID 是输入图中的序号，输出 ID 为执行图中的序号。分析时不要按 wave 做唯一键。
- `edges.csv.gz` 记录 RAW、WAR、WAW、状态递推、KV 提交、TE/SFU 顺序和可复用 B 前驱。原始图是单赋值区域，检测到越界、重叠覆盖或读后覆盖就拒绝变换。Softmax 递推边可由同一 Worker 的 SFU 路径传递保证。计划不会凭任务编号决定物理回收。
- `objects.jsonl.gz` 记录初始对象、输出区域、Q 的形状和版本、私有 B 工作区以及 Down 的窗口、保护和需求预算。B_reuse_candidate 是可复用性证明，物理绑定仍由当前动态分配器处理，未启用未经计时的 Persistent 绑定。Down 预算是必须保留的组成，不包含同时存在的所有可选输出。实际峰值与回退看各组 trace。
- `recompiled/*/` 提供最终源码从普通图重新生成的完整 IR 和计划哈希。与运行时的 program 逐任务核对，所有实际执行的计划二进制须逐字节一致。运行中的早期分析文件可能缺少后来补充的只读 IR 字段。
- 通用执行边界和 Vanadis 后续任务见[控制开销审计](../../docs/PREFILL_STATIC_CONTROL_20261216_ZH.md)。
