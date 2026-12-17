# Prefill 实验文件盘点与复现索引

项目目录为 `/data/jjgong/LLM`。本次盘点约 1,000 GiB，实验结果占约 989 GiB，文件系统可用约 158 GiB。用户确认 A+B+C 共 1,109 项。删除前已完成全文件解压 SHA-256 核验和一组五文件恢复逐字节比对。

|清单|类型|文件数|原占用 GiB|
|---|---|---:|---:|
|[A](../experiment/results/compact_review_20261217_01/A.csv)|两层历史实验的 111 份 program.bin、58 份 golden.bin、119 份 output.bin|288|353.90|
|[B](../experiment/results/compact_review_20261217_01/B.csv)|单层实验的 55 份 program.bin 和 176 份 output.bin|231|251.52|
|[C](../experiment/results/compact_review_20261217_01/C.csv)|上述用例的 sst.log 和 resident_observed.bin 各 295 份|590|101.27|

[逐组结果和配置索引](../experiment/results/compact_review_20261217_01/runs.csv)列出原路径、请求形状、随机种子、权重策略、TTFT cycles、逐位张量数、首 token 和 libhybrid 哈希。每组的 manifest.json、provenance.json、resolved_network.json、performance.json、validation.json、complete.json、计划和 CSV 轨迹均保留。共享硬链接、冻结构建、留出基准、主要单层对照、原始中断或失败现场均不在三份清单内。

## 结果与复现

- [两层历史对照及复现步骤](PREFILL_STATIC_DYNAMIC_RESULTS_20261216_ZH.md)对应 prefill_static_dynamic_20261216_01。两层 S1024 direct 9,926,012 cycles，joint+role 8,106,237 cycles。保留历史复查入口，不能折算成单层实测。
- [单层 TU 排程](PREFILL_TU_L1_20261217_ZH.md)和[流水实验](PREFILL_OVERLAP_L1_20261217_ZH.md)对应 tu_l1、overlap_l1。S1024 split+seam 为 4,527,610 cycles，直达为 4,401,435 cycles。
- [单层协作及布局的配置、原始结果和全流程命令](PREFILL_L1_PIPELINE_20261217_ZH.md)覆盖 cohort_l1、lm_columns_l1、lm_weight_l1、ffn_plan_l1 和 ffn_page_l1。固定 TU、16 Worker、4 Manager，单层 S1024 权重页对齐加直达为 4,244,495 cycles。B6 相对 B5 五胜五负。完整目标软件调度成本未闭环。
- 复跑使用本机 SST、冻结动态库、输入和对应代码版本，先核对 provenance 与库哈希，使用独立目录。历史结果的依赖数据不全部纳入 Git。先前移除的单节点镜像按[节点恢复记录](PREFILL_NODE_CLEANUP_20261217_ZH.md)处理，需要先恢复相应 program.bin 和 output.bin。仅查看保留的文档、逐组表及性能结果无需解包。

## 无损归档与恢复

归档以 1 MiB 为块，program.bin 的 32 B 头单独保存。相同块用 SHA-256 去重，共 57,569 个唯一块。保留整个 `experiment/results/compact_review_20261217_01`，特别是 data.zst、index.json、archive.py、verified.json、SHA256SUMS 与各份清单。单独解压 data.zst 无法恢复文件布局。归档仅在本机，未另做异盘备份。丢失归档会影响多组原始证据。

从项目根目录执行。依赖 Python 3 和系统 libzstd.so.1。可按清单中的相对路径指定某个文件或某个运行目录。恢复命令会创建原路径下缺少的归档文件，若选定范围存在同名文件则拒绝写入。已部分恢复的目录请按文件名逐个恢复。校验针对文件内容，原 inode、稀疏分布、时间和权限不会复原。

```bash
cd /data/jjgong/LLM
w=experiment/results/compact_review_20261217_01
(cd "$w" && sha256sum -c SHA256SUMS)
python3 -B "$w/archive.py" check
python3 -B "$w/archive.py" restore experiment/results/prefill_static_dynamic_20261216_01/runs/s1024-joint+role
```

离线结果表和保留轨迹可直接读取。需要 sst.log、原始镜像或驻留观测的脚本须先按需恢复。复跑前检查空间和输入依赖。上轮节点镜像恢复仍按原文档执行。

## 执行结果

本轮已完成。项目占用从 999.48 降至 321.57 GiB，净减少 677.90 GiB。归档目录占 28.78 GiB。文件系统可用空间由 158.47 增至 836.35 GiB。仅移除清单内 1,109 个文件，相关 runs 下其余 15,106 项身份、长度和修改时间均未改变。[逐项删除记录](../experiment/results/compact_review_20261217_01/removed.csv)
