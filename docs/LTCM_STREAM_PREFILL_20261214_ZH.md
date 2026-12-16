# LTCM 每拍翻译与 Prefill 全图验证

**72 项、4 段、4 KiB 页的新版在 1 GHz 布线前 STA 达标，翻译 II 从 6 降到 1 cycle。** S1024 的 TTFT 降低 545,488 cycles，仍高于旧单步模型 1,158,583 cycles。建议将 `stream` 作为下一轮 1 GHz 实验对照。保留默认配置，以便复查历史结果。

## 相同构建下的 Prefill

2 层、16 workers，标准形状 H2048/FFN8192，窄模型 H1024/FFN4096。固定任务图、程序、输入、资源与调度策略，TTFT 从请求开始计到首 token 写回确认，1,000 SST ticks 为 1 架构 cycle。下表 HBM 为逻辑读写合计，新版减上一版。

|形状|split，cycles|stream，cycles|节省 cycles|降幅|HBM 变化 B|
|---|---:|---:|---:|---:|---:|
|S17|1,468,351|1,404,875|63,476|4.32%|−40,704|
|S64|1,715,947|1,674,023|41,924|2.44%|−28,160|
|S65|2,639,371|2,588,125|51,246|1.94%|−131,456|
|S65 窄模型|1,416,373|1,337,584|78,789|5.56%|−88,448|
|S256|3,399,631|3,209,318|190,313|5.60%|−485,376|
|S512|5,182,765|4,946,464|236,301|4.56%|+493,568|
|S1024|10,852,717|10,307,229|545,488|5.03%|−1,335,296|

另跑 S1024 单步模型，复现历史的 9,148,646 cycles。15 个运行实际加载的库与 RTL 源码哈希一致，全部通过架构审计、KV 精确检查、204,439 项累计张量逐位比对，以及 LTCM 和 DMA 落地资源清账。[构建核对](../experiment/results/ltcm_stream_20261214/builds.csv) · [全图配对](../experiment/results/ltcm_stream_20261214/pairs.csv) · [全量指标](../experiment/results/ltcm_stream_20261214/summary.csv)

## S1024 的翻译反压

|计数|旧单步模型|split|stream|
|---|---:|---:|---:|
|成功翻译|8,312,097|8,271,226|8,276,662|
|反压总次数|3,103,782|69,865,471|784,669|
|对象尚未发布|10,674|296,894|332,310|
|扩展范围尚未发布|0|0|0|
|在途额度已满|0|0|0|
|同拍端口已使用|1,201,105|8,948,136|452,359|
|非接纳拍|0|60,219,940|0|
|翻译器仍被占用|1,892,003|400,501|0|

上一版的反压中 86.19% 来自等待接纳拍。新版总反压降低 98.88%，未出现额度不足。新版比旧单步模型的反压还少，TTFT 却仍高 12.66%。首次翻译的响应延迟仍为 5 cycles，单页分配 II 仍为 27 cycles，旧模型分别为 1 和 8 cycles。反压统计中也包含非关键路径的重复尝试。[各形状反压分解](../experiment/results/ltcm_stream_20261214/backpressure.csv)

## 节省的时间和余下的差距

|S1024 区间，cycles|旧单步模型|split|stream|stream 相对 split 节省|stream 相对旧模型增加|
|---|---:|---:|---:|---:|---:|
|Embedding|32,194|37,954|37,441|513|5,247|
|两层 Attention|3,386,302|4,714,237|4,275,249|438,988|888,947|
|两层 FFN|4,839,637|5,219,538|5,085,966|133,572|246,329|
|末段|890,513|880,988|908,573|−27,585|18,060|

按 Embedding、各层残差完成和首 token 划分不重叠区间。Attention 贡献约 80.5% 的净节省，也占与旧模型差距的约 76.7%。算子可以跨区间重叠，不能把整个区间差值归给某一模块。[阶段数据](../experiment/results/ltcm_stream_20261214/stages.csv)

- QK 首次矩阵读至 ACK 的 p95 从 1,020 降至 789 cycles，旧模型为 579 cycles。QK 任务就绪至派发的正等待累计从 3,465,765 增至 3,510,007 task·cycles，旧模型为 687,631。Down 首读 p95 从 547 升至 639 cycles。SwiGLU 正等待从 43,595,779 降至 42,364,687 task·cycles。提前派发另记，累计指标有并发重叠。[算子数据](../experiment/results/ltcm_stream_20261214/operators.csv)
- 管理器忙导致的 DMA 等待从 22,093,424 增至 22,363,069 worker·cycles，旧模型为 9,070,759。需求 DMA 受阻落地等待 p95 从 77 降至 75 cycles。平均 LTCM 占用从 42.32% 升到 42.92%，每 4,096 cycles 采样并按时长加权的已发布驻留率从 21.90% 升到 22.19%。两版峰值目录占用均为 64/72。
- 页容量拒绝从 1,102,297 增至 1,139,422 次，其中 1,138,447 次来自 DMA 落地。分段拒绝从 18 降到 0，目录拒绝均为 0。S512 页容量拒绝从 2,600 降至 2,472。拒绝次数含重试。[拒绝归因](../experiment/results/ltcm_stream_20261214/pressure.csv)
- S1024 每版各有 32 笔 Down C 承诺，全部满足保护生效、首块写 ACK、认领完成、首次启动的先后顺序。新版发生 16 次认领页重试，首次拒绝至授权最长 382 cycles，未遗留承诺。[逐笔检查](../experiment/results/ltcm_stream_20261214/claims.csv)

下一步优先测量 QK 等待分配授权与首读响应的各自贡献，并单独对照单页 DMA 落地的分配路径。现有证据不支持通过增加 pin 额度来解决剩余差距。

## 实现与边界

主配置为每个 worker 2 MiB、4 KiB 页、72 项目录、每对象最多 4 段，64 个在途访问额度。对照使用上一轮 `PIPELINE=2`，新方案使用 `PIPELINE=3`。两版的分配、页保护、分段限制、回收策略和 SRAM 数据端口不变。旧的单步模型仅用于核对 S1024 周期基线，历史网表未通过 1 GHz。

- [RTL](../experiment/rtl/ltcm_manager/ltcm_manager.sv) 在握手沿锁存句柄、请求区间和对象可见状态。随后读目录，求各段逻辑边界，并行裁剪请求与各段的交集，计算物理地址及长度，最后按逻辑顺序打包。长度和句柄代号校验保留，部分页仍按有效字节限制。跨段请求不用逐段回扫。
- pin、close、unpin 各有一个输入端口，同槽 close 优先。接受 pin 时预占额度，校验失败退还，成功则保留至真实访问结束后 unpin 提交。引用计数按输入顺序更新。一个 8 项环形缓冲保存响应，队首受阻就停止接纳新 pin，含队首最多 6 笔。SRAM 或 DMA 的最后一段完成之前不能归还页面。
- [SST](../src/sst/elements/golem/ltcm/ltcmManager.cc) 以独立的接纳时间和响应时间建模。每 worker 每 cycle 最多接受一个 pin，5 cycles 后可用。关闭与归还引用的输入也改为每拍至多一笔，仍计入流水延迟。任务图假设管理器响应自动接收，真实数据访问继续受原有 SRAM 端口、DMA 窗口与 ACK 约束。同步分配 API 仍可能提前给出失败原因。全图对照反映访问通路整体的变化。
- 反压按失败的 pin 尝试数计，同一请求多次重试会重复计数。每次只计首个阻塞原因，顺序为对象未发布、扩展区间未发布、在途额度已满、同拍入口已使用、非接纳拍、旧翻译器未空闲。统计仅覆盖进入 pin 的调用。各项按 worker 核对加总，未将其换算为 TTFT。

## 主配置微测和时序

|指标|上一版 split|新版 stream|
|---|---:|---:|
|首段翻译延迟 / II，cycles|5 / 6|5 / 1|
|跨两段翻译延迟，cycles|23|5|
|单页分配延迟 / II，cycles|26 / 27|26 / 27|
|同段连续回收 II，cycles|2|2|
|最差建立裕量，ps|+47.6|+29.6|
|最差保持裕量，ps|+31.5|+18.6|
|建立 TNS，ns|0|0|
|每 worker 标准单元面积，µm²|328,393|339,459|

两版从同一 RTL 源文件按参数重新映射，面积增加 3.37%，包括控制器与元数据，不含外置数据 SRAM。采用 Yosys 0.23、ABC、OpenSTA 2.0.17 和 Nangate45 typical，理想 1 ns 时钟，IO 延迟 0，BUF_X1 输入驱动，5 fF 输出负载，功能态复位。无假路径或多周期例外。新版初始映射建立和保持均有小幅违例，加入 193 个输入缓冲并调整 108 个驱动单元后满足要求。两版均应用相同的驱动选择规则。唯一未约束 D 端是接零的 q_run_end_mask[0]，新版另有恒为 1 的 close_ready 与 unpin_ready。结论限于主配置布线前单角，未覆盖时钟树、寄生、多角和系统接口预算。

[时序汇总](../experiment/results/ltcm_stream_20261214/timing.csv) · [新版 STA](../experiment/results/ltcm_stream_20261214/check/synth/d72-s4-p4096/timing.log) · [新版门级仿真](../experiment/results/ltcm_stream_20261214/check/gate.log)

主配置两版门级事件与各自 RTL 逐字节一致。新版连续发出 64 笔 pin，验证额度耗尽和顺序返回。另以 60 笔混合范围、旧代句柄、越界访问及随机响应停顿验证背压。8 组几何的 RTL/SST 重放共核对 50,615 个事件，逐项检查 42,179 次页归还的页号与周期。42 项 Python 回归通过。[重放结果](../experiment/results/ltcm_stream_20261214/replay.csv) · [回归日志](../experiment/results/ltcm_stream_20261214/regress.log)

## 复现

从 LLM 根目录执行。单独运行 Prefill 时通过 `experiment/ltcm_geometry.py --manager-pipeline stream` 选择新版，`--manager-pipeline split` 选择对照。默认配置保持不变。冻结输入对照参见[全图脚本](../experiment/results/ltcm_stream_20261214/cases.py)。

```bash
(
  cd experiment/results/ltcm_stream_20261214
  python3 audit.py && python3 metrics.py && python3 pressure.py
)
cd experiment/rtl/ltcm_manager
eda=/data/jjgong/.cache/ltcm-eda
v=/data/jjgong/.cache/gm-alignment-tools/verilator-4.038/usr
export PATH="$eda/usrroot/usr/bin:$v/bin:$PATH" VERILATOR_ROOT="$v/share/verilator"
out=$(mktemp -d)
PIPELINE=3 bash map_timing.sh 72 4 "$eda/Nangate45.lib" "$out/synth/d72-s4-p4096"
bash replay_pipeline.sh "$out" 72 4 4096 stream
bash check_mapped_72.sh "$out" "$eda/Nangate45.lib" stream
```

复查对照版时另建输出目录，综合使用 `RESIZE_DRIVERS=1 PIPELINE=2`，后两条命令的模式改用 `split`。
