# S1024 页拒绝与前端布局诊断

使用 direct 管理器、4 KiB 页、72 项、4 段、16 workers 和两层纯 Prefill。TTFT 从请求开始计至首 token 写回且管理器收到确认。1,000 SST ticks 为 1 cycle。所有候选保持完整任务描述符，关闭动态空闲池和差量派发。未改管理器 RTL 或人为调整延迟。

|运行|TTFT cycles|DMA 页拒绝|其中写回|平均页占用|
|---|---:|---:|---:|---:|
|direct|9,926,012|1,037,635|857,116|43.586%|
|前端 Q 布局|9,807,090|1,039,203|857,160|44.066%|
|布局与副本直达|9,732,858|1,101,204|918,156|43.988%|

[逐项指标](../experiment/results/ltcm_pressure_20261215/report.csv)末行是第二构建的基线复跑。基线与布局版同构建。组合与复跑对照使用不同构建路径，libhybrid.so 的 .text 一致，整库哈希不同。两次基线的 trace.csv 和逐次 DMA 拒绝文件逐字节相同。组合仅供诊断。全部通过张量逐位、KV、架构审计、分配与落地清账，每组 32 笔 Down C 兑现。仅验证 S1024，保留原默认策略。

## 拒绝根因

[按张量归因](../experiment/results/ltcm_pressure_20261215/s1024-base/page_sources.csv)显示全部 DMA 页拒绝均来自 Gate/Up。128 B 输出写回占 82.60%，其余为 4096 B 权重读取。所有拒绝时普通可用页均为零，其中 1,037,629 次还有 88 页受保护，另 6 次还有 112 页。计数包含重复尝试。不能用全图平均空闲页直接推断瞬时可分配量。后续重点应是缩短 Gate/Up 输出到 SwiGLU 末读的生命周期、减少回写，保留 Down C 的进展保证。

## 实现边界

[前端](../experiment/persistent_prefill/frontend.py)重写 RoPE 输出和 QK 输入的地址与行步长，重建依赖与驻留计划。原始和新 schedule.bin 一致。独立 oracle 只做相同排列，按原逻辑逆置换后逐位相同。现有描述符可表达新布局，Q 作为 HBM 首读时由每块 64 个分片降至 2 个。编译器输出 [32 组 B 工作区计划](../experiment/results/ltcm_pressure_20261215/s1024-layout/workspace_plan.json)，依赖链涵盖 17,408 个 QK/PV 任务。该计划仅供离线分析，未计入绑定收益。

直达候选使用已获准的延迟副本目标，按照原行跨度取数并在原投机额度内写入已分配的 Handle。等待 grant 和所有分片写 ACK，再发布给读者。实测 967 个副本、6,873,088 B。该路径不改变 Gate/Up 输出回写方式。

[网络配置](../experiment/results/ltcm_pressure_20261215/s1024-base/resolved_network.json)的单向上限为单 worker 256 B/cycle、单 mesh 链路 512 B/cycle、单 HBM NIC 512 B/cycle。[HBM 配置](../test/golem/architecture/ramulator/hbm2e_2500.yaml)每节点 8 个 128 bit 通道、2500 MT/s，名义 320 B/cycle，四节点合计 1280 B/cycle。跨 worker 传输由源端读、NoC 发送、目的端写完成。实际吞吐还受协议、路由和端口竞争影响。

## 复现

在 LLM 根目录使用新输出目录，逐个执行以限制 HBM 文件磁盘占用。运行需要本机 MPI 套接字。

```bash
for mode in base layout both; do
  python3 experiment/persistent_prefill/pressure_run.py --shape s1024 --mode "$mode" --out "experiment/results/pressure_replay/s1024-$mode" || exit 1
done
python3 experiment/persistent_prefill/pressure_report.py experiment/results/pressure_replay/s1024-*
```
