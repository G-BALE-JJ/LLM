# Prefill QK 工作区与 Down C 进展

S1024 首版统一准入有 230 个 QK 任务遇到必需工作区拒绝。全部拒绝来自物理目录项限制，拒绝时空闲页中位数为 364 页。QK 的 A/B/C 工作区分别占用 2、8、4 个 4 KiB 页和各 1 个目录项。跟踪 QK 的输出地址与 Softmax 的输入地址后，标准组与首版候选分别有 1,728 和 1,882 个 score 写入 HBM。对应 Softmax 的读到 ACK 的 P95 分别为 387 与 390 cycles。 [首版轨迹复算](../experiment/results/ltcm_qk_progress_20261211/initial-qk-summary.json)

## 调度候选

- QK 在最后一个 DAG 前驱未完成时进入候选集合。选择后继工作区预算时，已就绪或位于更早任务位置的 QK 可优先进入现有试分配。试分配覆盖 A/B/C，保留 score 驻留和 HBM 回退两条路径。
- Down 首个本地 A/C 事务最多等 8,192 cycles，让上游任务在候选组内继续推进。期限到达或前驱全部完成后，沿用同一事务承诺 Down C 和所需需求搬运空间。候选等待期间，数据留在各生产者通过既有路径持有的位置。
- DMA 限额保留一个发射机会。已取得 landing 的 demand 片段能独立完成并回收时，试分配可以使用这项进展依据。Down 已提交的物理保护沿用管理器原约束。
- 相邻兼容残差共享目录项作为单独的对照。历史数据表明它可将 S1024 的跨层残差从每核 16 项合并到 4 项。 [残差目录合并](LTCM_RESIDUAL_DIRECTORY_SHARING_ZH.md#合并规则)

S512 与 S1024 使用相同的运行时二进制、现有硬件容量和数值契约。两种长度在同一轮运行标准组、首版统一准入、QK 预算、Down 保护时机、DMA 落地余量及组合组，并比较含残差合并的配置。 [运行脚本](../experiment/results/ltcm_qk_progress_20261211/run_campaign.py) · [分析脚本](../experiment/results/ltcm_qk_progress_20261211/analyze.py)

| 策略 | S512 TTFT（cycles） | S1024 TTFT（cycles） |
| --- | ---: | ---: |
| 标准 | 4,669,325 | 9,118,270 |
| 首版统一准入 | 4,501,630 | 9,209,478 |
| 首版加 QK 工作区预算 | 4,494,834 | 9,191,789 |
| 首版加延迟 Down C 保护 | 4,501,630 | 9,215,425 |
| 首版加在途 demand 落地额度 | 4,500,704 | 9,202,170 |
| 首版加上述三项 | 4,544,861 | 9,246,266 |
| 标准加残差目录合并 | 4,669,325 | 9,042,708 |
| 标准加残差目录合并和 QK 工作区预算 | 4,651,217 | 9,033,060 |
| 首版加 QK 工作区预算和残差目录合并 | **4,494,834** | **9,098,755** |
| 上一组合加在途 demand 落地额度 | 4,544,861 | 9,092,315 |
| 首版加三项改动和残差目录合并 | 4,544,861 | 9,101,318 |

标准组单加残差目录合并后，S1024 遇到工作区拒绝的 QK 从 223 个降到 90 个，score 回退从 1,728 次降到 149 次。再加 QK 预算后，两项指标降到 82 个和 136 次。这两组沿用标准 Down 准入。22 组全图回放及 S65 组合冒烟均通过逐位输出、精确 KV、架构审计和页、目录项、DMA 落地归还检查。42 项 Python 回归、4/8 段的 RTL 轨迹重放及 DMA 落地拥塞微测通过。 [完整配对汇总](../experiment/results/ltcm_qk_progress_20261211/matched-summary.json)

## 采用现有 Down 保护时机的组合

统一准入、QK 工作区预算和兼容残差合并一起启用时，S512 从 4,669,325 降到 4,494,834 cycles（−3.74%），S1024 从 9,118,270 降到 9,098,755 cycles（−0.21%）。两种长度的 HBM 逻辑读写分别减少 47.63 MiB 和 87.43 MiB。S512 两次等价配置的任务时间线逐字节一致。S1024 逐笔核对 32 个 Down 工作区的保护、A 首块写入、C 认领和计算启动顺序。 [配对汇总](../experiment/results/ltcm_qk_progress_20261211/matched-summary.json)

S1024 遇到工作区物理目录拒绝的 QK 任务从 223 个降到 104 个，拒绝到获批的 P95 从 106 降到 96 cycles。QK score 写回 HBM 的次数从 1,728 降到 168。发生落地阻塞的 demand DMA 片段等待 P95 从 4 增至 92 cycles。C 保护至认领的 P50 从首版的 1,354,204 降到 1,347,199 cycles。延迟首个 A/C 事务的对照错过了 TE 私有 C 缓冲，32 笔 C 保护全部增加为 128 个共享页。该对照的 S1024 TTFT 为 9,215,425 cycles。

额外应用在途 demand 落地额度后，S1024 首 token 再提前 6,440 cycles，S512 晚 50,027 cycles。组合保留了原有 DMA 落地余量判定。通过以下开关复现该组合。

```bash
export LD_LIBRARY_PATH="/local/packages/dramsim3${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export GOLEM_LTCM_SAMPLE_OCCUPANCY=1
python3 experiment/ltcm_geometry.py --prompt 1024 \
    --source experiment/results/replay_inputs/source/s1024-source \
    --unified-sram-admission --qk-workspace-progress --share-residual-entries \
    --ltcm-timeline --compact-artifacts --out experiment/results/qk-progress-s1024
```
