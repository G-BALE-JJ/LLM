# 中断目录清理记录

用户已确认本批清单。路径相对 LLM。共 14 个子目录，383 个文件，按硬链接去重预计释放 20.53 GiB。[逐文件清单](manifest.csv)

对应复跑均通过验证。逐组核对了配置、program.bin、golden.bin 和 schedule.bin。保留完整复跑目录、验证记录、构建信息及父目录脚本。删除将失去首次中断时的部分轨迹、日志、初始化镜像和原构建记录，无法重建当时中断状态。复现实验请用保留目录下 manifest.json、provenance.json 及任务输入，按对应版本以 experiment/run.py 的 run_prepared 在新目录运行。历史版本和当前源码可能不同。

|删除目录|保留复跑|文件数|复跑逐位张量|TTFT cycles|
|---|---|---:|---:|---:|
|experiment/results/ltcm_geometry_20261212/runs/s256-p1-d96.incomplete1|experiment/results/ltcm_geometry_20261212/runs/s256-p1-d96|35|4249|3208159|
|experiment/results/ltcm_geometry_20261212/runs/s256-p2-d96.incomplete1|experiment/results/ltcm_geometry_20261212/runs/s256-p2-d96|35|4249|3063941|
|experiment/results/ltcm_geometry_20261212/runs/s256-p4-d96.incomplete1|experiment/results/ltcm_geometry_20261212/runs/s256-p4-d96|35|4249|2969226|
|experiment/results/ltcm_rtl_20261209/first-attempt/s1024-rtl4|experiment/results/ltcm_rtl_20261209/runs/s1024-rtl4|27|53401|9216198|
|experiment/results/ltcm_rtl_20261209/first-attempt/s1024-rtl8|experiment/results/ltcm_rtl_20261209/runs/s1024-rtl8|27|53401|9216198|
|experiment/results/ltcm_rtl_20261209/first-attempt/s512-rtl4|experiment/results/ltcm_rtl_20261209/runs/s512-rtl4|27|14489|4667053|
|experiment/results/ltcm_rtl_20261209/first-attempt/s512-rtl8|experiment/results/ltcm_rtl_20261209/runs/s512-rtl8|27|14489|4667053|
|experiment/results/ltcm_rtl_20261209/first-attempt/s65-rtl4|experiment/results/ltcm_rtl_20261209/runs/s65-rtl4|27|1433|2501694|
|experiment/results/ltcm_rtl_20261209/first-attempt/s65-rtl8|experiment/results/ltcm_rtl_20261209/runs/s65-rtl8|27|1433|2501694|
|experiment/results/ltcm_single_20261214/interrupted/s1024-direct|experiment/results/ltcm_single_20261214/runs/s1024-direct|26|53401|9926012|
|experiment/results/ltcm_single_20261214/interrupted/s1024-legacy|experiment/results/ltcm_single_20261214/runs/s1024-legacy|26|53401|9148646|
|experiment/results/ltcm_single_20261214/interrupted/s1024-stream|experiment/results/ltcm_single_20261214/runs/s1024-stream|26|53401|10307229|
|experiment/results/persistent_prefill_20261215/mpi_init_failure/s256-all|experiment/results/persistent_prefill_20261215/runs/s256-all|19|4249|3123955|
|experiment/results/persistent_prefill_20261215/mpi_init_failure/s65-h1024-all|experiment/results/persistent_prefill_20261215/runs/s65-h1024-all|19|745|1271425|

## 执行核验

已删除 14 个中断目录、383 个文件，删除范围与清单完全一致。14 份成功复跑的输入、计划、配置及结果均已核对。分区可用空间从 557.55 GiB 增至 578.07 GiB，净释放 20.53 GiB。
