# LTCM 单页提前提交与八段翻译时序

**建议保留五级流式访问。** 在这次 64 项、8 段的 TileMC v0.2 单层对照中，提前提交使 S512、S1024 的首 token 分别提前 81,816、197,759 cycles，S17 则晚了 11,364 cycles。开启需要额外 4.19% 的 Manager 标准单元面积。以长输入为主时推荐开启。考虑短输入回退与资源开销，保留通用默认关闭及历史 DIRECT 默认开启。该开关是综合期配置，实验中的两个值代表两份硬件。

## 两个独立选择

[RTL](../experiment/rtl/ltcm_manager/ltcm_manager.sv) 的 `LTCM_MODE` 控制访问调度，`SINGLE_PAGE_COMMIT` 控制分配器是否允许单页提前提交。下表为同一功能在各入口中的写法。

|入口|访问调度|单页提交|
|---|---|---|
|RTL 顶层|LTCM_MODE，默认 FULLY_PIPELINED（编码 3）|SINGLE_PAGE_COMMIT，0 或 1|
|Verilator|--mode stream|--single-page-commit 0 或 1|
|综合 / 回放|MODE=stream / 第五个参数 stream|环境变量 SINGLE_PAGE_COMMIT=0 或 1|
|SST|rtl_timing=1、rtl_stream=1、rtl_direct=0|single_page_commit=0 或 1|
|实验 manifest|ltcm_rtl_timing、ltcm_rtl_stream 为真，ltcm_rtl_direct 为假|ltcm_single_page_commit|
|ltcm_geometry.py|--manager-mode stream|--single-page-commit 或 --no-single-page-commit|

stream 和 split 均支持独立开关，历史 direct 保留为 stream 加默认开启的兼容预设，显式开关优先。legacy 和 fixed 缺少这套描述符时序，拒绝开启。原有 fast_single_frame 是单页优先编码器开关，本次始终保留编码器。

单笔 CHECK 只有一个新对象、无试分配、无扩展、不借用保护页且仅占一页时，复用位图编码器，在描述符检查期间选定未保护的空闲页和空闲目录项。合法性、代际、容量与余量检查全部生效。成功时目录写总线、占用位图、计数和 grant 同沿更新。非法请求仍报错，其余合法请求进入常规分配状态机。开启时位图回收也使用已寄存的独热清除掩码，回收时序不变。分配仍只有一个事务上下文，和回收互斥。

[模型](../src/sst/elements/golem/ltcm/ltcmManager.cc) 继续执行实际选页和检查，成功单页的提前提交代价为头部 2 加描述符 6，普通单页另经过 PREPARE、SINGLE、PICK、NEXT、COMMIT、PUBLISH 共 18 cycles。以下均按输入握手沿到结果可见计数，不包含响应消费等待。

|操作|关|开|
|---|---:|---:|
|单页分配延迟 / II|26 / 27|8 / 9|
|连续两页分配延迟|31|31|
|前置八个空洞的两页分配延迟|95|95|
|单段及跨段 Pin 延迟 / II|5 / 1|5 / 1|
|同段回收 II|2|2|

## 八段数据通路与时序

原版本的 4 段结果不能外推到 8 段。按全图实际几何重新测量时，原两组都在 q_pin_lengths 到 boundary[8] 违例。以下优化均保持 C0 接收，C1 读目录，C2 得到段边界，C3 越界检查和裁剪，C4 寄存物理片段，C5 引用提交与响应入队。先试平衡加法树，仍有约 0.13 ns 违例。最终用 3:2 压缩器把各段页数减一编码和段数合并，保留进位到最后一次加法。有效段的累计页数不超过 512，10 位足够。空槽由字节边界排除。随后将结果打包由可变位移改为首个非空段的独热选择和整段对齐。两处均在原寄存器边界内完成，未增加目录端口、段数、响应缓存或在途额度。

|64 项，每页 4 KiB|面积 µm²|DFF|组合单元含缓冲|Setup ns|Hold ns|TNS ns|
|---|---:|---:|---:|---:|---:|---:|
|原 8 段 stream|378632.380|32405|157657|−0.5004|0.0186|−180.7652|
|原 8 段 direct|394831.780|33565|167469|−0.5004|0.0186|−151.8860|
|新 8 段关|376152.994|32405|156805|+0.0228|0.0186|0|
|新 8 段开|391913.760|33565|167231|+0.0204|0.0186|0|
|新 4 段关|279651.652|24365|119189|+0.0602|0.0186|0|
|新 4 段开|295340.864|25525|129705|+0.0630|0.0186|0|

[逐版 STA、关键路径与网表计数](LTCM_COMMIT_STA_20261220.csv) 中 old 为改动前，new 为只解耦，tree 为平衡树，csa 为进位保存，lanes 为最终实现。8 段关的最慢路径为 present4 到响应队列，数据到达 0.9438 ns。开的最慢路径为 q_retire_index 到 used_entries，到达 0.9397 ns。相同 Yosys 0.23、ABC、Nangate45、OpenSTA 2.0.17，1 ns 理想时钟，BUF_X1 输入、5 fF 输出、零接口延迟，无多周期例外。统计最终调驱动和插缓冲后的 mapped.v。check_setup 所列 close_ready、unpin_ready 为常高，q_run_end_mask[0] 的 D 输入接零。结果仅限单角布线前估计，不含数据 SRAM、布线寄生与时钟偏斜，裕量较小。

## 测试证据

- 原 stream、direct 与新关、开分别逐字节比较事件文件，一致。两份 8 段映射网表经零延迟门级仿真，事件均与 RTL 一致。额外覆盖 4,096 次不等长分段访问、过期句柄、同槽并发和响应背压。
- [VCD 统计](LTCM_COMMIT_WAVE_20261220.csv) 分别核对 287 笔 Pin 的握手、五位有效链与响应写指针。波形覆盖主测试实例。其他独立背压场景由测试台断言校验。已修复先前波形未绑定 DUT、仅采低电平的问题。
- 新构建 SST 对 stream、direct 两种预设分别开关，各通过 5,803 事件，split 两组各通过 5,679 事件。每组逐一核对 4,802 个物理页的页号及归还周期。回放限自动消费响应的事件，SST pin 返回就绪周期，不等价于显式下游 ready 的逐拍仿真。

## TileMC v0.2 全图

[逐组数据](LTCM_COMMIT_PREFILL_20261220.csv) 使用同一冻结图、种子 11、1 层、无 Decode、16 Worker、4 Manager、64 项、8 段、统一 SRAM 准入和 QK 工作区保护。采用历史 direct 的系统策略背景，固定访问调度为 stream，单独切换提前提交。不是与历史 standard 策略的比较。配对检查输入哈希、manifest 除开关外所有字段、调度环境、网络配置、库和源文件哈希。TTFT 从准入到首 token 写回确认。以下时间均为 cycle。

|输入|关 TTFT|开 TTFT|开相对关|TU 利用率 关 → 开|张量逐位通过 / token|
|---|---:|---:|---:|---:|---:|
|S17|1,035,780|1,047,144|+1.10%|1.081% → 1.069%|305 / 44018|
|S512|3,100,616|3,018,800|−2.64%|8.990% → 9.233%|7,249 / 38477|
|S1024|5,799,232|5,601,473|−3.41%|9.856% → 10.204%|26,705 / 94533|

所有运行通过架构审核、KV 精确检查、计时闭合和 LTCM 排空。TU 利用率为各 TU 实际计算忙周期之和除以 1024 × TTFT，每对的计算忙周期相同。任务调度和驻留会随分配时间变化，逻辑 HBM 字节与单页 DMA 次数也随之改变。逐位核验针对有效张量，未要求驻留覆盖前的整片 HBM 镜像相同。

|输入|DMA 等待分配器忙，关 → 开|DMA 等待页，关 → 开|首批 LM 派发前变化|LM 首派发至末退休变化|尾部变化|
|---|---:|---:|---:|---:|---:|
|S17|2,683,414 → 1,113,580|0 → 0|−13,627|+25,040|−49|
|S512|5,641,447 → 2,380,949|2,171 → 1,660|−79,268|−2,461|−87|
|S1024|14,268,646 → 9,169,867|598,029 → 617,690|−187,008|−10,664|−87|

前两列是跨 Worker 累加的等待，可重叠。后三列为首 token 时间区间的互斥分解，开减关，相加等于 TTFT 变化。S17 最终变慢的位置在 LM Head 区间，仅凭这些计数无法指定是哪一处供数冲突。S1024 大部分收益发生在 LM 之前，页等待反而上升了 19,661 worker·cycles。每组只运行一个固定输入，不代表所有序列长度和模型的平均收益。

## 容量与拒绝复核

这里的 4 KiB、64 项、8 段来自 [v0.2 单层实验](PREFILL_V02_PIPELINE_20261218_ZH.md) 的固定对照。实验只改变提前提交，不能据此决定目录缩容或增加每对象段数。[72 项目录实验](LTCM_DIRECTORY_72_20261212_ZH.md) 采用 4 KiB、72 项、4 段及残差目录共享，七组形状目录拒绝均为零。两组工作负载和准入策略不同。

|输入|全部页拒绝 关 → 开|全部目录拒绝 关 → 开|全部分段拒绝 关 → 开|单 Worker 峰值目录项 关 → 开|
|---|---:|---:|---:|---:|
|S17|0 → 0|0 → 0|0 → 0|29 → 31|
|S512|2448 → 1926|0 → 2|0 → 0|58 → 60|
|S1024|598508 → 618170|0 → 4|0 → 0|60 → 61|

按 trace.csv.ltcm.csv 的 capacity_misses、directory_misses、segment_misses 汇总，包含重试。DMA 目录等待均为零。trace.csv.admission.csv 中 S512 两次目录拒绝均为 outputs/workspace，S1024 四次均为 outputs/dma。后者是输出申请受 DMA 预留余量约束。S1024 开启后另有 480 次非 DMA 页拒绝，来自 peer_window_c 8 次、ffn_joint 208 次、outputs 264 次。清账通过不代表无拒绝。

[此前的 FFN 压力实验](LTCM_FFN_PRESSURE_20261216_ZH.md) 通过限制 Gate/Up 驻留及保留 DMA 页余量，把特定两层 S1024 的 DMA 页拒绝降到零，仍有 7 次其他页拒绝。该策略未纳入本次开关对照。以消除拒绝为目标时应保留 72 项、4 段作为候选对照，并同时比较驻留与准入策略，不能仅按 TTFT 选择。

## 复现

从 LLM 根目录执行。原始目录为 [ltcm_decouple_20261220_144555](../experiment/results/ltcm_decouple_20261220_144555/)，保留 before、各版网表与报告、wave0/1、gate0/1、final 和 runs。冻结输入依赖 v02_pipeline_20261218_01/graphs，网络依据 projection_v02_baseline_verify_20261218/s1024 的 provenance 核验。复现请选择新目录。

```bash
set -eu
r=experiment/rtl/ltcm_manager
w=$(mktemp -d "$PWD/experiment/results/ltcm_compare_XXXXXX")
eda=/data/jjgong/.cache/ltcm-eda
v=/data/jjgong/.cache/gm-alignment-tools/verilator-4.038/usr
export PATH="$eda/usrroot/usr/bin:$v/bin:/local/sstcore/bin:$PATH"
export VERILATOR_ROOT="$v/share/verilator" HYBRID_BUILD_DIRECTORY="$w/build"
for b in 0 1; do
  export SINGLE_PAGE_COMMIT=$b
  MODE=stream bash "$r/map_timing.sh" 64 8 "$eda/Nangate45.lib" "$w/$b/synth/d64-s8-p4096"
  bash "$r/replay_ltcm_mode.sh" "$w/$b" 64 8 4096 stream
  bash "$r/check_mapped_72.sh" "$w/$b" "$eda/Nangate45.lib" stream 64 8
  python3 "$r/run_verilator.py" --mode stream --single-page-commit "$b" --geometry 64:8 --trace --out "$w/wave$b"
  for shape in s17 s512 s1024; do
    python3 experiment/static_prefill/ltcm_commit.py "$w/runs" "$shape" "$b"
  done
done
python3 "$r/measure_commit.py" "$w"/{0,1}/synth/d64-s8-p4096
python3 "$r/measure_commit.py" --vcd "$w"/wave*/d64-seg8/*.vcd
python3 experiment/static_prefill/compare_ltcm_commit.py "$w/runs" s17 s512 s1024
```
