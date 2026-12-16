# FFN 清理前归档 · 2026-12-16

用户已确认清单全部 521 个路径。范围限定在 LLM/experiment/results 下 ffn_pressure_20261216 与 ffn_early_20261216（含 replay）。[逐文件拟删除清单](manifest.csv)以 LLM 为根，记录路径、设备、inode、链接数、长度、块数和修改时间。521 个路径，按硬链接去重预计释放 512.33 GiB。包括 7 个中断现场及其成功复跑。中断目录的名称与 replay 下同名结果对应。

## 结果与证据

[完整指标](results.csv)以目录区分两轮同名实验。41 个有效运行的 TTFT 与逐位张量数量已对照 validation.json，KV 和架构审计通过。TTFT 从请求开始到首 token 写回及管理器确认。详细配置、剩余问题、消融见[页压力报告](../LTCM_FFN_PRESSURE_20261216_ZH.md)和[窗口实验报告](../LTCM_FFN_EARLY_20261216_ZH.md)。

|目录（相对 experiment/results）|TTFT cycles|DMA 页拒绝|逐位张量数|
|---|---:|---:|---:|
|ffn_pressure_20261216/s1024-base|9926012|1037635|53401|
|ffn_pressure_20261216/s1024-both|9798752|0|53401|
|ffn_pressure_20261216/s1024-cap|9895440|678283|53401|
|ffn_pressure_20261216/s1024-window|9885759|395802|53401|
|ffn_pressure_20261216/s17-base|1342548|0|601|
|ffn_pressure_20261216/s17-window|1342548|0|601|
|ffn_pressure_20261216/s256-base|3185728|0|4249|
|ffn_pressure_20261216/s256-window|3185728|0|4249|
|ffn_pressure_20261216/s512-base|4823057|1664|14489|
|ffn_pressure_20261216/s512-window|4823057|1664|14489|
|ffn_pressure_20261216/s64-base|1670977|0|601|
|ffn_pressure_20261216/s64-window|1670977|0|601|
|ffn_pressure_20261216/s65-base|2559725|0|1433|
|ffn_pressure_20261216/s65-h1024-base|1365255|0|745|
|ffn_pressure_20261216/s65-h1024-window|1365255|0|745|
|ffn_pressure_20261216/s65-window|2559725|0|1433|
|ffn_early_20261216/replay/s1024-late9|9928908|397389|53401|
|ffn_early_20261216/replay/s1024-nineweight|9509299|0|53401|
|ffn_early_20261216/replay/s1024-packedbase|9680300|878309|53401|
|ffn_early_20261216/replay/s1024-packednineweight|9258021|0|53401|
|ffn_early_20261216/replay/s1024-packedprevious|9683772|0|53401|
|ffn_early_20261216/replay/s1024-prevweight|9585260|0|53401|
|ffn_early_20261216/replay/s1024-weight|9552735|419118|53401|
|ffn_early_20261216/s1024-base|9926012|1037635|53401|
|ffn_early_20261216/s1024-early|9814792|307686|53401|
|ffn_early_20261216/s1024-nine|9794533|50|53401|
|ffn_early_20261216/s1024-previous|9798752|0|53401|
|ffn_early_20261216/s1024-seven|9869859|0|53401|
|ffn_early_20261216/s1024-window|9885759|395802|53401|
|ffn_early_20261216/s17-base|1342548|0|601|
|ffn_early_20261216/s17-early|1342548|0|601|
|ffn_early_20261216/s256-base|3185728|0|4249|
|ffn_early_20261216/s256-early|3185728|0|4249|
|ffn_early_20261216/s512-base|4823057|1664|14489|
|ffn_early_20261216/s512-early|4823057|1664|14489|
|ffn_early_20261216/s64-base|1670977|0|601|
|ffn_early_20261216/s64-early|1670977|0|601|
|ffn_early_20261216/s65-base|2559725|0|1433|
|ffn_early_20261216/s65-early|2559725|0|1433|
|ffn_early_20261216/s65-h1024-base|1365255|0|745|
|ffn_early_20261216/s65-h1024-early|1365255|0|745|

## 复现与影响

保留每组 program.bin、golden.bin、任务计划、manifest.json、provenance.json、性能和验证 JSON、CSV 轨迹、构建库、源码与脚本。S1024 为 H2048、FFN8192、2 层、16 Workers、4 KiB 页、72 项、4 段、direct。9,258,021 cycles 为软件控制成本待校准的实验候选。正式对照 9,926,012 cycles。

清单覆盖 384 个 HBM 节点初始化与输出镜像、41 个 output.bin、48 个 resident_observed.bin 和 48 个 sst.log。执行后无法直接重验数值、重新解析原始 SST 日志或从中断输入镜像恢复。原 ffn_audit.py 依赖节点镜像，pressure_report.py 依赖 sst.log。需重新跑相应用例以获得这些文件。保留的 CSV 支持生命周期和阶段分析。

在 LLM 根目录使用本机 SST、MPI、Merlin 和 Ramulator2 环境，使用新目录。以下示例重跑最快候选。先核对归档的库及源码哈希、原输入和可用磁盘。若有源码或环境差异，可能出现周期差异。

```bash
PYTHONPATH=experiment/persistent_prefill python3 - <<'PY'
import early_window as campaign
from pathlib import Path
from tempfile import mkdtemp
campaign.OUT=Path(mkdtemp(dir="experiment/results")).resolve()
print(campaign.OUT)
campaign.execute("s1024","packednineweight")
PY
```

压力实验对应将 early_window 换成 ffn_pressure，将 execute 换成 one，按目录名最后一个连字符分隔形状与模式。仍须用新目录。运行器从 program.bin 重新生成节点输入。旧 resume_early.py 依赖中断目录的初始化镜像，清理后采用上述从头重跑方式。请勿直接覆盖原有归档。

## 执行核验

已按确认清单删除 521 个路径。两目录内文件从 2440 个降至 1919 个，前后差集与清单完全一致。分区可用空间从 44.50 GiB 增至 556.83 GiB，净增加 512.33 GiB。
