# 2026-12-17 节点镜像清理

用户明确确认仅清理 [A 清单](../experiment/results/cleanup_20261217_nodes/A.csv)及 [B 清单](../experiment/results/cleanup_20261217_nodes/B.csv) 共 520 项，预计释放 151.19 GiB。每组仅含四个 hbm_init_node 和四个 hbm_out_node 二进制文件。

- A 为历史两层 28 组，224 个文件，预计 74.30 GiB。[实验结果、配置与复现入口](PREFILL_STATIC_DYNAMIC_RESULTS_20261216_ZH.md)，S1024 joint+role 为 8,106,237 cycles。本次确认更新了上次保留的节点范围。
- B 为单层 37 组，296 个文件，预计 76.89 GiB。[结果、排程与复现入口](PREFILL_TU_L1_20261217_ZH.md)，S1024 split+seam 为 4,527,610 cycles。单层 wave、S17 wave+repeat 和 split+seam 主对照及所有中断现场保留。

每组保留 manifest.json、provenance.json、原始输入、独立参考、组装输出、计划、日志和轨迹。逐字节核对 4 KiB 轮转映射及零尾部后执行。单节点诊断需通过保留的 program.bin、output.bin 和各实验根目录 inventory 下对应的 JSON 恢复。从 LLM 目录运行示例：

```bash
python3 experiment/static_prefill/image_inventory.py --restore experiment/results/tu_l1_20261217_01/inventory/s1024-single.json /tmp/restored-single-20261217
```

恢复需要空的新路径和足够磁盘，核对 SHA-256，原 inode、硬链接及稀疏分布不恢复。完整重跑仍需本机 SST 库与冻结配置。

已核对删除清单，520 项全部一致，另核对 8687 项文件身份未变。释放磁盘块 151.19 GiB，文件系统可用空间从 326.73 增至 477.92 GiB，净增 151.19 GiB。[执行记录](../experiment/results/cleanup_20261217_nodes/removed.csv)

## 第二批单层流水实验

用户确认清理 overlap_l1_20261217_01 下 [A 清单](../experiment/results/overlap_l1_20261217_01/retention/A.csv) 34 组和 [B 清单](../experiment/results/overlap_l1_20261217_01/retention/B.csv) 15 组，共 392 个节点文件，预计释放 103.49 GiB。单层 split+seam 基线 S1024 为 4,527,610 cycles，最佳诊断样本为 4,380,015 cycles。[结果、配置、复跑命令与限制](PREFILL_OVERLAP_L1_20261217_ZH.md)及各组 manifest、provenance、完整输入、组装输出、观察数据和日志继续保留。恢复单节点时按上文命令替换清单路径为 experiment/results/overlap_l1_20261217_01/inventory/用例名.json，输出至新目录。依赖原 program.bin、output.bin 和零尾部记录，不能恢复原 inode 和稀疏块布局。

已核实删除 392 项，其余 2468 项文件身份不变。释放分配块 103.49 GiB，可用空间从 272.21 增至 375.70 GiB，净增 103.49 GiB。[逐项记录](../experiment/results/overlap_l1_20261217_01/retention/removed.csv)

## 第三批单层实验节点副本

用户本次明确确认 A+B+C。仅处理以下清单中的 94 组，每组四个 hbm_init_node 和四个 hbm_out_node 二进制文件。清单含相对项目根目录的路径、设备、inode、链接数、长度、分配字节与修改时间。预计释放 109.09 GiB，排除范围外仍有链接的块。

|清单|内容|文件数|预计释放 GiB|
|---|---|---:|---:|
|[A](../experiment/results/cleanup_l1_review_20261217_01/A.csv)|跨组干预与输出列布局|400|56.12|
|[B](../experiment/results/cleanup_l1_review_20261217_01/B.csv)|FFN 规划和页布局交叉实验|272|38.15|
|[C](../experiment/results/cleanup_l1_review_20261217_01/C.csv)|权重移址与对齐消融|80|14.82|

[逐组配置、性能、原目录](PREFILL_L1_PIPELINE_20261217.csv)和[实验结果与复跑命令](PREFILL_L1_PIPELINE_20261217_ZH.md)保留。L1、零 Decode、16 Worker、4 Manager、每核 64 TU。S1024 原对照为 4,527,610 cycles，页对齐直达为 4,244,495 cycles。B6 相对 B5 五胜五负。100 次正式实验中其余六组完整保留，包含主对照、留出基准与 S1024 页对齐主结果。中断现场、诊断、program.bin、golden.bin、output.bin、resident_observed.bin、库、配置、日志和轨迹均不在清单内。

清理前按 4 KiB 轮转核对程序初始化段、原始组装输出及每个节点的零尾，逐组在实际 runs 同级 inventory 记录哈希。常规轨迹分析仍可用。单节点复查或要求八个文件都存在的 l1_evidence.py、依赖共享初始化镜像的复跑需要先恢复对应文件。恢复示例从项目根目录执行，使用不存在的目标路径。

```bash
python3 experiment/static_prefill/image_inventory.py --restore experiment/results/cohort_l1_20261217_01/inventory/s1024-g00L.json /tmp/restored-s1024-g00L-l1
```

恢复依赖原路径下保留的 program.bin 和 output.bin，重建后校验 SHA-256。原 inode、硬链接关系和稀疏分布无法恢复。完整 SST 重跑仍依赖冻结库和本机环境。规划器 verified/runs 中链接到旧目录的用例，按 CSV 中的真实路径寻找 inventory。

清理完成。94 组共删除 752 个清单路径，核对其余 5669 项文件身份、长度和修改时间不变。释放分配块 109.09 GiB，文件系统可用空间从 49.36 增至 158.45 GiB，净增 109.09 GiB。[逐项执行记录](../experiment/results/cleanup_l1_review_20261217_01/removed.csv)
