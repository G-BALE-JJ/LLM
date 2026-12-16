# 带日期一级目录清理提案

用户已确认删除清单所列 5 个一级目录。范围为下表列出的 5 个 LLM/experiment/results 直属实验目录及其全部内容，共 1328 个文件，按硬链接去重约 1.12 GiB。文件计数 {'.log': 8, '.json': 343, '.csv': 588, '.bin': 384, '.txt': 5}。[清单](manifest.csv) · [保留的配置、性能与验证](configs.json)

五组均为历史数据流对照，未发现保留的实验脚本直接依赖这些目录名。program.bin、golden.bin 均有目录外硬链接。清理将丢失原始任务轨迹、节点事件、调度与驻留计划等，历史报告中的原始文件链接将失效。结果见上方配置归档及 docs 下的 LTCM_KV_SUPPLY_EVALUATION_ZH、LTCM_PREFILL_COORDINATED_LOOKAHEAD_ZH、LTCM_PREFILL_TILE_SCHEDULING_ZH。复现可从 experiment/run.py 的 run_prepared 和 experiment/dataflow_plan.py 重新生成计划，核对归档源码哈希及环境。原版本与输入路径需自行核对，周期可能不同。

|目录及用例|首 token cycles|逐位张量|
|---|---:|---:|
|ltcm_global_io_20261209/s1024-rtl-control|9216198|53401|
|ltcm_global_io_20261209/s1024-rtl-default|9190031|53401|
|ltcm_global_io_20261209/s1024-standard|9118270|53401|
|ltcm_global_io_20261209/s1024-standard-control|9129660|53401|
|ltcm_global_io_20261209/s512-rtl-control|4667053|14489|
|ltcm_global_io_20261209/s512-rtl-default|4650542|14489|
|ltcm_global_io_20261209/s512-standard|4669325|14489|
|ltcm_global_io_20261209/s512-standard-control|4660832|14489|
|ltcm_global_lookahead_20261209/s1024-control|9118270|53401|
|ltcm_global_lookahead_20261209/s1024-coordinated|9147082|53401|
|ltcm_global_lookahead_20261209/s1024-independent|9147082|53401|
|ltcm_global_lookahead_20261209/s512-control|4669325|14489|
|ltcm_global_lookahead_20261209/s512-coordinated|4669595|14489|
|ltcm_global_lookahead_20261209/s512-independent|4669595|14489|
|ltcm_prefill_tile_scheduling_20261209/s1024-final-standard|9118270|53401|
|ltcm_prefill_tile_scheduling_20261209/s1024-reclaim-trigger|9208758|53401|
|ltcm_prefill_tile_scheduling_20261209/s1024-scheduled|9171946|53401|
|ltcm_prefill_tile_scheduling_20261209/s1024-standard|9118270|53401|
|ltcm_prefill_tile_scheduling_20261209/s512-final-standard|4669325|14489|
|ltcm_prefill_tile_scheduling_20261209/s512-reclaim-trigger|4664348|14489|
|ltcm_prefill_tile_scheduling_20261209/s512-scheduled|4664348|14489|
|ltcm_prefill_tile_scheduling_20261209/s512-standard|4669325|14489|
|ltcm_resident_io_20261209/s1024-coalesced|9190031|53401|
|ltcm_resident_io_20261209/s1024-control|9216198|53401|
|ltcm_resident_io_20261209/s512-coalesced|4650542|14489|
|ltcm_resident_io_20261209/s512-control|4667053|14489|
|ltcm_v_source_20261209/s1024-control|9216198|53401|
|ltcm_v_source_20261209/s1024-packed|9190031|53401|
|ltcm_v_source_20261209/s1024-reference|9216198|53401|
|ltcm_v_source_20261209/s512-control|4667053|14489|
|ltcm_v_source_20261209/s512-packed|4650542|14489|
|ltcm_v_source_20261209/s512-reference|4667053|14489|

## 执行核验

已删除 5 个一级目录、32 个下级目录及 1328 个文件。删除前后路径差集与清单完全一致。分区可用空间从 556.423 GiB 增至 557.546 GiB，净增加 1.123 GiB。
