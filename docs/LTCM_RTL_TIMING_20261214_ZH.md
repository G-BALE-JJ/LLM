# LTCM manager 的 1 GHz 检查与周期代价

主配置沿用 [72 项目录选型](LTCM_DIRECTORY_72_20261212_ZH.md)，每 worker 2 MiB，4 KiB 页，每对象上限 4 段。新版要同时打开 `PIPELINE=1` 并使用[配套映射脚本](../experiment/rtl/ltcm_manager/map_timing.sh)。该配置在 Nangate45 typical 布线前通过 1 GHz，最差建立裕量仅 **+8.7 ps**。保留原接口时序作为默认对照，未将新版套用到旧 Prefill 成绩。

## 历史结论

12 月 9 日的 [RTL 校准](LTCM_RTL_CALIBRATION_ZH.md) 测了操作周期和通用门级深度，不能由此判定物理频率。12 月 12 日的[目录和分段扫描](LTCM_RTL_GEOMETRY_20261212_ZH.md)、[页大小对照](LTCM_RTL_PAGE_20261212_ZH.md)以及目录裁剪均已做 1 GHz STA。用 OpenSTA 对 11 份存档映射网表重放各自约束，建立裕量与归档逐项相同，全部违例。相同参数下，早期几何扫描和后来页大小实验的 RTL 哈希不同，96 项 4 段 4 KiB 的两次结果需分别保留。后来目录裁剪复用了同版 96 项对照。详见[复查记录](../experiment/results/ltcm_timing_20261214/audit.csv)。

|目录项|段上限|页 KiB|历史建立裕量 ns|新版建立裕量 ns|新版面积 µm²/worker|
|---:|---:|---:|---:|---:|---:|
|64|2|4|−3.4499|+0.1035|228819|
|64|4|4|−3.5775|+0.0937|271944|
|64|8|4|−3.6812|+0.0803|357850|
|72|4|4|−3.4794|+0.0087|335958|
|80|4|4|−3.4994|+0.0809|349877|
|96|2|4|−3.5012|+0.0672|316664|
|96|4|4|−3.7467 / −3.5435|+0.0672|377631|
|96|8|4|−3.6054|+0.0601|499371|
|96|4|2|−3.8895|+0.0777|440126|

## 如何得到 1 GHz

[RTL](../experiment/rtl/ltcm_manager/ltcm_manager.sv) 将空闲段起点与终点并行编码。第一个符合条件的空闲页确定起点，前一页属于可选空闲范围的第一个占用页确定终点。两者都用分层优先编码，长度比较并行执行，等长保留先出现的段。目录选择、代号校验、回收段读取、翻译缓存命中及区间截取分别加寄存器。输入只在接纳沿取样，内部状态在第 8 个沿统一更新。中间级在等待期间可重算，每条寄存器路径均按 1 ns 检查。

|72 项对照|原映射流程 WNS ns|新映射流程 WNS ns|
|---|---:|---:|
|改动前 RTL|−3.4794|−3.5803|
|分阶段 RTL|−0.1784|+0.0087|

新流程将 Yosys 粗综合后的存储映射及技术映射分步执行，ABC 使用 &nf、缓冲和驱动调整，内部映射目标 700 ps。相同新流程下，面积 316279 → 335958 µm²，增加 6.22%。相对历史原流程 264062 µm² 增加 27.23%，包含映射方法的差异。最紧路径从扩展句柄槽号到目录代号读出寄存器。见[汇总](../experiment/results/ltcm_timing_20261214/timing.csv)和[主配置原始报告](../experiment/results/ltcm_timing_20261214/synth/d72-s4-p4096/timing.log)。

Yosys 0.23、ABC、OpenSTA 2.0.17，理想时钟，输入由 BUF_X1 驱动，输出负载 5 fF，接口延迟为零，功能态 rst_n=1。未设置假路径或多周期例外。9 组建立 TNS 均为零，最差保持裕量均为 +31.5 ps。逐份核对 check_setup 唯一未约束端点，均是 q_run_end_mask[0] 的 D 端，直接接常数 0。页 0 无前驱，不能作为区间右侧的占用页。控制器包含触发器实现的元数据，外置数据 SRAM、时钟树、布线寄生、多工艺角和系统接口预算均不在本结论中。

## 操作周期与接入要求

以下数字由 Verilator 4.038 测得，延迟从 valid 与 ready 同时有效的采样沿计到响应可见。II 从本次接纳计到下次接纳，假设响应及时消费、无回收阻塞。

|操作|原版 cycles|新版 cycles|
|---|---:|---:|
|单页或连续两页分配|7|63|
|连续单页分配最小 II|8|64|
|前方 8 个单页空洞时申请两页|15|127|
|首段命中或未命中翻译|1|15|
|跨两段翻译样例|3|31|
|连续回收的每页间隔|1|8|

分阶段版每 8 cycles 接纳一组并发输入，单份状态，下一组要等待本组写回。原本耗时 L cycles 的操作在没有额外阻塞时耗时 8×(L+1)−1 cycles。close 与 unpin 均须遵循 ready，新增 unpin_ready，不能无条件发单拍完成通知。grant 与 translation 的 valid 在反压下保持到接收。这里存在明确的吞吐损失，同频下不能沿用原版每页 1 cycle 的回收能力。

72 项主配置另用 Liberty 单元功能模型展开映射网表，拆分向量别名后通过结构检查。映射时 ABC 对未驱动的内部网络补零，使用相同测试台进行[零延时门级仿真](../experiment/results/ltcm_timing_20261214/net/test.log)，5695 个事件与 RTL 逐字节一致。该检查覆盖测试激励，未作穷举形式等价证明。

8 组配置使用同一测试台重跑改动前 RTL 和新版。按上述采样和写回沿转换时间戳后，状态码、句柄、物理区间和页归还等 49503 个事件一致。SST 的 rtl_timing=1、rtl_pipeline=1 重放全部通过，另核对 42115 次归还的周期和页号。80 项仅做 STA。[逐组记录](../experiment/results/ltcm_timing_20261214/replay.csv)和 [42 项 Python 回归](../experiment/results/ltcm_timing_20261214/python-tests.log)。

SST 的分阶段选项用于按接纳沿驱动的控制器重放。同步 API 仍提前返回分配失败，close/unpin 要由调用方按接纳沿发出。标准 Prefill 的完成通知未接入该反压协议，未重跑或推算新版全图 TTFT。此前全图结果保留为原操作周期下的架构对照。

## 本机复现

从 LLM 根目录执行，输出到新的目录。使用 REFERENCE_MAP=1 可单独复查分阶段 RTL 在历史映射流程的结果。

```bash
cd experiment/rtl/ltcm_manager
eda=/data/jjgong/.cache/ltcm-eda
v=/data/jjgong/.cache/gm-alignment-tools/verilator-4.038/usr
export PATH="$eda/usrroot/usr/bin:$v/bin:$PATH" VERILATOR_ROOT="$v/share/verilator"
out=$(mktemp -d)
PIPELINE=1 bash map_timing.sh 72 4 "$eda/Nangate45.lib" "$out/synth/d72-s4-p4096"
bash replay_pipeline.sh "$out" 72 4 4096
bash check_mapped_72.sh "$out" "$eda/Nangate45.lib"
```
