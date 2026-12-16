# Prefill 的 72 项 LTCM 目录验证

每个 worker 配置 2 MiB LTCM、512 个 4 KiB 页，每对象最多 4 个连续物理段。目录配置为 72 或 96 项。两组使用同一构建、统一 SRAM 准入、QK 工作区保护、残差目录共享和既有 Down C 保护，重放相同任务图和数据。SST 每 1,000 ticks 为一个架构 cycle，TTFT 从请求启动计至首 token 写回确认。 [对照脚本](../experiment/results/ltcm_directory_trim_20261212/campaign.py)

## RTL、SST 重放与面积

目录使用 7 位槽号。72 项组测试了槽号 0–71 的逐项填写与翻译，满目录拒绝，槽号 72 的无效访问，最后一项在 pin 生效期间停止回收，unpin 后释放，以及重新分配时拒绝旧代句柄。两组单页分配响应均为 7 cycles，最小连续受理间隔均为 8 cycles，逐页回收。72 项匹配 5,695 个 RTL 事件和 4,798 次物理页归还，96 项匹配 5,792 个事件和 4,822 次物理页归还。42 项 Python 回归通过。 [逐拍记录](../experiment/results/ltcm_directory_trim_20261212/verilator)

同版 RTL 映射到 Nangate45 typical 标准单元库后，单 worker 管理器面积从 299,917 µm² 减至 264,062 µm²，减少 11.95%。最小时钟周期以 1 GHz 架构周期为单位分别为 4.5435 和 4.4794。该静态时序分析使用布线前网表和理想时钟，两组均未达到 1 GHz。面积范围为管理器标准单元，数据 SRAM 位于控制器外。 [综合数据](../experiment/results/ltcm_directory_trim_20261212/synthesis.csv)

## Prefill 全图对照

| 形状 | 72 项 TTFT（cycles） | 96 项 TTFT（cycles） | 单 worker 峰值目录项 |
|---|---:|---:|---:|
| S17 | 1,318,861 | 1,318,861 | 34 |
| S64 | 1,635,892 | 1,635,892 | 34 |
| S65 | 2,468,747 | 2,468,747 | 38 |
| S65／H1024／FFN4096 | 1,292,189 | 1,292,189 | 29 |
| S256 | 2,992,577 | 2,992,577 | 51 |
| S512 | 4,493,726 | 4,493,726 | 68 |
| S1024 | 9,148,646 | 9,148,646 | 66 |

除窄模型外均为 H2048／FFN8192。七对任务时序逐字节一致，汇总的 HBM 流量、LTCM 占用和已发布驻留均一致。两组共完成 151,038 项逐位张量比对，并通过精确 KV、架构审计、LTCM 与 DMA 落地清账。所有运行的分配器目录拒绝、上层目录预算拒绝、分段拒绝和 DMA 目录等待均为零。两组 S1024 分别完成 32 笔 Down C 承诺认领，需求 DMA 落地页等待均为 5,210,217 worker·cycles。 [全图结果](../experiment/results/ltcm_directory_trim_20261212/summary.csv)

S512 的最高实际占用为 68 项。独立核算历史 96 项准入轨迹，计入后续工作区试算和 DMA 预留后一笔请求最多需要 69 项，距 72 项有 3 项余量。全图对照支持将 72 项选为这组 Prefill 架构的目录深度。 [准入核算](../experiment/results/ltcm_directory_trim_20261212/admission_capacity.csv)

用几何实验入口启动 72 项配置时，使用 `--page-bytes 4096 --directory-entries 72 --segments 4 --rtl-timing --unified-sram-admission --qk-workspace-progress --share-residual-entries`。对照脚本复用七种输入和独立 oracle。
