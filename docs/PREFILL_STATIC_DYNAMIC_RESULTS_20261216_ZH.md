# Prefill 静态编译与动态 LTCM 联合验证

**结论**　需要隔离编译期收益时用 `static`，在现有 SST 模型里追求较短纯 Prefill 延迟时优先用 `joint+role`。`joint` 保留为第五对 Gate/Up 驻留实验的对照。原配置和正式对照没有改变。

S1024 的 `static` 从 9,926,012 降为 **8,535,856 cycles**，少 1,390,156 cycles（14.01%），分配器页、目录和分段拒绝全部为零。`joint+role` 为 **8,106,237 cycles**，少 1,819,775 cycles（18.33%），DMA 页拒绝为零，仍有 105 次非 DMA 页拒绝。它比原 FFN 候选 9,258,021 cycles 少 1,151,784 cycles。

本报告比较请求准入到首 token 写回 ACK 且所属 Manager 收到完成的时间。1,000 SST ticks 为 1 cycle。主机墙钟时间仅在结果表中另列。按本轮决定，完整 Vanadis 目标软件成本留待后续，详见[接口、已有隔离证据和接手事项](PREFILL_STATIC_CONTROL_20261216_ZH.md)。这些是 SST 固定资源全图结果。尚不能据此承诺硬件上从目标 CPU 开始执行调度到首 token 返回的实际周期。

[119 组精简结果 CSV](PREFILL_STATIC_DYNAMIC_SUMMARY_20261216.csv) 收录逐组 TTFT、拒绝、HBM、利用率、峰值、驻留和验证计数。ttft 字段单位为 cycles。完整轨迹及原始证据位于本机实验目录，仓库默认忽略该目录。

## 角色分工与联合验证

同一项改动在两种背景中表现不同。原 FFN 候选把 Leader 的第五块 Gate 写回 HBM 后，32 个提前窗口都获批，但 TTFT 增加了 21,096 cycles。采用分散拼接、Q 布局、末行优先和词表均衡后，再加入同一项回退，TTFT 从 8,204,375 降到 8,106,237 cycles，减少 98,138 cycles。因而保留该改动用于完整组合。没有放宽预检或保护预算。

|S1024 对比|joint|joint+role|
|---|---:|---:|
|提前获批 / 预检|16 / 32|32 / 32|
|第一层第五对就绪至 SwiGLU 派发中位数，偶数 Worker，cycles|892,754|122|
|第一层第五对就绪至 SwiGLU 派发中位数，奇数 Worker，cycles|140|140|
|非 DMA 页拒绝|136|105|
|Gate/Up 写回任务 / 完整驻留对|496 / 256|464 / 272|
|HBM 读 / 写 B|2,629,868,288 / 62,352,132|2,627,287,808 / 60,214,020|
|TU 利用率|24.063%|24.354%|
|平均页占用 / 已发布驻留率|46.795% / 22.540%|46.956% / 21.153%|
|驻留路径实际读取 B|528,826,112|531,119,872|
|正排队等待 task·cycles|45,379,479|40,190,948|
|LM 各 Worker 完成差 cycles|16,773|33,827|

joint+role 的 HBM 合计减少到 2,687,501,828 B，比 direct 少 46,775,808 B。峰值 496 页、55 项，目录及分段拒绝均为零。105 次页拒绝含 FFN 联合请求 96 次、普通输出 8 次、Down C 认领重试 1 次。全部 32 笔 C 保护均兑现。末端词表偏差和已发布驻留率退化，实际驻留读取量增加。按连续里程碑，第一层 FFN 少 1,682 cycles，第二层 Attention 少 26,862 cycles，第二层 FFN 少 2,830 cycles，尾段少 66,764 cycles。差值总计 98,138 cycles。不能把局部等待差额全部算作 TTFT 收益。

[角色对照](../experiment/results/prefill_static_dynamic_20261216_01/role_check/summary.csv) · [阶段归因](../experiment/results/prefill_static_dynamic_20261216_01/role_check/stages.csv) · [拒绝归因](../experiment/results/prefill_static_dynamic_20261216_01/role_check/rejections.csv)

## 统一规则的匹配对照

模型为 2 层、16 Worker、4 Manager，常规形状 H2048、FFN8192、32 Q heads、8 KV heads、d64，窄模型为 H1024、FFN4096、16/4 heads。每组完整计算 128,256 个词表项。四个策略的 28 次完整运行合计 302,076 项张量逐位一致，KV 全容量含未用尾部、首 token、架构和资源回收均通过。每个形状各用一个冻结请求，未跨输入种子评估。

|形状|direct cycles|static cycles|joint cycles|joint+role cycles|static 降幅|joint+role 降幅|原 DMA 页拒绝|优化后 DMA 页拒绝|
|---|---:|---:|---:|---:|---:|---:|---:|---:|
|S17|1,342,548|1,342,524|1,342,524|1,342,524|0.002%|0.002%|0|0|
|S64|1,670,977|1,625,869|1,625,869|1,625,869|2.70%|2.70%|0|0|
|S65|2,559,725|2,549,197|2,549,197|2,549,197|0.41%|0.41%|0|0|
|S65 窄|1,365,255|1,264,234|1,264,234|1,264,234|7.40%|7.40%|0|0|
|S256|3,185,728|3,071,432|3,005,516|3,005,516|3.59%|5.66%|0|0|
|S512|4,823,057|4,545,464|4,365,594|4,365,594|5.76%|9.48%|1,664|0|
|S1024|9,926,012|8,535,856|8,204,375|8,106,237|14.01%|18.33%|1,037,635|0|

各策略统一处理七种任务图。没有按各形状最快结果切换策略。S17 只有 24 cycles 差距，可视为持平。S17 和 S65 窄模型的联合方案 HBM 总量分别增加 512 B 和 192,256 B。S512 的 static 和 joint+role 分别有 2、4 次非 DMA 页拒绝，目录及分段拒绝均为零。拒绝均按尝试次数统计，包含重试。

全部 **119 组** 实际运行通过 2,776,575 项张量逐位校验。按 program、golden 和计划二进制的组合哈希归并为 81 种，部分运行仅改变已有运行时选项。使用最终代码从原 direct 图重新生成了 119 组任务和计划，逐任务、逐文件核验通过。六种不触发角色规则的形状，joint+role 与 joint 的任务、准入和总轨迹逐字节相同。S1024 的 joint+role 复跑与显式组合完全一致。

[全部运行结果](../experiment/results/prefill_static_dynamic_20261216_01/complete/summary.csv) · [全部阶段](../experiment/results/prefill_static_dynamic_20261216_01/complete/stages.csv) · [全部拒绝](../experiment/results/prefill_static_dynamic_20261216_01/complete/rejections.csv) · [重编译证据与哈希](../experiment/results/prefill_static_dynamic_20261216_01/final_ir/index_119.json) · [最终推荐方案 IR](../experiment/results/prefill_static_dynamic_20261216_01/final_ir/s1024-joint+role/)

[主表](../experiment/results/prefill_static_dynamic_20261216_01/selected/summary.csv) · [拒绝分解](../experiment/results/prefill_static_dynamic_20261216_01/selected/rejections.csv) · [C 保护](../experiment/results/prefill_static_dynamic_20261216_01/selected/claims.csv) · [阶段](../experiment/results/prefill_static_dynamic_20261216_01/selected/stages.csv) · [算子](../experiment/results/prefill_static_dynamic_20261216_01/selected/operators.csv) · [Gate/Up 生命周期](../experiment/results/prefill_static_dynamic_20261216_01/selected/lifetimes.csv)

## 两个方案分别做了什么

[Python 离线任务图编译器](../experiment/static_prefill/compiler.py)处理最终 Replay 镜像。重排前从真实读写矩形建立 RAW、WAR、WAW、在线递推和 KV 提交关系。重排后重建 TE、SFU 和双通道顺序，逐边与 schedule 比对。当前纯 Prefill 写区域必须互斥，发现越界、重叠写或读后覆盖就终止编译。KV commit 等待相应 K、V 的写入。需求读依赖实际覆盖的 KV 区域，已提交前缀才有资格进入既有 KV 预取路径。没有增加全局 KV 屏障。

- 两套方案都把第二级 Copy 映射到第一级 Copy 的 Worker。S1024 每层从 Worker 0 承担 512 块，变成各 Worker 32 块。上一级在线更新和第一级 Copy 不同属一个 Worker 时，继续走原 HBM 或有 ACK 的副本路径。每个目标区间和每个 Wo 输入 K 块都核对全部写者。
- 只有存在完整 64×64 Q 块的任务图使用连续 head 布局。同步重写 RoPE 输出和全部 QK 消费者步长，打包 Gate/Up 也同时重写两个输入、生产者和物理校验视图。原始初始化逐字节相同，打包后的 golden 独立逆排比对。实际执行不读取 golden。
- 合格的双读者 Down 图中，每 Worker 的连续 16 个完整 Gate/Up 任务复用同一份 64×2048 输入。移除额外的 RMS2 副本候选，保留正常 HBM 读和原有 A 复用规则。S512 去掉 256 个输出的候选后，联合方案 4,366,299 → 4,365,594 cycles，余下的 51 次 DMA 页重试消失。没有给 SRAM 做固定切分。
- Final Norm 先算包含最后 token 的整行归约块，其余行照常执行和核验。LM 第二波按完整的 64 列 Tile 划分，总计 2,004 个 Tile，分给每 Worker 125 或 126 个，两波各不超过 64 个 TU。保持原顺序写回 logits，argmax 顺序不变。
- **static** 只改离线图和驻留清单。单读者 Down 的共享权重 Leader 允许前 6 对 Gate/Up 作为驻留候选，其他 Worker 允许前 7 对。没有改分配器、借页预算、第二窗触发或共享权重路径。
- **joint** 采用原 FFN 候选的前 9 对上限、DMA 窗口借页预算、可选第二窗和现有共享权重直达。保护 C、目录与需求 DMA 的优先级不变。这些选项不等于已测得全套目标运行时开销。
- **joint+role** 在 joint 上仅让满足单读者、完整窗口、同一 Worker 和共享权重 Leader 条件的第五对保留 Up，Gate 走原写回。预留出来的 16 页与两个共享槽工作区的额外占用相等。其余形状没有合资格的单读者窗口，保持 joint 的任务和驻留计划。

## S1024 的收益与代价

下表列出加入角色调整前的两种策略，角色变换效果单列于上文。额外对照 `spread+headq+pack+budget+weights+last+lm` 在 static 上仅开启已有的共享权重直达，不提前申请第二窗。S1024 为 8,174,483 cycles，分配器页、目录、分段拒绝均为零，HBM 读写合计 2,702,419,460 B。若优先消除全部拒绝，这是该形状较快的选项。它比 joint+role 多 68,246 cycles，只在 S1024 单独测过。

|指标|direct|static|joint|
|---|---:|---:|---:|
|TU 利用率|19.889%|23.128%|24.063%|
|HBM 读 B|2,652,822,016|2,635,594,496|2,629,868,288|
|HBM 写 B|81,455,620|67,635,972|62,352,132|
|两个方向 HBM 合计 B|2,734,277,636|2,703,230,468|2,692,220,420|
|NoC 端点交付 B|4,920,648,044|4,869,204,860|4,856,649,652|
|路由器间字节跳数|13,676,970,740|13,461,392,004|13,418,739,100|
|普通 DMA 读 / 写分片|1,000,823 / 428,606|649,649 / 318,544|173,316 / 277,574|
|共享权重直达 8 KiB 块|0|0|237,568|
|DMA 分配器忙等待 worker·cycles|14,430,929|5,325,619|3,305,818|
|翻译反压计数|788,855|690,734|942,168|
|峰值页 / 目录项|504 / 67|496 / 55|496 / 55|
|平均页占用|43.586%|47.246%|46.795%|
|采样已发布驻留率|22.406%|23.339%|22.540%|
|驻留路径实际读取 B|506,281,984|522,624,768|528,826,112|
|驻留路径写入 B|621,346,816|635,166,464|640,450,304|
|完整驻留 Gate/Up 对|237|208|256|
|Gate/Up 回写任务|534|608|496|
|LM 各 Worker 完成差 cycles|201,701|56,126|16,773|

普通 DMA 分片数不含直达块，不能把两列差值解释为省掉等量的 HBM 访问。端点交付按每个路由器的本地端口 send_bit_count 计，路由器之间按方向链路累加。驻留读取取自 HYBRID_RESIDENCY 计数，反映走该计数路径的实际流量，同一字节可以被多次使用。采样驻留率以 4,096 cycles 间隔积分，分母为全体 Worker 的 2 MiB 容量乘请求时长。两者与占用率含义不同。static 的 FFN 回写任务较多，但全图 HBM 仍少 31,047,168 B。joint 的 HBM 少 42,057,216 B，翻译反压增加。

|阶段边界的增量，单位 cycles|direct|static|joint|
|---|---:|---:|---:|
|Embedding|35,448|35,448|35,448|
|至第一层 residual1|1,962,384|1,514,969|1,488,831|
|至第一层 residual2|2,511,308|2,341,444|2,196,462|
|至第二层 residual1|2,029,573|1,662,564|1,631,086|
|至第二层 residual2|2,475,407|2,407,640|2,230,755|
|至首 token 确认|911,892|573,791|621,793|

上表使用连续里程碑分摊 TTFT。单算子可以提前启动。第一层 Wo 在 direct 的 1,776,973 cycles 启动，矩阵最后一块在 1,792,401 cycles 退休。joint 对应 1,341,111 和 1,353,466 cycles。每个 Wo 任务的首块与启动屏障均要先满足。其余块由既有 pendingWriters 和实际发布事件控制，审核了每块的写者和所有生产者在消费者退休前完成。记录的任务轨迹没有每笔 Wo 物理读取时间戳，不能把它当作逐笔总线时序证明。

每 Worker 将 TU 原生计算区间先求并集，再与 SFU 向量请求的 submit 到 done 区间相交。Norm 交集从 28,005 增为 1,156,159 worker·cycles，SwiGLU 从 2,492,333 增为 2,844,836 worker·cycles。向量区间含内部等待。排队、通道估算和资源交集只用来说明原因，不能折算为同等 TTFT 节省。

## 变换取舍和失败路径

|S1024 独立实验|TTFT cycles|观察|
|---|---:|---|
|分散最终 Copy|9,108,128|首选映射。单独使用仍有 1,180,795 次 DMA 页拒绝|
|两级 Copy 跟随在线更新|9,424,531|目标读取亲和度下降|
|只留一级 Copy|9,166,851|消去 1,024 项任务，联合配置下 8,206,105 cycles|
|在线更新直接写最终地址|9,209,740|消去 2,048 项任务，联合配置下 8,327,220 cycles|
|只按 head 排 Q|9,807,090|首 QK 启动提前。S17 单独应用却增加 18,813 cycles|
|QKV/RoPE 分组重排|9,998,975|首 QK 从 613,384 延后到 646,329 cycles|
|QKV 按 N 拆为两组|10,049,855|多 96 条任务，联合配置下 8,215,644 cycles|
|按行带重排 Norm|9,926,012|原图每 Worker 的执行约束未变|
|Gate/Up 对内 Up 先行|9,895,926|加原 FFN 候选后为 9,345,978 cycles，较原候选慢|
|只提前最后一行归约|9,682,080|LM 输入就绪提前|
|只平衡词表|9,911,296|完成差降至 14,492 cycles|
|末行与词表同时处理|9,676,652|保留完整归约、全词表和末 token 写回|

直接写检查各 Query Band 的真实末次有效 KV 更新，拒绝中间结果仍有额外读者的图。每块最终地址按 `base + 2 * (row * hidden + head * dim)` 确定。64 行、每行 128 B 的 HBM 回退视图可能拆成 64 个或更多页内分片。S1024 仍验证全部 53,401 项张量，1,088 个消去的逻辑输出通过真实最终布局读取并与原地址的独立 golden 比对。检查的是同一逻辑值，不声称观测到了已取消的两次物理写入。

S1024 单读者路径每组都验证了 32 次 Down C 保护和认领以及 4,096 个 K 块的写 ACK、末读 ACK、关闭次序。C 保护占 112 页和一个目录项，另有 TE 原 64 KiB 私有 C。首窗授权前还保留需求 DMA 进展。joint 第一层第 5 对就绪到 SwiGLU 首次派发的中位值在偶数 Worker 为 892,754 cycles，奇数为 140 cycles。对照上轮 FFN 候选，单独让 Leader 的第 5 块 Gate 回退可以令全部 32 次预检通过，偶数等待中位值从 896,618 降到 190 cycles，但完整 TTFT 从 9,258,021 增至 9,279,117 cycles。局部等待缩短不足以决定去留。S512 走双读者路径，共验证 4,096 块，单读者保护分支未触发。其余五种形状不满足该窗口条件。

## 验证与复查

工作区 HEAD 为 `1c6dbae`。保留原有未提交变更。硬件参数按每组 manifest 和 resolved_network 校验。只读新增观测位于 [peerWindowWritable](../src/sst/elements/golem/hybrid/hybridRuntime.cc)，使用原采样开关。七个 direct 和 S1024 原 FFN 候选都与既有任务、准入及总轨迹逐字节一致。构建哈希见[实际库清单](../experiment/results/prefill_static_dynamic_20261216_01/selected/libraries.json)及[最终源码记录](../experiment/results/prefill_static_dynamic_20261216_01/final_ir/sources.json)。

S1024 static 的最终图保留 53,969 个任务、164,592 条已序列化依赖，32 条私有 B 可复用链覆盖 17,408 个 QK/PV 任务。每条链只证明同一 Worker 的串行顺序与相同工作区用途，未增加真实 B 绑定、Q 内容保留或新硬件。Q 对象另记地址、形状、步长与写入版本。每个对象按完整读者集合回收。物理页和代号由既有分配器决定。任务表 17,270,080 B，二进制计划 13,209,344 B，均为主机预装字节，不是已实现的片上缓存容量。

- [实验和恢复入口](../experiment/static_prefill/README.md) · [离线依赖与对象](../experiment/static_prefill/graph.py) · [运行验证](../experiment/static_prefill/audit.py) · [读者关闭检查](../experiment/static_prefill/lifetimes.py)
- [S1024 static IR](../experiment/results/prefill_static_dynamic_20261216_01/final_ir/s1024-static/) · [S1024 joint IR](../experiment/results/prefill_static_dynamic_20261216_01/final_ir/s1024-joint/) · [节点校验清单](../experiment/results/prefill_static_dynamic_20261216_01/inventory/) · [数据保留与恢复](PREFILL_STATIC_ARTIFACTS_20261216_ZH.md)

实验目录为 `experiment/results/prefill_static_dynamic_20261216_01`。按用户确认清单清理 91 组消融的 728 个重复节点文件，实际释放 158.42 GiB。保留四套主策略的全部节点、所有组装输出、输入、日志、轨迹、校验及计划。删除后核查主文件系统约有 607 GiB 可用。恢复命令、清单和 SHA-256 均在数据保留文档。回归测试通过 63 项，旧 test_attention_concurrent 测试会提示文件未显式关闭的 ResourceWarning。
