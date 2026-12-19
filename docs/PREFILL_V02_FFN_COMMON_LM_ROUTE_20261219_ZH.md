# 固定 LM 输入路径的 S1024 B5/B6 配对

在 TileMC v0.2 FP16 Projection 的单层 S1024、零 Decode、种子 11 上，统一从 HBM 供应 LM Head 的末行激活后，B6 协作组规划仍比 B5 逐核规划多用 **21,487 cycles（0.435%）**。原始两组让运行时选择末行路径。B5 通过 LTCM 交换分发 RMSNorm 任务 27607 的结果，B6 遇到分配器忙后回退 HBM，原始差值为 15,497 cycles。本轮在同一 `direct+page+dma` 配置内保留两组原有的 FFN 驻留决策。[配对结果](../experiment/results/ffn_v02_lm_hbm_control_20261219/comparison/contrast.csv) · [原始路径复核](PREFILL_V02_FFN_PATH_VERIFY_20261219_ZH.md)

## 干预范围

在各自的离线输入中，从版本 1 的 `ltcm_prefill_exchanges.bin` 移除任务 27607 的单条记录，更新记录数及对应 manifest 计数。保留其余交换记录的原始字节，两个修改后的交换文件具有相同 SHA-256。该任务用既有写回端口将 16 KiB 输出写入原 HBM 地址，既有任务回执推进下游依赖。32 个 LM 任务用各自的 GM 和需求 DMA 从相同 HBM 地址读取同一末行，每个任务对应 4 KiB。保持相同的端口、带宽、落地容量、仲裁、反压和完成 ACK，沿用原来的 GEMV 权重映射。该改动仅用于本次实验的离线元数据，目录包含原输入证据、移除范围和文件哈希。[B5 控制输入](../experiment/results/ffn_v02_lm_hbm_control_20261219/inputs/b5/control.json) · [B6 控制输入](../experiment/results/ffn_v02_lm_hbm_control_20261219/inputs/b6/control.json)

## 完整 TTFT 与配对核验

| 末行输入策略 | B5 TTFT（cycles） | B6 TTFT（cycles） | B6 − B5（cycles） |
|---|---:|---:|---:|
| 原运行时选择 | 4,949,166 | 4,964,663 | +15,497 |
| 统一 HBM | 4,943,176 | 4,964,663 | **+21,487** |

| 统一 HBM 后的分解 | B5 | B6 | B6 − B5 |
|---|---:|---:|---:|
| 最后一个 Down 退休（cycle） | 4,054,738 | 4,052,725 | −2,013 |
| 请求开始到首次 LM 派发（cycles） | 4,308,759 | 4,308,696 | −63 |
| 首次 LM 派发到最后一个 LM 回执（cycles） | 633,142 | 654,676 | +21,534 |
| 最后一个 LM 回执到首 token 确认（cycles） | 1,275 | 1,291 | +16 |
| DMA 落地页等待（worker·cycles） | 46,349 | 33,256 | −13,093 |

两组都实际写回同一地址的 16,384 B，32 个 LM 任务逐个核对多出的 4,096 B 激活读，合计各为 131,072 B，并确认这些任务在 RMSNorm 回执后派发。两组全图逻辑 HBM 读和写分别为 1,613,847,040 B 和 45,345,284 B。每组逐位通过 26,705 个张量，KV 精确，首 token 均为 94533，16 笔 Down C 保护、2,048 个 Down A Tile 的 ACK 顺序、DMA 归还、LTCM 和四个 HBM 节点排空均通过。TTFT 直接读取 `performance.json` 的 `ttft_cycles`，边界为请求准入到首 token 写回 ACK 且所属 Manager 收到完成。每 1,000 SST ticks 为 1 cycle。[逐 LM 任务激活读](../experiment/results/ffn_v02_lm_hbm_control_20261219/comparison/lm_activation.csv) · [全图审核](../experiment/results/ffn_v02_lm_hbm_control_20261219/audit/summary.csv)

分别与原运行逐项对拍，B5 和 B6 在末批 RMSNorm 就绪前的退休轨迹各有 27,596 和 27,595 条完全相同。两组的 FFN 晚段驻留选择、实际落地的 32 个对象及相关时间线也各自相同。B6 原本已经使用 HBM。统一路径后，B6 的任务轨迹、请求事件、输出摘要和 TTFT 与原组一致。B5 改走 HBM 后实测 TTFT 缩短 5,990 cycles，令 B6 相对 B5 的差距扩大相同的周期数。[配对复核记录](../experiment/results/ffn_v02_lm_hbm_control_20261219/comparison/comparison.json)

## 差距出现在哪一段

统一 HBM 后，两组最晚回执都来自 Worker 13。B6 首批比 B5 早退休 20,400 cycles，两组首批写请求到 Worker 结束分别为 11,804 和 11,947 cycles。B6 第二批从首次 MAC 启动到末次 MAC 完成用时 303,293 cycles，B5 为 261,339 cycles，差值为 **41,954 cycles**。B6 最晚 LM 回执从领先变为落后 21,471 cycles，再加首 token 末段确认的 16 cycles，闭合至完整 TTFT 差值。两组同一任务的 2,048 次原生 MAC 保持 K64 的 36-cycle 延迟。当前资源轨迹支持定位到第二批发射间隔，供数、局部端口和权重编程的份额需要更细的匹配轨迹。[Worker 13 时序](../experiment/results/ffn_v02_lm_hbm_control_20261219/audit/lm_workers.csv)

在该输入的同预算、同末行路径下，B6 的 Down 进展和 DMA 页等待改善未转化为完整 TTFT 收益。后续用留出输入验证协作规划时，应先锁定末行路径，并以最晚 LM 回执和首 token 评价组外调度影响。现有 B4 的优势来自原对照环境，本次的统一 HBM 配对覆盖 B5 和 B6。

## 复现

从项目根目录在新目录复跑。实验沿用原运行的只读程序、golden、节点初始化镜像与冻结库。每组分别保存本次节点输出、汇集后的 HBM 镜像摘要、数值校验、配置及轨迹。[运行入口](../experiment/results/ffn_v02_lm_hbm_control_20261219/run_control.py) · [配对审核入口](../experiment/results/ffn_v02_lm_hbm_control_20261219/compare_control.py)

首次后处理从任务记录取错了 RMSNorm 的元素宽度，因而误报缺少写回。已改用被移除的交换描述符计算预期字节数，并从原仿真产物完成核验。首次后处理日志 `b5.log` 和 `b6.log` 保留在实验主机。[最终审核](../experiment/results/ffn_v02_lm_hbm_control_20261219/audit/verification.json)

```bash
cd /data/jjgong/LLM
driver=experiment/results/ffn_v02_lm_hbm_control_20261219
work=$(mktemp -d experiment/results/ffn_lm_route_recheck.XXXXXX)
python3 -B "$driver/run_control.py" --work "$work" prepare
for policy in b5 b6; do
  python3 -B "$driver/run_control.py" --work "$work" "$policy" || exit 1
done
python3 -B experiment/static_prefill/v02_audit.py "$work/audit" --work "$work" --jobs 2 \
  --cases s1024-direct+page+dma+b5 s1024-direct+page+dma+b6
python3 -B "$driver/compare_control.py" --work "$work"
```
