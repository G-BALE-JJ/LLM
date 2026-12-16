# Prefill 20261216 节点镜像保留与恢复

本轮根目录为 `/data/jjgong/LLM/experiment/results/prefill_static_dynamic_20261216_01`。拟清理范围仅为 [proposed_nodes.csv](../experiment/results/prefill_static_dynamic_20261216_01/retention/proposed_nodes.csv) 逐项列出的 91 组已完成消融和重复验证，共 728 个文件。清单 SHA-256 为 `3a58083355ae39c835d071664f933ec2b87ed04296975f0569802073d38629e6`。清单本身没有执行删除的作用。

|范围|数量|预计释放|
|---|---:|---:|
|清单内各组 hbm_init_node0.bin 至 hbm_init_node3.bin|364|23,483,957,248 B|
|清单内各组 hbm_out_node0.bin 至 hbm_out_node3.bin|364|146,620,780,544 B|
|合计|728|158.42 GiB|

按实际已分配块计算，排除仍有其他硬链接的文件。direct、static、joint、joint+role 四个主要策略的所有节点镜像均保留。保留全组的 program.bin、golden.bin、output.bin、resident_observed.bin、日志、轨迹、所有计划与配置。历史目录和未完成现场不在清单内。

[逐组结果、配置和验证入口](../experiment/results/prefill_static_dynamic_20261216_01/retention/runs.csv) · [汇总与限制](PREFILL_STATIC_DYNAMIC_RESULTS_20261216_ZH.md) · [编译与运行说明](../experiment/static_prefill/README.md) · [各组哈希](../experiment/results/prefill_static_dynamic_20261216_01/inventory/) · [实测库哈希](../experiment/results/prefill_static_dynamic_20261216_01/selected/libraries.json)

每个候选节点的已用区域已与初始化或组装输出按 4 KiB 四节点轮转逐字节比对，未用尾部已验证全零，记录整文件 SHA-256。处理后常规性能分析、逐张量验证和轨迹分析不受影响。单节点诊断须先恢复，依赖原始 program.bin、output.bin 和对应 inventory JSON。恢复会新建文件，不恢复原 inode、硬链接关系和稀疏块分布。完整 SST 重跑还依赖本机库、冻结输入和 MPI 套接字。Vanadis 调度成本未接入全图。

```bash
cd /data/jjgong/LLM
base=experiment/results/prefill_static_dynamic_20261216_01
python3 experiment/static_prefill/image_inventory.py --restore "$base/inventory/s1024-inline.json" "$base/restored-s1024-inline"
```

## 执行状态

用户于 2026-12-16 明确确认只清理清单内 728 个节点文件。执行前再次核对清单哈希、每个文件的路径、inode、大小、修改时间、重建源和校验记录。已严格按清单执行。删除记录与清单逐路径一致，保留四套主要策略的 224 个节点文件，核查这 91 个目录中另 4,714 个文件的 inode 均未改变。按最后一个硬链接释放的磁盘块共 170,104,737,792 B（158.42 GiB），操作窗口内文件系统可用空间从 481,079,660,544 B 增至 651,178,344,448 B，净增 170,098,683,904 B（158.42 GiB）。并行实验仍在写文件，两个口径有小幅差异。

[逐项记录](../experiment/results/prefill_static_dynamic_20261216_01/retention/removed.csv) · [执行后核验](../experiment/results/prefill_static_dynamic_20261216_01/retention/verified_removal.json)
