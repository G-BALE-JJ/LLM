# S1024 单层 Prefill 驻留规划关键路径复核

本轮复核同一 `direct+page+dma` 配置下的 B4 短持有时间规则、B5 逐核规划和 B6 双核联合规划。三个运行均使用 L1、零 Decode、种子 11 和相同的 TileMC v0.2 FP16 Projection、冻结 SST 库、输入、任务 DAG、地址布局和 HBM/NoC 配置。每核在晚段选择两个 64 KiB 候选，三组均实际驻留 32 个晚段对象。规划差异体现在驻留清单及由其生成的 LTCM 元数据。TTFT 取请求准入到首 token 写回 ACK 且所属 Manager 收到完成的周期差，包含最终 RMSNorm 和完整 LM Head。每 1,000 SST ticks 为 1 cycle。完整原始运行位于实验主机的 `experiment/results/v02_pipeline_20261218_01/runs/`。[实验背景](PREFILL_V02_PIPELINE_20261218_ZH.md#同预算驻留规划) · [本轮独立审核](../experiment/results/ffn_v02_path_verify_20261219/raw_audit/verification.json)

## 全图结果

| 指标 | B4 | B5 | B6 | B6 − B5 |
|---|---:|---:|---:|---:|
| TTFT（cycles） | 4,887,133 | 4,949,166 | 4,964,663 | +15,497 |
| 最后一个 Down 退休（cycle） | 4,043,476 | 4,054,738 | 4,052,725 | −2,013 |
| 请求开始到首次 LM 派发（cycles） | 4,289,808 | 4,309,940 | 4,308,696 | −1,244 |
| 首次 LM 派发到最后一个 LM 回执（cycles） | 596,019 | 637,902 | 654,676 | +16,774 |
| 最后一个 LM 回执到首 token 确认（cycles） | 1,306 | 1,324 | 1,291 | −33 |
| DMA 落地页等待（worker·cycles） | 0 | 46,349 | 33,256 | −13,093 |
| 晚段驻留对象的逻辑持有时间之和（worker·cycles） | 11,701,752 | 15,109,440 | 15,461,218 | +351,778 |

三组最后退休的 Down 均为 Worker 13 的任务 27093。B6 在 LM 发射之前已领先 1,244 cycles，LM 跨度增加 16,774 cycles，末段确认减少 33 cycles，差值闭合至 +15,497 cycles。B4 比 B5 少用 62,033 cycles，其中 41,883 cycles 来自较短的 LM 跨度。三组各校验 26,705 个张量逐位相同，KV 精确，首 token 为 94533，各自核对 16 笔 Down C 保护与 2,048 个 A 块的写 ACK、末读和关闭，还核对 mapped DMA ACK、NoC 额度归还、HBM 队列及 LTCM 排空。[审核汇总](../experiment/results/ffn_v02_path_verify_20261219/raw_audit/summary.csv) · [Down C 保护](../experiment/results/ffn_v02_path_verify_20261219/raw_audit/claims.csv) · [DMA 准入记录](../experiment/results/ffn_v02_path_verify_20261219/raw_audit/rejections.csv)

B6 的目标函数根据原始写回轨迹估计每对 Worker 在各晚段上的排空节省，预测相对 B5 的八组局部节省之和增加 26,378 组·cycles。实际八组的晚段跨度全部变长，合计增加 43,696 组·cycles。其中四组的驻留选择完全相同，合计仍增加 20,593 组·cycles。这个对照显示规划动作有组外影响。组跨度与对象持有时间可在请求内重叠，TTFT 用实际首 token 事件计量。[规划预测](../experiment/results/v02_pipeline_20261218_01/planning.json) · [各组实测](../experiment/results/ffn_v02_path_verify_20261219/raw_audit/suffix_groups.csv)

## 两条影响 LM 的实测路径

**最终 RMSNorm 的交换分支发生变化。** B4 和 B5 的任务 27607 成功把末行提供给 16 个 Worker 的 LTCM。B6 在周期 4,292,812 收到分配器 `busy`，转为 HBM 写回。16 个延迟副本均未发布。B6 因此为末批归一化增加 16,384 B 的逻辑 HBM 写，32 个 LM 任务各增加 4,096 B 的逻辑 HBM 读，总计多读 131,072 B。`busy` 对应交换准入的时序条件，轨迹保留了回退原因，触发 busy 的具体分配器及其内部状态仍缺逐周期记录。本机三组的 `trace.csv.ltcm.csv.exchanges.csv` 第 3138 行记录任务 27607 的交换状态。[交换准入与回退](../src/sst/elements/golem/hybrid/hybridRuntime.cc#L1981)

Worker 13 首批从 Worker 启动到首个输入 ACK 从 9 增至 1,181 cycles，从 ACK 到首个 MAC 启动由 811 缩至 24 cycles。合起来，B6 首个 MAC 启动相对该 Worker 的启动晚了 385 cycles。该区间同时包含并行的权重准备。本机的 B5 和 B6 任务轨迹 `trace.csv.tasks.csv` 记录了任务 27621 的首读和回执。[GEMV 输入实现](../src/sst/elements/golem/hybrid/hybridRuntime.cc#L4613)

**Worker 13 的首批写回推迟了它的下一批。** B5 最晚返回的是 Worker 0，B6 最晚返回的是 Worker 13。同一个 Worker 13 首批写请求到结束从 1,005 增至 11,804 cycles，增加 10,799 cycles。首批退休晚了 15,317 cycles，下一批派发均在本 Worker 首批退休后 55 cycles。两批从首个到末个原生 MAC 的跨度分别增加 5,377 和 2,375 cycles，两组的每批 MAC 数都为 2,048，每次满 K MAC 均为 36 cycles。Worker 13 第二批最终晚退 17,036 cycles，B5 原本由 Worker 0 晚于 Worker 13 的 1,506 cycles 抵消了其中一部分，因此全图最后一个 LM 回执实际晚了 15,530 cycles。[逐 Worker、逐批实测](../experiment/results/ffn_v02_path_verify_20261219/raw_audit/lm_workers.csv)

B4 同样走 LTCM 输入，Worker 13 首批写回用时 12,119 cycles。B4 的优势主要来自更早的 LM 开始和更短的第二批计算跨度。三组一起比较，可以把输入回退与末端写回分别度量。[逐 Worker、逐批实测](../experiment/results/ffn_v02_path_verify_20261219/raw_audit/lm_workers.csv)

## GM 与 HBM 回放

三组都使用原构建、输入和驻留计划，开启同一方法选取的 GM/HBM 观察窗口。三组分别与原运行匹配 TTFT、汇集后 HBM 输出摘要、片上驻留内容、任务与准入轨迹、首 token 事件、校验及网络配置。Worker 13 的两次 8 KiB logits 写回均完整关联了 GM 片段和每笔 32 B 的 Ramulator2 请求，共核对 1,536 笔写事务。观察范围覆盖 Worker 13 的完整写回区间，并在 Worker 0 和 13 的 MAC 序列上采样。[B4 回放核验](../experiment/results/ffn_v02_path_verify_20261219/replays/s1024-direct+page+dma+b4/observation.json) · [B5 回放核验](../experiment/results/ffn_v02_path_verify_20261219/replays/s1024-direct+page+dma+b5/observation.json) · [B6 回放核验](../experiment/results/ffn_v02_path_verify_20261219/replays/s1024-direct+page+dma+b6/observation.json)

| Worker 13 首批写回 | B4 | B5 | B6 |
|---|---:|---:|---:|
| 发起写回到 Worker 结束（cycles） | 12,119 | 1,005 | 11,804 |
| 决定最后一个 GM 回执的 HBM 节点 | 1 | 0 | 1 |
| 该片段最后完成事务从后端接收到首条 DRAM 命令（cycles） | 12,001.6 | 866.4 | 11,675.2 |
| 同一节点在整个写回区间内发出首条命令的 LM 权重读（B） | 2,905,088 | 179,456 | 2,882,816 |

B6 首批写回多出的 10,799 cycles 可追到接收后等待首条 DRAM 命令，临界事务的这一项增加了 10,808.8 cycles，其余环节净缩短 9.8 cycles。三个临界事务在 GM 发射队列及后端准入阶段的记录均为 0 cycles。B4 同样在节点 1 等待约 12,002 cycles。重叠的 LM 权重读按节点统计，涵盖多个通道，当前证据能定位等待环节，单笔权重读的竞争贡献仍缺匹配干预。[写回区间分解](../experiment/results/ffn_v02_path_verify_20261219/lm_write.csv) · [GM 片段及 HBM 事务](../experiment/results/ffn_v02_path_verify_20261219/lm_write_fragments.csv) · [同窗 HBM 读](../experiment/results/ffn_v02_path_verify_20261219/lm_write_read_overlap.csv)

## 下一轮对照

统一末行输入的配对已完成。两组均走 HBM 后，B6 仍比 B5 多用 21,487 cycles。[统一 LM 输入路径配对](PREFILL_V02_FFN_COMMON_LM_ROUTE_20261219_ZH.md)

保留 B4 作为强对照。用预先确定的留出输入重新量化 B4、B5、B6，重点预测组外争用和 LM 最晚回执。当前证据范围为同一输入的三种驻留策略及其可复现时间线。

从项目根目录复核原始三组或重新运行窗口观察。观察使用新的目录，依赖 12 月 18 日的原始输入、节点初始化镜像、冻结库和本机 SST。回放保留原始节点输出，汇集后在内存中验证。原生 TU 时序从原始完整计算轨迹取得。[回放脚本](../experiment/results/ffn_v02_path_verify_20261219/replay_lm.py) · [事务关联脚本](../experiment/results/ffn_v02_path_verify_20261219/check_lm_writes.py)

```bash
cd /data/jjgong/LLM
original=experiment/results/ffn_v02_path_verify_20261219
work=$(mktemp -d experiment/results/ffn_v02_path_recheck.XXXXXX)
python3 -B experiment/static_prefill/v02_audit.py "$work/raw_audit" --jobs 3 --cases \
  s1024-direct+page+dma+b4 s1024-direct+page+dma+b5 s1024-direct+page+dma+b6
cp "$original/replay_lm.py" "$original/check_lm_writes.py" "$work/"
mkdir "$work/replays"
for policy in b4 b5 b6; do
  python3 -B "$work/replay_lm.py" "$policy" || exit 1
done
python3 -B "$work/check_lm_writes.py"
```
