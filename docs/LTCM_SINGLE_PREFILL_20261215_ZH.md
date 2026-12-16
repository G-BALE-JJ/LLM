# 单页直接提交与 QK 首读

S1024 纯 Prefill 降至 **9,926,012 cycles**，比 stream 节省 381,217 cycles，距 9M 还差 926,012 cycles。建议用 direct 作为后续实验对照。窄模型有回退，保留原默认配置。

## 实现与验证

[RTL](../experiment/rtl/ltcm_manager/ltcm_manager.sv#L853) 对合法单描述符、单页新建、无需借页且通过预算检查的请求并行选页和读取目录，通过原寄存写总线同时提交目录、位图和授权。扩展、借页和批量请求仍走原事务路径。保留 pin 检查、DMA 窗口、本地端口、ACK 后回收和 Down C 保护。主配置 4 KiB 页、72 项、4 段。连续单页分配授权延迟 26 → 8 cycles，II 27 → 9 cycles，翻译 II 保持 1 cycle。

1 GHz Nangate45 布线前单角，建立裕量 0.0416 → 0.0087 ns，保持裕量均为 0.0186 ns，面积 339,753 → 355,671 μm²（+4.69%）。常量端点 q_run_end_mask[0] 未约束，尚无布线后签核。两版门级各匹配 5,834 个事件。direct 八组 RTL/SST 重放匹配 50,615 个事件和 42,179 次归还，覆盖连续 DMA、保护并发和响应反压。[时序](../experiment/results/ltcm_single_20261214/timing.csv) · [重放](../experiment/results/ltcm_single_20261214/replay.csv)

## 同构建全图

16 workers、两层、H2048/FFN8192，窄模型 H1024/FFN4096。TTFT 从请求开始至首 token 写回确认，1,000 SST ticks 为 1 cycle。HBM 为逻辑读写总量差。15 次 SST 运行共 204,439 项张量逐位通过，KV 精确、架构及资源清账通过。三组 S1024 各 32 次 Down C 承诺均兑现。旧单步模型复现 9,148,646 cycles，其硬件未通过 1 GHz。

|形状|stream cycles|direct cycles|节省 cycles|HBM 变化 B|
|---|---:|---:|---:|---:|
|S17|1,404,875|1,342,548|62,327|+39,296|
|S64|1,674,023|1,670,977|3,046|−57,344|
|S65|2,588,125|2,559,725|28,400|−130,176|
|S65 窄|1,337,584|1,365,255|−27,671|+91,904|
|S256|3,209,318|3,185,728|23,590|−1,553,408|
|S512|4,946,464|4,823,057|123,407|−1,015,296|
|S1024|10,307,229|9,926,012|381,217|+794,624|

按残差里程碑，S1024 两层 Attention 节省 283,292 cycles，FFN 节省 99,251 cycles，Embedding 节省 1,993 cycles，末段增加 3,319 cycles。窄模型末段增加 140,598 cycles，抵消前序收益。[阶段表](../experiment/results/ltcm_single_20261214/stages.csv)

S1024 正排队等待从 58,189,655 降至 56,384,732 task·cycles，服务量从 161,838,844 降至 158,605,352 worker·cycles。页占用 42.92% → 43.59%，采样已发布驻留率 22.19% → 22.41%。DMA 新分配 642,804 → 709,686 次，管理器忙等待 22,363,069 → 14,430,929 worker·cycles，页拒绝 1,138,447 → 1,037,635 次。受阻需求落地等待 p95 却从 75 升至 83 cycles。新增目录拒绝 5 次、分段拒绝 65 次，涉及分段拒绝的 38 项任务全部完成。5 项 QK 分数写回 HBM，共 81,920 B。[指标](../experiment/results/ltcm_single_20261214/summary.csv) · [拒绝](../experiment/results/ltcm_single_20261214/pressure.csv)

## S1024 首读尾延迟

每版 8,704 项 QK。就绪到首 ACK 的 p95 从 1,186 降至 1,058 cycles，发起首读到 ACK 的 p95 从 789 降至 648 cycles。按任务、worker、操作数、路径、字节数与分片数配对，4,501 项稳定 HBM 首读中 4,401 项加快，合计减少 624,641 task·cycles，其中 596,097 来自首读到最后完成分片取得落地槽。3,923 项稳定驻留首读只减少 301 task·cycles。另 280 项请求特征变化，增加 15,799 task·cycles。累计量有重叠，不能直接折算 TTFT。

各版取首读耗时达到 p95 的全部任务，均为 Q 经 HBM。表中为同一批任务最后完成分片的分段均值，单位 cycles。

|模式|样本|首读到取得槽|取得槽到提交|提交到落地|本地回读|合计|
|---|---:|---:|---:|---:|---:|---:|
|stream|440|654.26|0.06|171.17|10.83|836.32|
|direct|438|516.45|0|165.53|10.44|692.42|

direct 尾部全部是 8,192 B、64 分片，最后完成的分片全部复用落地页。首读到取得槽占 74.6%，包含前序分片推进、窗口占用、仲裁和分配重试。当前观测无法再区分各项贡献。下一步优先追踪这 64 个分片的逐次发射和槽释放，评估固定窗口下的 Q 布局与分片调度。单独减少末片授权延迟对这批尾部样本没有直接收益。

[逐项记录](../experiment/results/ltcm_single_20261214/qk_first.csv) · [配对](../experiment/results/ltcm_single_20261214/qk_pairs.csv) · [尾部统计](../experiment/results/ltcm_single_20261214/qk_summary.csv)

在 LLM 根目录运行以下命令复核归档。cases.py 跳过已完成运行，使用冻结输入及原构建。新模式参数为 `--manager-pipeline direct --page-bytes 4096 --directory-entries 72 --segments 4`。

```bash
cd experiment/results/ltcm_single_20261214
python3 cases.py && bash summarize.sh
```
