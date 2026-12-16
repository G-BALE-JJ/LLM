# Gate/Up 驻留上限与 DMA 页余量

S1024 纯 Prefill 的组合候选将 DMA 页拒绝从 1,037,635 次降至 0，TTFT 从 9,926,012 降至 9,798,752 cycles。HBM 逻辑读写增加 2,113,536 B，已发布驻留率下降 0.749 个百分点。该候选用于研究压力与流量的权衡，正式对照仍为 direct。

## 阻塞路径

以第一层 Worker 0 为例，前四组 Gate/Up 对应首个 32 个 K Tile 的 Down A 窗口。第 5 组在 cycle 2,681,661 已经就绪，首个 SwiGLU 消费者到 cycle 3,761,709 才派发。后续窗口需要等 Down 启动，而 Down 与前置 Gate/Up 共用计算通道。直接给后续 Gate/Up 加等待 SwiGLU 结束的依赖会形成循环等待。对持有到下一窗口的输出借用 Down C 页也有相同风险。

[逐组生命周期](../experiment/results/ffn_pressure_20261216/lifetimes.csv)以两个生产者较晚退休到末位消费者退休为区间，包含排队和执行。该区间在 HBM 回退后也存在，不能视作实际页驻留周期。

## 候选与消融

沿用 4 KiB 页、72 项、4 段、2 MiB LTCM 和原有完整任务描述符。TTFT 从请求开始至首 token 写回及管理器确认，1,000 SST ticks 对应 1 cycle。

- cap 在编译期仅对单读者 Down 分组保留首窗口四对和后续三对 Gate/Up 的片上候选资格。其余九对直接走现有 HBM 路径。三对是本轮实验参数，来自基线耗尽普通页前可完整接纳的对数。保留原依赖、生产者顺序和所有消费者。
- window 在原前置 GEMM 临时工作区借页计算中，使用已有 16 个 DMA 槽的完整页预算作为下限。它改变借用决策，仍由现有 RTL 接口处理借用、归还与 C 认领。只有独立于 Down 完成的 B、C 和 cohort 临时空间可借用。实际准入仍保留原最小需求额度。仿真采用原准入路径的控制时序，目标处理器软件开销待独立验证。
- both 同时使用上述两项。所有权重与输出保留原 DMA、LTCM 翻译、端口、ACK 和回收路径。

|S1024|TTFT cycles|DMA 页拒绝|全部页拒绝|Gate/Up 回写任务|已发布驻留率|
|---|---:|---:|---:|---:|---:|
|direct|9,926,012|1,037,635|1,038,550|534|22.406%|
|cap|9,895,440|678,283|678,290|577|21.844%|
|window|9,885,759|395,802|396,707|530|22.281%|
|both|9,798,752|0|7|576|21.657%|

组合剩余 7 次页拒绝全部属于输出申请，另有 4 次目录、1 次分段拒绝。DMA 管理器忙等待从 14,430,929 降至 6,554,429 worker·cycles。两层 FFN 合计节省 84,816 cycles，第二层 Attention 增加 15,093 cycles，末段节省 57,537 cycles。TU 利用率从 19.889% 升至 20.147%。平均页占用率从 43.586% 降至 43.077%。拒绝计数包括多次重试。将更多输出预先放到 HBM 也会减少申请次数，因此必须结合 HBM 流量与 TTFT 评价。

七种形状共 16 组同构建运行通过 257,840 项张量逐位检查、KV、架构与资源清账。S1024 每组的 32 项保护均通过首块 ACK、认领和启动顺序核对。其余六个形状没有符合条件的单读者窗口，仅复跑 direct 和 window，任务轨迹逐字节相同。S512 仍有 1,664 次 DMA 页拒绝。所有节点原始镜像均保留。

[完整指标](../experiment/results/ffn_pressure_20261216/summary.csv) · [区间与采样](../experiment/results/ffn_pressure_20261216/stages.csv) · [运行脚本](../experiment/persistent_prefill/ffn_pressure.py) · [核验脚本](../experiment/persistent_prefill/ffn_audit.py)

在 LLM 根目录执行 python3 experiment/persistent_prefill/ffn_audit.py 可复查。运行脚本使用已有冻结输入和固定输出目录，跳过已有 host_timing.json 的运行。全新复现实验时应将 OUT 指向同文件系统的新目录，保留已有归档。
