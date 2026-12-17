# 单层 Prefill 流水与协作组实验

**结论**　优先保留已有 packed B 直达作为通用候选。七个形状等权的 TTFT 比值几何平均为 0.96340，降低 3.66%。S256 和 S512 回退，维持默认策略。S1024 上增加 Attention 任务重叠没有降低 TTFT。FFN 协作组出现了保留与写回优劣翻转，尚未验证能从编译期信息预测其方向。

## 实验边界

复用[上一轮单层](PREFILL_TU_L1_20261217_ZH.md)的 joint+role 图、split+seam、单层独立 oracle 和已编译库，基于工作树 abcf67a。固定 16 Worker、4 Manager、每核 64 TU、单操作数上下文、2 MiB LTCM、4 KiB 页、72 项、4 段、1R/1W 各 256 B/cycle。TTFT 从请求准入到首 token 写回及所属 Manager 确认，1,000 ticks 为 1 cycle，包含 Final Norm 和完整词表。未改 SST 计算或控制实现。所有变化限于离线编译和现有配置。完整 Vanadis 成本仍按[原约定](PREFILL_STATIC_CONTROL_20261216_ZH.md)暂缓。

49 组同构建实测，653,601 项张量逐位一致，KV、首 token、架构、资源回收、Down 输入写及末读 ACK 检查通过。所有 DMA 页拒绝为零，352 笔单读者 Down C 保护兑现。各形状 base 与原 split+seam 的任务轨迹、准入、总轨迹和性能文件逐字节相同。七个形状各一个冻结输入。71 项回归通过。

## 匹配全图 TTFT（cycles）

|形状|base|提前一块 QK（lead）|权重直达（dma）|lead+dma|
|---|---:|---:|---:|---:|
|S17|1,020,473|1,020,473|1,006,406|1,006,406|
|S64|1,405,755|1,405,755|1,318,359|1,318,359|
|S65|1,615,133|1,655,879|1,541,943|1,516,880|
|S65 窄|940,391|946,513|838,744|921,015|
|S256|2,069,142|1,971,907|2,079,615|1,999,389|
|S512|2,591,850|2,581,903|2,594,499|2,597,209|
|S1024|4,527,610|4,582,022|4,401,435|4,460,470|

lead 和 lead+dma 的七形状几何平均分别为 0.99877 和 0.97061。S17、S64 只有一个因果行带，重排没有带来收益。S256 提前一块节省 97,235 cycles。S1024 每个 Worker 将后续独立 QK 移至一批 PV 之前，保持所有 SFU 相对次序并检查原始依赖与新计划。QK/PV 与 Softmax、缩放及更新的同核任务在途交集从 3,823,965 增到 4,021,634 worker·cycles，PV 末次退休却从 1,348,219 推迟到 1,366,213。提前两块的 S1024、S512 分别为 4,628,900、2,666,830 cycles。交集含等待，不能当作并行计算收益。首版交换位置导致 PV 越过消费者，在离线检查时被拒绝，保留在 rejected。通过版本仅插入 QK，重新生成读者、驻留与全部计划。

dma 使用[现有 landPackedB 和 parallelGemv](../src/sst/elements/golem/hybrid/hybridRuntime.cc#L4502)，persistent_weights 从 1 切到 2。完整 8 KiB 权重分片落入已授权槽，仍经过 HBM、NoC、Handle 翻译、本地写端口和最后一片 ACK，再从本地读取。与普通 DMA 共享 16 笔额度，直接读最多 8 笔，未启用 Persistent 绑定或新增缓存。S1024 多 64,128 块直达，本地读写各少 525,336,576 B。HBM 合计仍为 1,636,083,204 B，TU 利用率从 21.846% 到 22.472%，翻译反压从 327,980 增到 413,825。两组 LM 首发同为 3,586,812，LM 跨度从 939,495 缩至 813,323 cycles。峰值均为 496 页、52 项，非 DMA 页拒绝均 50 次。该变化主要减少了末段中间搬运。

## FFN 与 Down 的等待

S1024 第 9 对在两个片上 A 窗之后才有空间写入，偶数 Worker 就绪至首次派发中位 677,456.5 cycles。将该对从驻留清单去掉（drop）得到 4,540,083 cycles，将名额移给第 16 对（tail）得到 4,504,886 cycles。与 dma 组合后 tail 为 4,402,187，比单独 dma 慢 752 cycles。对所有 Leader 保留第 5 块 Gate（keep），提前窗口从 16 次降至 8 次，TTFT 为 4,530,312。不能按等待时长直接决定保留谁。

[窗口时间线](../experiment/results/overlap_l1_20261217_01/final/boundaries.csv)将实际上一组末 MAC 完成、下一块需求、最后操作数读 ACK 和下一组首 MAC 关联。S1024 的 48 个跨 K 窗口平均 649.52 cycles，分别为 312.88、274.65、62 cycles。首段包含排空、部分和与调度，不能全部归为 C 保存。第二段全部为 B 较晚就绪，含权重传递及本地读，不能全部归为 HBM。S512 的 nt=0 样本对应 609.54 cycles，双读者路径还有其他 N 组，不用该样本代替全部边界。S1024 仅 48 个跨窗空档合计 31,177 worker·cycles，优先检查更频繁的同窗供数及尾段竞争。

### 第五块 Gate 的配对实验

选取基准 Down 最晚结束的 Worker 12/13，单独改变各自第 5 块 Gate 的驻留资格。原请求、任务和 schedule 哈希相同，逐项核对实际 HBM 写任务 25940、25941，两个 Up 均保留。下表为 S1024 TTFT，单位 cycles。

|Worker 12|Worker 13|原权重路径|直达|两核 Down 最晚退休|
|---|---|---:|---:|---:|
|回写|保留|4,527,610|4,401,435|3,576,349|
|保留|保留|4,514,164|4,419,280|3,573,948|
|回写|回写|4,524,326|4,442,464|3,568,297|
|保留|回写|4,533,825|4,380,015|3,581,019|

原权重路径中，Worker 13 保留时，12 从回写切至保留节省 13,446 cycles。13 回写时，同一动作多花 9,499 cycles。直达时方向反过来，分别多花 17,845 和节省 62,449 cycles。12 保留时普通余量降到 64 页，未达到 80 页门槛。局部等待增至 83 万以上，仍能出现更快的 TTFT。最快实验的 Down 组反而较晚退休，LM 各核完成偏差从单独 dma 的 210,697 缩至 14,788 cycles。结果支持研究跨核决策与下游竞争的交互，不能据此宣称已隔离某一条链路的因果贡献。此次按观察选组，固定编号仅供诊断，未作为部署规则。

实际共享权重事件核对出 S1024、S512、S256 分别有 264、136、72 对 FFN 任务，其余四个形状为负对照。cohorts.csv 的 dag_ready 是全部 DAG 前驱完成时刻，流式 GEMM 可更早派发。cohort_denials 是检查未通过次数，不能等同于纯伙伴等待周期。下一步用已有输入就绪和发布事件进一步分解组就绪时间，跨组和留出形状验证预测，再判断是否推进逐核与协作规划对比。没有把该样本当成 B5/B6 的算法胜出证据。

## 复现

用本机原始单层目录及上一轮冻结库，从项目根目录运行。只写新目录，预留约 250 GiB。本轮保留全部原始产物。若中断，先核对进程、日志及完成标记，残缺运行保留现场，另开目录补跑。

```bash
out=$(mktemp -d "$PWD/experiment/results/overlap.XXXXXXXX")
python3 experiment/static_prefill/overlap_l1.py "$out" --jobs 6 \
  {s17,s64,s65,s65-h1024,s256,s512,s1024}:{base,lead,dma,lead+dma} \
  {s512,s1024}:{trace,two,two+dma} \
  s1024:{keep,drop,tail,keep+dma,drop+dma,tail+dma,tail+trace,tail+lead,tail+lead+dma} \
  s1024:{leader,peer,leader+peer,leader+dma,peer+dma,leader+peer+dma}
python3 experiment/static_prefill/overlap_analysis.py "$out" "$out/final"
```

[逐组 CSV](PREFILL_OVERLAP_L1_20261217.csv) · [运行入口](../experiment/static_prefill/overlap_l1.py) · [分析代码](../experiment/static_prefill/overlap_analysis.py) · [完整指标](../experiment/results/overlap_l1_20261217_01/final/summary.csv) · [共享组](../experiment/results/overlap_l1_20261217_01/final/cohorts.csv) · [配对时间线](../experiment/results/overlap_l1_20261217_01/final/pair12.csv) · [拒绝](../experiment/results/overlap_l1_20261217_01/final/rejections.csv)
