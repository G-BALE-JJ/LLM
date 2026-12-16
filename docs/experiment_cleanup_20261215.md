# 2026-12-15 历史仿真结果归档

共 236 个目录，545 个原始文件，合计 291.09 GiB。仅处理北京时间 12 月 13 日前修改的单链接输出和日志。路径相对 experiment/results。

结果取自有效运行的 validation.json 和 performance.json，均记录为通过。首次尝试和中断目录的指标来自表中对应的重跑，不能用于证明原尝试通过。None 表示未记录。

复现时按实验报告和运行脚本选择对应配置，核对有效目录中的 manifest.json 及可用的 provenance.json、replay.json，在新目录重跑并对照下表。原始字节和日志已清理，未验证历史环境能否完整重建。

| 清理目录 | 有效运行 | 逐位一致张量/总数 | 首 token 周期数 | 请求结束周期 | 删除文件 |
|---|---|---:|---:|---:|---|
| ltcm_consumer_admission_20261210/s1024-consumer | 同目录 | 53401/53401 | 9290785 | 9290789 | output.bin, resident_observed.bin, sst.log |
| ltcm_consumer_admission_20261210/s1024-control | 同目录 | 53401/53401 | 9086017 | 9086021 | sst.log |
| ltcm_consumer_admission_20261210/s512-consumer | 同目录 | 14489/14489 | 4875962 | 4875966 | output.bin, resident_observed.bin, sst.log |
| ltcm_consumer_admission_20261210/s512-control | 同目录 | 14489/14489 | 4689167 | 4689171 | sst.log |
| ltcm_directory_pressure_20261210/s1024-baseline | 同目录 | 53401/53401 | 9118270 | 9118274 | sst.log |
| ltcm_directory_pressure_20261210/s1024-shared | 同目录 | 53401/53401 | 9042708 | 9042712 | sst.log |
| ltcm_directory_pressure_20261210/s512-baseline | 同目录 | 14489/14489 | 4669325 | 4669329 | sst.log |
| ltcm_directory_pressure_20261210/s512-shared | 同目录 | 14489/14489 | 4669325 | 4669329 | sst.log |
| ltcm_directory_trim_20261212/runs/s1024-d72 | 同目录 | 53401/53401 | 9148646 | 9148650 | output.bin, resident_observed.bin, sst.log |
| ltcm_directory_trim_20261212/runs/s1024-d96 | 同目录 | 53401/53401 | 9148646 | 9148650 | output.bin, resident_observed.bin, sst.log |
| ltcm_directory_trim_20261212/runs/s17-d72 | 同目录 | 601/601 | 1318861 | 1318865 | output.bin, resident_observed.bin, sst.log |
| ltcm_directory_trim_20261212/runs/s17-d96 | 同目录 | 601/601 | 1318861 | 1318865 | output.bin, resident_observed.bin, sst.log |
| ltcm_directory_trim_20261212/runs/s256-d72 | 同目录 | 4249/4249 | 2992577 | 2992581 | output.bin, resident_observed.bin, sst.log |
| ltcm_directory_trim_20261212/runs/s256-d96 | 同目录 | 4249/4249 | 2992577 | 2992581 | output.bin, resident_observed.bin, sst.log |
| ltcm_directory_trim_20261212/runs/s512-d72 | 同目录 | 14489/14489 | 4493726 | 4493730 | output.bin, resident_observed.bin, sst.log |
| ltcm_directory_trim_20261212/runs/s512-d96 | 同目录 | 14489/14489 | 4493726 | 4493730 | output.bin, resident_observed.bin, sst.log |
| ltcm_directory_trim_20261212/runs/s64-d72 | 同目录 | 601/601 | 1635892 | 1635896 | output.bin, resident_observed.bin, sst.log |
| ltcm_directory_trim_20261212/runs/s64-d96 | 同目录 | 601/601 | 1635892 | 1635896 | output.bin, resident_observed.bin, sst.log |
| ltcm_directory_trim_20261212/runs/s65-d72 | 同目录 | 1433/1433 | 2468747 | 2468751 | output.bin, resident_observed.bin, sst.log |
| ltcm_directory_trim_20261212/runs/s65-d96 | 同目录 | 1433/1433 | 2468747 | 2468751 | output.bin, resident_observed.bin, sst.log |
| ltcm_directory_trim_20261212/runs/s65-h1024-d72 | 同目录 | 745/745 | 1292189 | 1292193 | output.bin, resident_observed.bin, sst.log |
| ltcm_directory_trim_20261212/runs/s65-h1024-d96 | 同目录 | 745/745 | 1292189 | 1292193 | output.bin, resident_observed.bin, sst.log |
| ltcm_elastic_admission_20261210/s1024-control | 同目录 | 53401/53401 | 9086017 | 9086021 | sst.log |
| ltcm_elastic_admission_20261210/s1024-elastic | 同目录 | 53401/53401 | 9171334 | 9171338 | output.bin, resident_observed.bin, sst.log |
| ltcm_elastic_admission_20261210/s512-control | 同目录 | 14489/14489 | 4689167 | 4689171 | sst.log |
| ltcm_elastic_admission_20261210/s512-elastic | 同目录 | 14489/14489 | 4514295 | 4514299 | sst.log |
| ltcm_geometry_20261208/runs/s65-base | 同目录 | 1433/1433 | 2472703 | 2472707 | resident_observed.bin |
| ltcm_geometry_20261208/runs/s65-tail | 同目录 | 1433/1433 | 2472703 | 2472707 | resident_observed.bin |
| ltcm_geometry_20261212/runs/s1024-p1-d96 | 同目录 | 53401/53401 | 10045808 | 10045824 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s1024-p2-d96 | 同目录 | 53401/53401 | 9510034 | 9510042 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s1024-p4-d128 | 同目录 | 53401/53401 | 9073051 | 9073055 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s1024-p4-d64 | 同目录 | 53401/53401 | 9098755 | 9098759 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s1024-p4-d96 | 同目录 | 53401/53401 | 9073051 | 9073055 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s17-p1-d96 | 同目录 | 601/601 | 1469934 | 1469950 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s17-p2-d96 | 同目录 | 601/601 | 1373667 | 1373675 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s17-p4-d96 | 同目录 | 601/601 | 1349148 | 1349152 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s256-p1-d96 | 同目录 | 4249/4249 | 3208159 | 3208175 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s256-p1-d96.incomplete1 | ltcm_geometry_20261212/runs/s256-p1-d96 | 4249/4249 | 3208159 | 3208175 | hbm_out_node0.bin, hbm_out_node1.bin, hbm_out_node2.bin, hbm_out_node3.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s256-p2-d96 | 同目录 | 4249/4249 | 3063941 | 3063949 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s256-p2-d96.incomplete1 | ltcm_geometry_20261212/runs/s256-p2-d96 | 4249/4249 | 3063941 | 3063949 | hbm_out_node0.bin, hbm_out_node1.bin, hbm_out_node2.bin, hbm_out_node3.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s256-p4-d96 | 同目录 | 4249/4249 | 2969226 | 2969230 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s256-p4-d96.incomplete1 | ltcm_geometry_20261212/runs/s256-p4-d96 | 4249/4249 | 2969226 | 2969230 | hbm_out_node0.bin, hbm_out_node1.bin, hbm_out_node2.bin, hbm_out_node3.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s512-p1-d96 | 同目录 | 14489/14489 | 4949913 | 4949929 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s512-p2-d96 | 同目录 | 14489/14489 | 4621868 | 4621876 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s512-p4-d128 | 同目录 | 14489/14489 | 4472528 | 4472532 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s512-p4-d64 | 同目录 | 14489/14489 | 4494834 | 4494838 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s512-p4-d96 | 同目录 | 14489/14489 | 4472528 | 4472532 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s64-p1-d96 | 同目录 | 601/601 | 1696104 | 1696120 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s64-p2-d96 | 同目录 | 601/601 | 1666323 | 1666331 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s64-p4-d96 | 同目录 | 601/601 | 1573998 | 1574002 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s65-h1024-p1-d96 | 同目录 | 745/745 | 1326113 | 1326129 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s65-h1024-p2-d96 | 同目录 | 745/745 | 1289939 | 1289947 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s65-h1024-p4-d96 | 同目录 | 745/745 | 1310358 | 1310362 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s65-p1-d96 | 同目录 | 1433/1433 | 2587891 | 2587907 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s65-p2-d96 | 同目录 | 1433/1433 | 2536819 | 2536827 | output.bin, resident_observed.bin, sst.log |
| ltcm_geometry_20261212/runs/s65-p4-d96 | 同目录 | 1433/1433 | 2469911 | 2469915 | output.bin, resident_observed.bin, sst.log |
| ltcm_global_io_20261209/s1024-rtl-control | 同目录 | 53401/53401 | 9216198 | 9216202 | sst.log |
| ltcm_global_io_20261209/s1024-rtl-default | 同目录 | 53401/53401 | 9190031 | 9190035 | sst.log |
| ltcm_global_io_20261209/s1024-standard | 同目录 | 53401/53401 | 9118270 | 9118274 | sst.log |
| ltcm_global_io_20261209/s1024-standard-control | 同目录 | 53401/53401 | 9129660 | 9129664 | sst.log |
| ltcm_global_io_20261209/s512-rtl-control | 同目录 | 14489/14489 | 4667053 | 4667057 | sst.log |
| ltcm_global_io_20261209/s512-rtl-default | 同目录 | 14489/14489 | 4650542 | 4650546 | sst.log |
| ltcm_global_io_20261209/s512-standard | 同目录 | 14489/14489 | 4669325 | 4669329 | sst.log |
| ltcm_global_io_20261209/s512-standard-control | 同目录 | 14489/14489 | 4660832 | 4660836 | sst.log |
| ltcm_global_lookahead_20261209/s1024-control | 同目录 | 53401/53401 | 9118270 | 9118274 | sst.log |
| ltcm_global_lookahead_20261209/s1024-coordinated | 同目录 | 53401/53401 | 9147082 | 9147086 | sst.log |
| ltcm_global_lookahead_20261209/s1024-independent | 同目录 | 53401/53401 | 9147082 | 9147086 | sst.log |
| ltcm_global_lookahead_20261209/s512-control | 同目录 | 14489/14489 | 4669325 | 4669329 | sst.log |
| ltcm_global_lookahead_20261209/s512-coordinated | 同目录 | 14489/14489 | 4669595 | 4669599 | sst.log |
| ltcm_global_lookahead_20261209/s512-independent | 同目录 | 14489/14489 | 4669595 | 4669599 | sst.log |
| ltcm_joint_admission_20261210/s1024-commit | 同目录 | 53401/53401 | 9168505 | 9168509 | output.bin, resident_observed.bin, sst.log |
| ltcm_joint_admission_20261210/s1024-control | 同目录 | 53401/53401 | 9042708 | 9042712 | sst.log |
| ltcm_joint_admission_20261210/s512-commit | 同目录 | 14489/14489 | 4585018 | 4585022 | sst.log |
| ltcm_joint_admission_20261210/s512-control | 同目录 | 14489/14489 | 4669325 | 4669329 | sst.log |
| ltcm_joint_admission_20261210/s512-credit | 同目录 | 14489/14489 | 4585018 | 4585022 | sst.log |
| ltcm_kv_supply_20261209/s1024-control | 同目录 | 53401/53401 | 9216198 | 9216202 | sst.log |
| ltcm_kv_supply_20261209/s1024-diagnostic | 同目录 | 53401/53401 | 9216198 | 9216202 | sst.log |
| ltcm_kv_supply_20261209/s1024-parallel | 同目录 | 53401/53401 | 9241463 | 9241467 | output.bin, resident_observed.bin, sst.log |
| ltcm_kv_supply_20261209/s1024-reference | 同目录 | 53401/53401 | 9216198 | 9216202 | sst.log |
| ltcm_kv_supply_20261209/s512-control | 同目录 | 14489/14489 | 4667053 | 4667057 | sst.log |
| ltcm_kv_supply_20261209/s512-diagnostic | 同目录 | 14489/14489 | 4667053 | 4667057 | sst.log |
| ltcm_kv_supply_20261209/s512-parallel | 同目录 | 14489/14489 | 4860409 | 4860413 | output.bin, resident_observed.bin, sst.log |
| ltcm_kv_supply_20261209/s512-reference | 同目录 | 14489/14489 | 4667053 | 4667057 | sst.log |
| ltcm_lifetime_admission_20261210/s1024-control | 同目录 | 53401/53401 | 9086017 | 9086021 | sst.log |
| ltcm_lifetime_admission_20261210/s1024-lifetime | 同目录 | 53401/53401 | 9169395 | 9169399 | sst.log |
| ltcm_lifetime_admission_20261210/s512-control | 同目录 | 14489/14489 | 4689167 | 4689171 | sst.log |
| ltcm_lifetime_admission_20261210/s512-lifetime | 同目录 | 14489/14489 | 4514295 | 4514299 | sst.log |
| ltcm_prefill_combined_20261210/s1024-attention | 同目录 | 53401/53401 | 9168619 | 9168623 | output.bin, resident_observed.bin, sst.log |
| ltcm_prefill_combined_20261210/s1024-combined | 同目录 | 53401/53401 | 8939044 | 8939048 | output.bin, resident_observed.bin, sst.log |
| ltcm_prefill_combined_20261210/s1024-dma | 同目录 | 53401/53401 | 8887078 | 8887082 | output.bin, resident_observed.bin, sst.log |
| ltcm_prefill_combined_20261210/s1024-protected | 同目录 | 53401/53401 | 9137555 | 9137559 | sst.log |
| ltcm_prefill_combined_20261210/s1024-standard | 同目录 | 53401/53401 | 9086017 | 9086021 | sst.log |
| ltcm_prefill_combined_20261210/s512-attention | 同目录 | 14489/14489 | 4514295 | 4514299 | sst.log |
| ltcm_prefill_combined_20261210/s512-combined | 同目录 | 14489/14489 | 4427772 | 4427776 | sst.log |
| ltcm_prefill_combined_20261210/s512-dma | 同目录 | 14489/14489 | 4427772 | 4427776 | sst.log |
| ltcm_prefill_combined_20261210/s512-protected | 同目录 | 14489/14489 | 4514295 | 4514299 | sst.log |
| ltcm_prefill_combined_20261210/s512-standard | 同目录 | 14489/14489 | 4689167 | 4689171 | sst.log |
| ltcm_prefill_tile_scheduling_20261209/s1024-final-standard | 同目录 | 53401/53401 | 9118270 | 9118274 | sst.log |
| ltcm_prefill_tile_scheduling_20261209/s1024-reclaim-trigger | 同目录 | 53401/53401 | 9208758 | 9208762 | output.bin, resident_observed.bin, sst.log |
| ltcm_prefill_tile_scheduling_20261209/s1024-scheduled | 同目录 | 53401/53401 | 9171946 | 9171950 | output.bin, resident_observed.bin, sst.log |
| ltcm_prefill_tile_scheduling_20261209/s1024-standard | 同目录 | 53401/53401 | 9118270 | 9118274 | sst.log |
| ltcm_prefill_tile_scheduling_20261209/s512-final-standard | 同目录 | 14489/14489 | 4669325 | 4669329 | sst.log |
| ltcm_prefill_tile_scheduling_20261209/s512-reclaim-trigger | 同目录 | 14489/14489 | 4664348 | 4664352 | sst.log |
| ltcm_prefill_tile_scheduling_20261209/s512-scheduled | 同目录 | 14489/14489 | 4664348 | 4664352 | sst.log |
| ltcm_prefill_tile_scheduling_20261209/s512-standard | 同目录 | 14489/14489 | 4669325 | 4669329 | sst.log |
| ltcm_qk_progress_20261211/runs/s1024-combined | 同目录 | 53401/53401 | 9246266 | 9246270 | output.bin, resident_observed.bin, sst.log |
| ltcm_qk_progress_20261211/runs/s1024-combined-residual | 同目录 | 53401/53401 | 9101318 | 9101322 | output.bin, resident_observed.bin, sst.log |
| ltcm_qk_progress_20261211/runs/s1024-dma | 同目录 | 53401/53401 | 9202170 | 9202174 | output.bin, resident_observed.bin, sst.log |
| ltcm_qk_progress_20261211/runs/s1024-down | 同目录 | 53401/53401 | 9215425 | 9215429 | output.bin, resident_observed.bin, sst.log |
| ltcm_qk_progress_20261211/runs/s1024-qk | 同目录 | 53401/53401 | 9191789 | 9191793 | output.bin, resident_observed.bin, sst.log |
| ltcm_qk_progress_20261211/runs/s1024-qk-protected-residual | 同目录 | 53401/53401 | 9098755 | 9098759 | output.bin, resident_observed.bin, sst.log |
| ltcm_qk_progress_20261211/runs/s1024-qk-protected-residual-dma | 同目录 | 53401/53401 | 9092315 | 9092319 | output.bin, resident_observed.bin, sst.log |
| ltcm_qk_progress_20261211/runs/s1024-qk-residual | 同目录 | 53401/53401 | 9033060 | 9033064 | output.bin, resident_observed.bin, sst.log |
| ltcm_qk_progress_20261211/runs/s1024-residual | 同目录 | 53401/53401 | 9042708 | 9042712 | output.bin, resident_observed.bin, sst.log |
| ltcm_qk_progress_20261211/runs/s1024-standard | 同目录 | 53401/53401 | 9118270 | 9118274 | output.bin, resident_observed.bin, sst.log |
| ltcm_qk_progress_20261211/runs/s1024-unified | 同目录 | 53401/53401 | 9209478 | 9209482 | output.bin, resident_observed.bin, sst.log |
| ltcm_qk_progress_20261211/runs/s512-combined | 同目录 | 14489/14489 | 4544861 | 4544865 | output.bin, resident_observed.bin, sst.log |
| ltcm_qk_progress_20261211/runs/s512-combined-residual | 同目录 | 14489/14489 | 4544861 | 4544865 | output.bin, resident_observed.bin, sst.log |
| ltcm_qk_progress_20261211/runs/s512-dma | 同目录 | 14489/14489 | 4500704 | 4500708 | output.bin, resident_observed.bin, sst.log |
| ltcm_qk_progress_20261211/runs/s512-down | 同目录 | 14489/14489 | 4501630 | 4501634 | output.bin, resident_observed.bin, sst.log |
| ltcm_qk_progress_20261211/runs/s512-qk | 同目录 | 14489/14489 | 4494834 | 4494838 | output.bin, resident_observed.bin, sst.log |
| ltcm_qk_progress_20261211/runs/s512-qk-protected-residual | 同目录 | 14489/14489 | 4494834 | 4494838 | output.bin, resident_observed.bin, sst.log |
| ltcm_qk_progress_20261211/runs/s512-qk-protected-residual-dma | 同目录 | 14489/14489 | 4544861 | 4544865 | output.bin, resident_observed.bin, sst.log |
| ltcm_qk_progress_20261211/runs/s512-qk-residual | 同目录 | 14489/14489 | 4651217 | 4651221 | output.bin, resident_observed.bin, sst.log |
| ltcm_qk_progress_20261211/runs/s512-residual | 同目录 | 14489/14489 | 4669325 | 4669329 | output.bin, resident_observed.bin, sst.log |
| ltcm_qk_progress_20261211/runs/s512-standard | 同目录 | 14489/14489 | 4669325 | 4669329 | output.bin, resident_observed.bin, sst.log |
| ltcm_qk_progress_20261211/runs/s512-unified | 同目录 | 14489/14489 | 4501630 | 4501634 | output.bin, resident_observed.bin, sst.log |
| ltcm_qk_progress_20261211/runs/s65-combined | 同目录 | 1433/1433 | 2469911 | 2469915 | output.bin, resident_observed.bin, sst.log |
| ltcm_resident_io_20261209/s1024-coalesced | 同目录 | 53401/53401 | 9190031 | 9190035 | sst.log |
| ltcm_resident_io_20261209/s1024-control | 同目录 | 53401/53401 | 9216198 | 9216202 | sst.log |
| ltcm_resident_io_20261209/s512-coalesced | 同目录 | 14489/14489 | 4650542 | 4650546 | sst.log |
| ltcm_resident_io_20261209/s512-control | 同目录 | 14489/14489 | 4667053 | 4667057 | sst.log |
| ltcm_rtl_20261209/first-attempt/s1024-rtl4 | ltcm_rtl_20261209/runs/s1024-rtl4 | 53401/53401 | 9216198 | 9216202 | hbm_out_node0.bin, hbm_out_node1.bin, hbm_out_node2.bin, hbm_out_node3.bin, resident_observed.bin, sst.log |
| ltcm_rtl_20261209/first-attempt/s1024-rtl8 | ltcm_rtl_20261209/runs/s1024-rtl8 | 53401/53401 | 9216198 | 9216202 | hbm_out_node0.bin, hbm_out_node1.bin, hbm_out_node2.bin, hbm_out_node3.bin, resident_observed.bin, sst.log |
| ltcm_rtl_20261209/first-attempt/s512-rtl4 | ltcm_rtl_20261209/runs/s512-rtl4 | 14489/14489 | 4667053 | 4667057 | hbm_out_node0.bin, hbm_out_node1.bin, hbm_out_node2.bin, hbm_out_node3.bin, resident_observed.bin, sst.log |
| ltcm_rtl_20261209/first-attempt/s512-rtl8 | ltcm_rtl_20261209/runs/s512-rtl8 | 14489/14489 | 4667053 | 4667057 | hbm_out_node0.bin, hbm_out_node1.bin, hbm_out_node2.bin, hbm_out_node3.bin, resident_observed.bin, sst.log |
| ltcm_rtl_20261209/first-attempt/s65-rtl4 | ltcm_rtl_20261209/runs/s65-rtl4 | 1433/1433 | 2501694 | 2501698 | hbm_out_node0.bin, hbm_out_node1.bin, hbm_out_node2.bin, hbm_out_node3.bin, resident_observed.bin, sst.log |
| ltcm_rtl_20261209/first-attempt/s65-rtl8 | ltcm_rtl_20261209/runs/s65-rtl8 | 1433/1433 | 2501694 | 2501698 | hbm_out_node0.bin, hbm_out_node1.bin, hbm_out_node2.bin, hbm_out_node3.bin, resident_observed.bin, sst.log |
| ltcm_rtl_20261209/runs/s1024-control4 | 同目录 | 53401/53401 | 9102117 | 9102121 | sst.log |
| ltcm_rtl_20261209/runs/s1024-control8 | 同目录 | 53401/53401 | 9129660 | 9129664 | sst.log |
| ltcm_rtl_20261209/runs/s1024-rtl4 | 同目录 | 53401/53401 | 9216198 | 9216202 | sst.log |
| ltcm_rtl_20261209/runs/s1024-rtl8 | 同目录 | 53401/53401 | 9216198 | 9216202 | sst.log |
| ltcm_rtl_20261209/runs/s512-control4 | 同目录 | 14489/14489 | 4675085 | 4675089 | sst.log |
| ltcm_rtl_20261209/runs/s512-control8 | 同目录 | 14489/14489 | 4660832 | 4660836 | sst.log |
| ltcm_rtl_20261209/runs/s512-rtl4 | 同目录 | 14489/14489 | 4667053 | 4667057 | sst.log |
| ltcm_rtl_20261209/runs/s512-rtl8 | 同目录 | 14489/14489 | 4667053 | 4667057 | sst.log |
| ltcm_rtl_20261209/runs/s65-control4 | 同目录 | 1433/1433 | 2472703 | 2472707 | resident_observed.bin, sst.log |
| ltcm_rtl_20261209/runs/s65-control8 | 同目录 | 1433/1433 | 2472703 | 2472707 | resident_observed.bin, sst.log |
| ltcm_rtl_20261209/runs/s65-rtl4 | 同目录 | 1433/1433 | 2501694 | 2501698 | resident_observed.bin, sst.log |
| ltcm_rtl_20261209/runs/s65-rtl8 | 同目录 | 1433/1433 | 2501694 | 2501698 | resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s1024-d64-seg8 | 同目录 | 53401/53401 | 9155309 | 9155313 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s1024-d96-seg2 | 同目录 | 53401/53401 | 9271802 | 9271806 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s1024-d96-seg4 | 同目录 | 53401/53401 | 9148646 | 9148650 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s1024-d96-seg8 | 同目录 | 53401/53401 | 9148646 | 9148650 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s17-d64-seg8 | 同目录 | 601/601 | 1318861 | 1318865 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s17-d96-seg2 | 同目录 | 601/601 | 1318861 | 1318865 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s17-d96-seg4 | 同目录 | 601/601 | 1318861 | 1318865 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s17-d96-seg8 | 同目录 | 601/601 | 1318861 | 1318865 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s256-d64-seg8 | 同目录 | 4249/4249 | 2992577 | 2992581 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s256-d96-seg2 | 同目录 | 4249/4249 | 2992577 | 2992581 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s256-d96-seg4 | 同目录 | 4249/4249 | 2992577 | 2992581 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s256-d96-seg8 | 同目录 | 4249/4249 | 2992577 | 2992581 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s512-d64-seg8 | 同目录 | 14489/14489 | 4504566 | 4504570 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s512-d96-seg2 | 同目录 | 14489/14489 | 4481210 | 4481214 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s512-d96-seg4 | 同目录 | 14489/14489 | 4493726 | 4493730 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s512-d96-seg8 | 同目录 | 14489/14489 | 4493726 | 4493730 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s64-d64-seg8 | 同目录 | 601/601 | 1635892 | 1635896 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s64-d96-seg2 | 同目录 | 601/601 | 1635892 | 1635896 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s64-d96-seg4 | 同目录 | 601/601 | 1635892 | 1635896 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s64-d96-seg8 | 同目录 | 601/601 | 1635892 | 1635896 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s65-d64-seg8 | 同目录 | 1433/1433 | 2468747 | 2468751 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s65-d96-seg2 | 同目录 | 1433/1433 | 2468747 | 2468751 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s65-d96-seg4 | 同目录 | 1433/1433 | 2468747 | 2468751 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s65-d96-seg8 | 同目录 | 1433/1433 | 2468747 | 2468751 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s65-h1024-d64-seg8 | 同目录 | 745/745 | 1292189 | 1292193 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s65-h1024-d96-seg2 | 同目录 | 745/745 | 1292189 | 1292193 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s65-h1024-d96-seg4 | 同目录 | 745/745 | 1292189 | 1292193 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_geometry_20261212/runs/s65-h1024-d96-seg8 | 同目录 | 745/745 | 1292189 | 1292193 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_page_20261212/runs/s1024-p2 | 同目录 | 53401/53401 | 9131160 | 9131168 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_page_20261212/runs/s1024-p4 | 同目录 | 53401/53401 | 9148646 | 9148650 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_page_20261212/runs/s17-p2 | 同目录 | 601/601 | 1351060 | 1351068 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_page_20261212/runs/s17-p4 | 同目录 | 601/601 | 1318861 | 1318865 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_page_20261212/runs/s256-p2 | 同目录 | 4249/4249 | 2973821 | 2973829 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_page_20261212/runs/s256-p4 | 同目录 | 4249/4249 | 2992577 | 2992581 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_page_20261212/runs/s512-p2 | 同目录 | 14489/14489 | 4478357 | 4478365 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_page_20261212/runs/s512-p4 | 同目录 | 14489/14489 | 4493726 | 4493730 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_page_20261212/runs/s64-p2 | 同目录 | 601/601 | 1622151 | 1622159 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_page_20261212/runs/s64-p4 | 同目录 | 601/601 | 1635892 | 1635896 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_page_20261212/runs/s65-h1024-p2 | 同目录 | 745/745 | 1235222 | 1235230 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_page_20261212/runs/s65-h1024-p4 | 同目录 | 745/745 | 1292189 | 1292193 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_page_20261212/runs/s65-p2 | 同目录 | 1433/1433 | 2461872 | 2461880 | output.bin, resident_observed.bin, sst.log |
| ltcm_rtl_page_20261212/runs/s65-p4 | 同目录 | 1433/1433 | 2468747 | 2468751 | output.bin, resident_observed.bin, sst.log |
| ltcm_split_c_protection_20261210/s1024-control | 同目录 | 53401/53401 | 9086017 | 9086021 | sst.log |
| ltcm_split_c_protection_20261210/s1024-protected | 同目录 | 53401/53401 | 9169395 | 9169399 | sst.log |
| ltcm_split_c_protection_20261210/s1024-split | 同目录 | 53401/53401 | 9137555 | 9137559 | sst.log |
| ltcm_split_c_protection_20261210/s512-control | 同目录 | 14489/14489 | 4689167 | 4689171 | sst.log |
| ltcm_split_c_protection_20261210/s512-split | 同目录 | 14489/14489 | 4514295 | 4514299 | sst.log |
| ltcm_sram_admission_20261211/s1024-initial | 同目录 | 53401/53401 | 9118270 | 9118274 | output.bin, resident_observed.bin, sst.log |
| ltcm_sram_admission_20261211/s1024-unified | 同目录 | 53401/53401 | 9209478 | 9209482 | output.bin, resident_observed.bin, sst.log |
| ltcm_sram_admission_20261211/s512-control | 同目录 | 14489/14489 | 4669325 | 4669329 | output.bin, resident_observed.bin, sst.log |
| ltcm_sram_admission_20261211/s512-initial | 同目录 | 14489/14489 | 4669325 | 4669329 | output.bin, resident_observed.bin, sst.log |
| ltcm_sram_admission_20261211/s512-unified | 同目录 | 14489/14489 | 4501630 | 4501634 | output.bin, resident_observed.bin, sst.log |
| ltcm_sram_admission_20261211/s65-final | 同目录 | 1433/1433 | 2477118 | 2477122 | output.bin, resident_observed.bin, sst.log |
| ltcm_sram_admission_20261211/s65-smoke | 同目录 | 1433/1433 | 2477118 | 2477122 | output.bin, resident_observed.bin, sst.log |
| ltcm_v_source_20261209/s1024-control | 同目录 | 53401/53401 | 9216198 | 9216202 | sst.log |
| ltcm_v_source_20261209/s1024-packed | 同目录 | 53401/53401 | 9190031 | 9190035 | sst.log |
| ltcm_v_source_20261209/s1024-reference | 同目录 | 53401/53401 | 9216198 | 9216202 | sst.log |
| ltcm_v_source_20261209/s512-control | 同目录 | 14489/14489 | 4667053 | 4667057 | sst.log |
| ltcm_v_source_20261209/s512-packed | 同目录 | 14489/14489 | 4650542 | 4650546 | sst.log |
| ltcm_v_source_20261209/s512-reference | 同目录 | 14489/14489 | 4667053 | 4667057 | sst.log |
| prefill_baseline_20261207/cleanup/mixed-s2 | 同目录 | 1148/1148 | 1128656 | 2194382 | resident_observed.bin, sst.log |
| prefill_baseline_20261207/cleanup/runs/s1024 | 同目录 | 53401/53401 | 9129660 | 9129664 | sst.log |
| prefill_baseline_20261207/cleanup/runs/s512 | 同目录 | 14489/14489 | 4660832 | 4660836 | sst.log |
| prefill_baseline_20261207/cleanup/runs/s65 | 同目录 | 1433/1433 | 2472703 | 2472707 | resident_observed.bin, sst.log |
| prefill_baseline_20261207/mixed-s2 | 同目录 | 1148/1148 | 1128656 | 2194382 | resident_observed.bin, sst.log |
| prefill_baseline_20261207/runs/s1024 | 同目录 | 53401/53401 | 9129660 | 9129664 | sst.log |
| prefill_baseline_20261207/runs/s512 | 同目录 | 14489/14489 | 4660832 | 4660836 | sst.log |
| prefill_baseline_20261207/runs/s65 | 同目录 | 1433/1433 | 2472703 | 2472707 | resident_observed.bin, sst.log |
| prefill_dma_pool_20261207/runs/s1024-baseline | 同目录 | 53401/53401 | 9070233 | 9070237 | sst.log |
| prefill_dma_pool_20261207/runs/s1024-pool | 同目录 | 53401/53401 | 9074050 | 9074054 | output.bin, resident_observed.bin, sst.log |
| prefill_dma_pool_20261207/runs/s512-baseline | 同目录 | 14489/14489 | 4661216 | 4661220 | sst.log |
| prefill_dma_pool_20261207/runs/s512-pool | 同目录 | 14489/14489 | 4684833 | 4684837 | output.bin, resident_observed.bin, sst.log |
| prefill_down_read_c_20261206/runs/s1024-b-order | 同目录 | 53401/53401 | 9196565 | 9196569 | output.bin, resident_observed.bin |
| prefill_down_read_c_20261206/runs/s1024-private-c | 同目录 | 53401/53401 | 9210561 | 9210565 | output.bin, resident_observed.bin |
| prefill_down_read_c_20261206/runs/s512-b-order | 同目录 | 14489/14489 | 4679413 | 4679417 | output.bin, resident_observed.bin |
| prefill_down_read_c_20261206/runs/s512-private-c | 同目录 | 14489/14489 | 4666545 | 4666549 | output.bin, resident_observed.bin |
| prefill_memory_policy_20261206/runs/s1024-reuse | 同目录 | 53401/53401 | 9243448 | 9243452 | output.bin, resident_observed.bin |
| prefill_memory_policy_20261206/runs/s1024-reuse-reclaim | 同目录 | 53401/53401 | 9249649 | 9249653 | output.bin, resident_observed.bin |
| prefill_memory_policy_20261206/runs/s65-control | 同目录 | 1433/1433 | 2542724 | 2542728 | output.bin, resident_observed.bin |
| prefill_memory_policy_20261206/runs/s65-default | 同目录 | 1433/1433 | 2472703 | 2472707 | resident_observed.bin |
| prefill_memory_policy_20261206/runs/s65-reuse-reclaim | 同目录 | 1433/1433 | 2451104 | 2451108 | output.bin, resident_observed.bin |
| prefill_memory_policy_20261206/runs/s65-reuse-reclaim-kv | 同目录 | 1433/1433 | 2472703 | 2472707 | resident_observed.bin |
| prefill_resident_tiles_20261207/runs/s1024-baseline | 同目录 | 53401/53401 | 9129660 | 9129664 | sst.log |
| prefill_resident_tiles_20261207/runs/s1024-grouped | 同目录 | 53401/53401 | 9070233 | 9070237 | sst.log |
| prefill_resident_tiles_20261207/runs/s512-baseline | 同目录 | 14489/14489 | 4660832 | 4660836 | sst.log |
| prefill_resident_tiles_20261207/runs/s512-grouped | 同目录 | 14489/14489 | 4661216 | 4661220 | sst.log |
