# Prefill 全图基线与统一 SRAM 准入

标准组用 `experiment/run.py` 重放 S512 和 S1024 纯 Prefill，候选组使用 `experiment/ltcm_geometry.py --unified-sram-admission`。配对共享 SST 动态库、输入、程序、依赖图、HBM 配置和独立 oracle。标准组与候选组均使用每核 2 MiB LTCM、4 KiB 页、64 个目录项、每对象最多 8 段及现有 DMA 额度。TTFT 从请求开始计至首 token 写回确认。

## 准入与回收规则

- `HybridRuntime::reserveTask` 使用现有 LTCM 事务检查本次申请、后继必需工作区和 demand DMA 落地预算。全图已有的工作区、输出和 Attention 路径继续调用该入口，交换副本和按时预取也从该入口提交。可沿用的同核 A 按同一份工作区记账。目录与段限制由管理器在原事务中检查。
- 同核 Down 在首个片上 A 窗接受写入前取得 C 保护。候选优先通过现有 TE 私有 C 接口取得一部分容量，再用管理器的 `Protect` 保留其余页、C 的目录项和 demand 落地额度。保护失败时，生产者在写出前选择已有 HBM 路径。当前驱 GEMM 可以独立完成时，它的临时 B、C 或 cohort 工作区可借用受保护页，Down 在这些页实际归还后通过 `Claim` 取得 C。
- `NetworkMemory` 给 demand 保留一笔发射机会和一个可用落地页及目录项，投机请求使用其余资源。写 ACK 发布数据，最后读者完成和在途访问 ACK 触发关闭后的物理回收。必需工作区在相应资源实际恢复时重试。

## 基线与结果

基线采集任务就绪、准入申请、grant、首次矩阵读取及其 ACK、最后读者关闭和实际页回收。对普通驻留输出，用带物理页归还记录的归档进行关联，复算器先逐字节核对整图任务时间线。普通输出的写入时间以写 ACK 之后的 producer 完成为上界，Down 的片上 A tile 另有准确的写 ACK 和最后一次读 ACK。准入日志同时记录申请前实际可分配页数、目录项数及累计回收页数。

| 长度 | 标准组 TTFT（cycles） | 统一准入 TTFT（cycles） | 变化 |
| --- | ---: | ---: | ---: |
| S512 | 4,669,325 | 4,501,630 | −167,695（−3.59%） |
| S1024 | 9,118,270 | 9,209,478 | +91,208（+1.00%） |

S512 的基线中，787 次页拒绝全部在两个 FFN 区间。普通驻留输出覆盖 13,849 次最后读者关闭事件，关闭到最后一页可重用的 P95 为 3 cycles。候选把两个 FFN 区间合计缩短 169,154 cycles，全图 HBM 逻辑读写减少 47.97 MiB，平均已发布驻留从 5.61% 增至 6.81%。[S512 汇总](../experiment/results/ltcm_sram_admission_20261211/s512-summary.json)

S1024 的基线中，1,191 次页拒绝集中在 FFN，第二层 Attention 有 6,497 次目录拒绝。50,326 次普通驻留输出的最后读者关闭事件中，关闭到最后一页可重用的 P95 为 11 cycles。候选的 32 笔 Down C 保护全部成功认领，时间线逐笔满足保护 grant、A 首块写 ACK、C claim grant、Down 首次计算的顺序。保护到认领的 P50 为 1,354,204 cycles。发生落地阻塞的 demand DMA 片段等待 P95 由 4 增至 87 cycles，两段 FFN 合计延长 87,928 cycles。候选目录日志还覆盖纳入统一入口的预取申请，跨策略比较目录压力时应按相同申请路径取数。[S1024 汇总](../experiment/results/ltcm_sram_admission_20261211/s1024-summary.json)

所有配对组通过逐位输出、精确 KV、架构审计及 LTCM 页、目录和 DMA 落地归还检查。S65 尾形对照了最终日志格式，1,433 个张量逐位一致。42 项 Python 回归通过，4 段和 8 段的 Verilator 归档轨迹分别在当前 SST 中重放 4,732 和 4,743 个事件，逐周期匹配物理回收。DMA 拥塞微测验证第三笔读在首笔落地确认后发射。S1024 的 TTFT 回归使统一准入保留为实验选项。

## 复算

```bash
export LD_LIBRARY_PATH="/local/packages/dramsim3${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export GOLEM_LTCM_SAMPLE_OCCUPANCY=1
shape=512
source_dir="experiment/results/replay_inputs/source/s$shape-source"
python3 experiment/run.py --prompt "$shape" --source "$source_dir" \
    --ltcm-timeline --compact-artifacts --out "experiment/results/replay-s$shape-control"
python3 experiment/ltcm_geometry.py --prompt "$shape" --source "$source_dir" \
    --ltcm-timeline --compact-artifacts --unified-sram-admission \
    --out "experiment/results/replay-s$shape-unified"
```

原始任务时间线、配对结果和复算脚本位于 [本轮实验目录](../experiment/results/ltcm_sram_admission_20261211/)。
