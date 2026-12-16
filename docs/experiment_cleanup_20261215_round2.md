# 第二轮实验清理记录

共 287 个目录、703 个文件路径，硬链接去重后 259.80 GiB。路径相对 experiment/results。指标取自有效运行的 validation.json 和 performance.json，验证均通过。中断实验列出同名重跑结果。None 表示无记录。复现时参考原实验脚本及对应配置重新运行，原始输出和日志不再保留。

|目录|有效运行|逐位一致张量/总数|首 token 周期数|请求结束周期|删除文件|
|---|---|---|---|---|---|
|ltcm_consumer_admission_20261210/s1024-control|同目录|53401/53401|9086017|9086021|output.bin, resident_observed.bin|
|ltcm_consumer_admission_20261210/s512-control|同目录|14489/14489|4689167|4689171|output.bin, resident_observed.bin|
|ltcm_directory_pressure_20261210/s1024-baseline|同目录|53401/53401|9118270|9118274|output.bin, resident_observed.bin|
|ltcm_directory_pressure_20261210/s1024-shared|同目录|53401/53401|9042708|9042712|output.bin, resident_observed.bin|
|ltcm_directory_pressure_20261210/s512-baseline|同目录|14489/14489|4669325|4669329|output.bin, resident_observed.bin|
|ltcm_directory_pressure_20261210/s512-shared|同目录|14489/14489|4669325|4669329|output.bin, resident_observed.bin|
|ltcm_elastic_admission_20261210/s1024-control|同目录|53401/53401|9086017|9086021|output.bin, resident_observed.bin|
|ltcm_elastic_admission_20261210/s512-control|同目录|14489/14489|4689167|4689171|output.bin, resident_observed.bin|
|ltcm_elastic_admission_20261210/s512-elastic|同目录|14489/14489|4514295|4514299|output.bin, resident_observed.bin|
|ltcm_geometry_20261208/runs/s1024-base|同目录|53401/53401|9129660|9129664|output.bin, resident_observed.bin, sst.log.zst|
|ltcm_geometry_20261208/runs/s1024-dir128|同目录|53401/53401|9076271|9076275|output.bin, resident_observed.bin, sst.log.zst|
|ltcm_geometry_20261208/runs/s1024-dir48|同目录|53401/53401|9764596|9764600|output.bin.zst, resident_observed.bin.zst, sst.log.zst|
|ltcm_geometry_20261208/runs/s1024-dir96|同目录|53401/53401|9076271|9076275|output.bin, resident_observed.bin, sst.log.zst|
|ltcm_geometry_20261208/runs/s1024-dir96-seg2|同目录|53401/53401|9101576|9101580|output.bin.zst, resident_observed.bin.zst, sst.log.zst|
|ltcm_geometry_20261208/runs/s1024-dir96-seg4|同目录|53401/53401|9035187|9035191|output.bin, resident_observed.bin.zst, sst.log.zst|
|ltcm_geometry_20261208/runs/s1024-page1|同目录|53401/53401|10165805|10165821|output.bin.zst, resident_observed.bin.zst, sst.log.zst|
|ltcm_geometry_20261208/runs/s1024-page2|同目录|53401/53401|9598862|9598870|output.bin.zst, resident_observed.bin.zst, sst.log.zst|
|ltcm_geometry_20261208/runs/s1024-page2-dir96-seg4|同目录|53401/53401|9530377|9530385|output.bin.zst, resident_observed.bin.zst, sst.log.zst|
|ltcm_geometry_20261208/runs/s1024-seg2|同目录|53401/53401|9187210|9187214|output.bin.zst, resident_observed.bin.zst, sst.log.zst|
|ltcm_geometry_20261208/runs/s1024-seg4|同目录|53401/53401|9102117|9102121|output.bin, resident_observed.bin, sst.log.zst|
|ltcm_geometry_20261208/runs/s1024-tail|同目录|53401/53401|9129660|9129664|output.bin, resident_observed.bin, sst.log.zst|
|ltcm_geometry_20261208/runs/s512-base|同目录|14489/14489|4660832|4660836|output.bin, resident_observed.bin, sst.log.zst|
|ltcm_geometry_20261208/runs/s512-dir128|同目录|14489/14489|4674422|4674426|output.bin, resident_observed.bin, sst.log.zst|
|ltcm_geometry_20261208/runs/s512-dir48|同目录|14489/14489|4785808|4785812|output.bin.zst, resident_observed.bin.zst, sst.log.zst|
|ltcm_geometry_20261208/runs/s512-dir96|同目录|14489/14489|4674422|4674426|output.bin, resident_observed.bin, sst.log.zst|
|ltcm_geometry_20261208/runs/s512-dir96-seg2|同目录|14489/14489|4672587|4672591|output.bin.zst, resident_observed.bin.zst, sst.log.zst|
|ltcm_geometry_20261208/runs/s512-dir96-seg4|同目录|14489/14489|4705018|4705022|output.bin.zst, resident_observed.bin.zst, sst.log.zst|
|ltcm_geometry_20261208/runs/s512-page1|同目录|14489/14489|5051849|5051865|output.bin.zst, resident_observed.bin.zst, sst.log.zst|
|ltcm_geometry_20261208/runs/s512-page2|同目录|14489/14489|5111637|5111645|output.bin.zst, resident_observed.bin.zst, sst.log.zst|
|ltcm_geometry_20261208/runs/s512-page2-dir96-seg4|同目录|14489/14489|4834131|4834139|output.bin.zst, resident_observed.bin.zst, sst.log.zst|
|ltcm_geometry_20261208/runs/s512-seg2|同目录|14489/14489|4654864|4654868|output.bin.zst, resident_observed.bin.zst, sst.log.zst|
|ltcm_geometry_20261208/runs/s512-seg4|同目录|14489/14489|4675085|4675089|output.bin, resident_observed.bin, sst.log.zst|
|ltcm_geometry_20261208/runs/s512-tail|同目录|14489/14489|4660832|4660836|output.bin, resident_observed.bin, sst.log.zst|
|ltcm_geometry_20261208/runs/s65-base|同目录|1433/1433|2472703|2472707|output.bin, sst.log.zst|
|ltcm_geometry_20261208/runs/s65-tail|同目录|1433/1433|2472703|2472707|output.bin, sst.log.zst|
|ltcm_global_io_20261209/s1024-rtl-control|同目录|53401/53401|9216198|9216202|output.bin, resident_observed.bin|
|ltcm_global_io_20261209/s1024-rtl-default|同目录|53401/53401|9190031|9190035|output.bin, resident_observed.bin|
|ltcm_global_io_20261209/s1024-standard|同目录|53401/53401|9118270|9118274|output.bin, resident_observed.bin|
|ltcm_global_io_20261209/s1024-standard-control|同目录|53401/53401|9129660|9129664|output.bin, resident_observed.bin|
|ltcm_global_io_20261209/s512-rtl-control|同目录|14489/14489|4667053|4667057|output.bin, resident_observed.bin|
|ltcm_global_io_20261209/s512-rtl-default|同目录|14489/14489|4650542|4650546|output.bin, resident_observed.bin|
|ltcm_global_io_20261209/s512-standard|同目录|14489/14489|4669325|4669329|output.bin, resident_observed.bin|
|ltcm_global_io_20261209/s512-standard-control|同目录|14489/14489|4660832|4660836|output.bin, resident_observed.bin|
|ltcm_global_lookahead_20261209/s1024-control|同目录|53401/53401|9118270|9118274|output.bin, resident_observed.bin|
|ltcm_global_lookahead_20261209/s1024-coordinated|同目录|53401/53401|9147082|9147086|output.bin, resident_observed.bin|
|ltcm_global_lookahead_20261209/s1024-independent|同目录|53401/53401|9147082|9147086|output.bin, resident_observed.bin|
|ltcm_global_lookahead_20261209/s512-control|同目录|14489/14489|4669325|4669329|output.bin, resident_observed.bin|
|ltcm_global_lookahead_20261209/s512-coordinated|同目录|14489/14489|4669595|4669599|output.bin, resident_observed.bin|
|ltcm_global_lookahead_20261209/s512-independent|同目录|14489/14489|4669595|4669599|output.bin, resident_observed.bin|
|ltcm_ii_20261214/runs/s1024-control|同目录|53401/53401|17163927|17163968|output.bin, resident_observed.bin, sst.log|
|ltcm_ii_20261214/runs/s1024-split|同目录|53401/53401|10852717|10852744|output.bin, resident_observed.bin, sst.log|
|ltcm_ii_20261214/runs/s17-control|同目录|601/601|1867707|1867752|output.bin, resident_observed.bin, sst.log|
|ltcm_ii_20261214/runs/s17-split|同目录|601/601|1468351|1468378|output.bin, resident_observed.bin, sst.log|
|ltcm_ii_20261214/runs/s256-control|同目录|4249/4249|5109347|5109392|output.bin, resident_observed.bin, sst.log|
|ltcm_ii_20261214/runs/s256-split|同目录|4249/4249|3399631|3399658|output.bin, resident_observed.bin, sst.log|
|ltcm_ii_20261214/runs/s512-control|同目录|14489/14489|7923951|7923992|output.bin, resident_observed.bin, sst.log|
|ltcm_ii_20261214/runs/s512-split|同目录|14489/14489|5182765|5182792|output.bin, resident_observed.bin, sst.log|
|ltcm_ii_20261214/runs/s64-control|同目录|601/601|2224280|2224320|output.bin, resident_observed.bin, sst.log|
|ltcm_ii_20261214/runs/s64-split|同目录|601/601|1715947|1715974|output.bin, resident_observed.bin, sst.log|
|ltcm_ii_20261214/runs/s65-control|同目录|1433/1433|3667321|3667360|output.bin, resident_observed.bin, sst.log|
|ltcm_ii_20261214/runs/s65-h1024-control|同目录|745/745|1848349|1848392|output.bin, resident_observed.bin, sst.log|
|ltcm_ii_20261214/runs/s65-h1024-split|同目录|745/745|1416373|1416400|output.bin, resident_observed.bin, sst.log|
|ltcm_ii_20261214/runs/s65-split|同目录|1433/1433|2639371|2639398|output.bin, resident_observed.bin, sst.log|
|ltcm_joint_admission_20261210/s1024-control|同目录|53401/53401|9042708|9042712|output.bin, resident_observed.bin|
|ltcm_joint_admission_20261210/s512-commit|同目录|14489/14489|4585018|4585022|output.bin, resident_observed.bin|
|ltcm_joint_admission_20261210/s512-control|同目录|14489/14489|4669325|4669329|output.bin, resident_observed.bin|
|ltcm_joint_admission_20261210/s512-credit|同目录|14489/14489|4585018|4585022|output.bin, resident_observed.bin|
|ltcm_kv_supply_20261209/s1024-control|同目录|53401/53401|9216198|9216202|output.bin, resident_observed.bin|
|ltcm_kv_supply_20261209/s1024-diagnostic|同目录|53401/53401|9216198|9216202|output.bin, resident_observed.bin|
|ltcm_kv_supply_20261209/s1024-reference|同目录|53401/53401|9216198|9216202|output.bin, resident_observed.bin|
|ltcm_kv_supply_20261209/s512-control|同目录|14489/14489|4667053|4667057|output.bin, resident_observed.bin|
|ltcm_kv_supply_20261209/s512-diagnostic|同目录|14489/14489|4667053|4667057|output.bin, resident_observed.bin|
|ltcm_kv_supply_20261209/s512-reference|同目录|14489/14489|4667053|4667057|output.bin, resident_observed.bin|
|ltcm_lifetime_admission_20261210/s1024-control|同目录|53401/53401|9086017|9086021|output.bin, resident_observed.bin|
|ltcm_lifetime_admission_20261210/s1024-lifetime|同目录|53401/53401|9169395|9169399|output.bin, resident_observed.bin|
|ltcm_lifetime_admission_20261210/s512-control|同目录|14489/14489|4689167|4689171|output.bin, resident_observed.bin|
|ltcm_lifetime_admission_20261210/s512-lifetime|同目录|14489/14489|4514295|4514299|output.bin, resident_observed.bin|
|ltcm_prefill_combined_20261210/s1024-protected|同目录|53401/53401|9137555|9137559|output.bin, resident_observed.bin|
|ltcm_prefill_combined_20261210/s1024-standard|同目录|53401/53401|9086017|9086021|output.bin, resident_observed.bin|
|ltcm_prefill_combined_20261210/s512-attention|同目录|14489/14489|4514295|4514299|output.bin, resident_observed.bin|
|ltcm_prefill_combined_20261210/s512-combined|同目录|14489/14489|4427772|4427776|output.bin, resident_observed.bin|
|ltcm_prefill_combined_20261210/s512-dma|同目录|14489/14489|4427772|4427776|output.bin, resident_observed.bin|
|ltcm_prefill_combined_20261210/s512-protected|同目录|14489/14489|4514295|4514299|output.bin, resident_observed.bin|
|ltcm_prefill_combined_20261210/s512-standard|同目录|14489/14489|4689167|4689171|output.bin, resident_observed.bin|
|ltcm_prefill_tile_scheduling_20261209/s1024-final-standard|同目录|53401/53401|9118270|9118274|output.bin, resident_observed.bin|
|ltcm_prefill_tile_scheduling_20261209/s1024-standard|同目录|53401/53401|9118270|9118274|output.bin, resident_observed.bin|
|ltcm_prefill_tile_scheduling_20261209/s512-final-standard|同目录|14489/14489|4669325|4669329|output.bin, resident_observed.bin|
|ltcm_prefill_tile_scheduling_20261209/s512-reclaim-trigger|同目录|14489/14489|4664348|4664352|output.bin, resident_observed.bin|
|ltcm_prefill_tile_scheduling_20261209/s512-scheduled|同目录|14489/14489|4664348|4664352|output.bin, resident_observed.bin|
|ltcm_prefill_tile_scheduling_20261209/s512-standard|同目录|14489/14489|4669325|4669329|output.bin, resident_observed.bin|
|ltcm_pressure_20261215/matched/s1024-base|同目录|53401/53401|9926012|9926037|output.bin, resident_observed.bin, sst.log|
|ltcm_pressure_20261215/s1024-base|同目录|53401/53401|9926012|9926037|output.bin, resident_observed.bin, sst.log|
|ltcm_pressure_20261215/s1024-both|同目录|53401/53401|9732858|9732883|output.bin, resident_observed.bin, sst.log|
|ltcm_pressure_20261215/s1024-layout|同目录|53401/53401|9807090|9807115|output.bin, resident_observed.bin, sst.log|
|ltcm_resident_io_20261209/s1024-coalesced|同目录|53401/53401|9190031|9190035|output.bin, resident_observed.bin|
|ltcm_resident_io_20261209/s1024-control|同目录|53401/53401|9216198|9216202|output.bin, resident_observed.bin|
|ltcm_resident_io_20261209/s512-coalesced|同目录|14489/14489|4650542|4650546|output.bin, resident_observed.bin|
|ltcm_resident_io_20261209/s512-control|同目录|14489/14489|4667053|4667057|output.bin, resident_observed.bin|
|ltcm_rtl_20261209/runs/s1024-control4|同目录|53401/53401|9102117|9102121|output.bin, resident_observed.bin|
|ltcm_rtl_20261209/runs/s1024-control8|同目录|53401/53401|9129660|9129664|output.bin, resident_observed.bin|
|ltcm_rtl_20261209/runs/s1024-rtl4|同目录|53401/53401|9216198|9216202|output.bin, resident_observed.bin|
|ltcm_rtl_20261209/runs/s1024-rtl8|同目录|53401/53401|9216198|9216202|output.bin, resident_observed.bin|
|ltcm_rtl_20261209/runs/s512-control4|同目录|14489/14489|4675085|4675089|output.bin, resident_observed.bin|
|ltcm_rtl_20261209/runs/s512-control8|同目录|14489/14489|4660832|4660836|output.bin, resident_observed.bin|
|ltcm_rtl_20261209/runs/s512-rtl4|同目录|14489/14489|4667053|4667057|output.bin, resident_observed.bin|
|ltcm_rtl_20261209/runs/s512-rtl8|同目录|14489/14489|4667053|4667057|output.bin, resident_observed.bin|
|ltcm_rtl_20261209/runs/s65-control4|同目录|1433/1433|2472703|2472707|output.bin|
|ltcm_rtl_20261209/runs/s65-control8|同目录|1433/1433|2472703|2472707|output.bin|
|ltcm_rtl_20261209/runs/s65-rtl4|同目录|1433/1433|2501694|2501698|output.bin|
|ltcm_rtl_20261209/runs/s65-rtl8|同目录|1433/1433|2501694|2501698|output.bin|
|ltcm_single_20261214/interrupted/s1024-direct|ltcm_single_20261214/runs/s1024-direct|53401/53401|9926012|9926037|hbm_out_node0.bin, hbm_out_node1.bin, hbm_out_node2.bin, hbm_out_node3.bin, resident_observed.bin, sst.log|
|ltcm_single_20261214/interrupted/s1024-legacy|ltcm_single_20261214/runs/s1024-legacy|53401/53401|9148646|9148650|hbm_out_node0.bin, hbm_out_node1.bin, hbm_out_node2.bin, hbm_out_node3.bin, resident_observed.bin, sst.log|
|ltcm_single_20261214/interrupted/s1024-stream|ltcm_single_20261214/runs/s1024-stream|53401/53401|10307229|10307254|hbm_out_node0.bin, hbm_out_node1.bin, hbm_out_node2.bin, hbm_out_node3.bin, resident_observed.bin, sst.log|
|ltcm_single_20261214/runs/s1024-direct|同目录|53401/53401|9926012|9926037|output.bin, resident_observed.bin, sst.log|
|ltcm_single_20261214/runs/s1024-legacy|同目录|53401/53401|9148646|9148650|output.bin, resident_observed.bin, sst.log|
|ltcm_single_20261214/runs/s1024-stream|同目录|53401/53401|10307229|10307254|output.bin, resident_observed.bin, sst.log|
|ltcm_single_20261214/runs/s17-direct|同目录|601/601|1342548|1342573|output.bin, resident_observed.bin, sst.log|
|ltcm_single_20261214/runs/s17-stream|同目录|601/601|1404875|1404900|output.bin, resident_observed.bin, sst.log|
|ltcm_single_20261214/runs/s256-direct|同目录|4249/4249|3185728|3185753|output.bin, resident_observed.bin, sst.log|
|ltcm_single_20261214/runs/s256-stream|同目录|4249/4249|3209318|3209343|output.bin, resident_observed.bin, sst.log|
|ltcm_single_20261214/runs/s512-direct|同目录|14489/14489|4823057|4823082|output.bin, resident_observed.bin, sst.log|
|ltcm_single_20261214/runs/s512-stream|同目录|14489/14489|4946464|4946489|output.bin, resident_observed.bin, sst.log|
|ltcm_single_20261214/runs/s64-direct|同目录|601/601|1670977|1671002|output.bin, resident_observed.bin, sst.log|
|ltcm_single_20261214/runs/s64-stream|同目录|601/601|1674023|1674048|output.bin, resident_observed.bin, sst.log|
|ltcm_single_20261214/runs/s65-direct|同目录|1433/1433|2559725|2559750|output.bin, resident_observed.bin, sst.log|
|ltcm_single_20261214/runs/s65-h1024-direct|同目录|745/745|1365255|1365280|output.bin, resident_observed.bin, sst.log|
|ltcm_single_20261214/runs/s65-h1024-stream|同目录|745/745|1337584|1337609|output.bin, resident_observed.bin, sst.log|
|ltcm_single_20261214/runs/s65-stream|同目录|1433/1433|2588125|2588150|output.bin, resident_observed.bin, sst.log|
|ltcm_split_c_protection_20261210/s1024-control|同目录|53401/53401|9086017|9086021|output.bin, resident_observed.bin|
|ltcm_split_c_protection_20261210/s1024-protected|同目录|53401/53401|9169395|9169399|output.bin, resident_observed.bin|
|ltcm_split_c_protection_20261210/s1024-split|同目录|53401/53401|9137555|9137559|output.bin, resident_observed.bin|
|ltcm_split_c_protection_20261210/s512-control|同目录|14489/14489|4689167|4689171|output.bin, resident_observed.bin|
|ltcm_split_c_protection_20261210/s512-split|同目录|14489/14489|4514295|4514299|output.bin, resident_observed.bin|
|ltcm_stream_20261214/runs/s1024-legacy|同目录|53401/53401|9148646|9148650|output.bin, resident_observed.bin, sst.log|
|ltcm_stream_20261214/runs/s1024-split|同目录|53401/53401|10852717|10852744|output.bin, resident_observed.bin, sst.log|
|ltcm_stream_20261214/runs/s1024-stream|同目录|53401/53401|10307229|10307254|output.bin, resident_observed.bin, sst.log|
|ltcm_stream_20261214/runs/s17-split|同目录|601/601|1468351|1468378|output.bin, resident_observed.bin, sst.log|
|ltcm_stream_20261214/runs/s17-stream|同目录|601/601|1404875|1404900|output.bin, resident_observed.bin, sst.log|
|ltcm_stream_20261214/runs/s256-split|同目录|4249/4249|3399631|3399658|output.bin, resident_observed.bin, sst.log|
|ltcm_stream_20261214/runs/s256-stream|同目录|4249/4249|3209318|3209343|output.bin, resident_observed.bin, sst.log|
|ltcm_stream_20261214/runs/s512-split|同目录|14489/14489|5182765|5182792|output.bin, resident_observed.bin, sst.log|
|ltcm_stream_20261214/runs/s512-stream|同目录|14489/14489|4946464|4946489|output.bin, resident_observed.bin, sst.log|
|ltcm_stream_20261214/runs/s64-split|同目录|601/601|1715947|1715974|output.bin, resident_observed.bin, sst.log|
|ltcm_stream_20261214/runs/s64-stream|同目录|601/601|1674023|1674048|output.bin, resident_observed.bin, sst.log|
|ltcm_stream_20261214/runs/s65-h1024-split|同目录|745/745|1416373|1416400|output.bin, resident_observed.bin, sst.log|
|ltcm_stream_20261214/runs/s65-h1024-stream|同目录|745/745|1337584|1337609|output.bin, resident_observed.bin, sst.log|
|ltcm_stream_20261214/runs/s65-split|同目录|1433/1433|2639371|2639398|output.bin, resident_observed.bin, sst.log|
|ltcm_stream_20261214/runs/s65-stream|同目录|1433/1433|2588125|2588150|output.bin, resident_observed.bin, sst.log|
|ltcm_v_source_20261209/s1024-control|同目录|53401/53401|9216198|9216202|output.bin, resident_observed.bin|
|ltcm_v_source_20261209/s1024-packed|同目录|53401/53401|9190031|9190035|output.bin, resident_observed.bin|
|ltcm_v_source_20261209/s1024-reference|同目录|53401/53401|9216198|9216202|output.bin, resident_observed.bin|
|ltcm_v_source_20261209/s512-control|同目录|14489/14489|4667053|4667057|output.bin, resident_observed.bin|
|ltcm_v_source_20261209/s512-packed|同目录|14489/14489|4650542|4650546|output.bin, resident_observed.bin|
|ltcm_v_source_20261209/s512-reference|同目录|14489/14489|4667053|4667057|output.bin, resident_observed.bin|
|persistent_prefill_20261215/cli-s17|同目录|601/601|1292377|1293389|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/final/runs/s1024-base|同目录|53401/53401|9926012|9926037|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/final/runs/s1024-full|同目录|53401/53401|8918115|8919139|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/final/runs/s17-base|同目录|601/601|1342548|1342573|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/final/runs/s17-full|同目录|601/601|1292377|1293389|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/final/runs/s256-base|同目录|4249/4249|3185728|3185753|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/final/runs/s256-full|同目录|4249/4249|3015935|3016947|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/final/runs/s512-base|同目录|14489/14489|4823057|4823082|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/final/runs/s512-full|同目录|14489/14489|4386510|4387534|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/final/runs/s64-base|同目录|601/601|1670977|1671002|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/final/runs/s64-full|同目录|601/601|1579629|1580646|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/final/runs/s65-base|同目录|1433/1433|2559725|2559750|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/final/runs/s65-full|同目录|1433/1433|2429592|2430622|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/final/runs/s65-h1024-base|同目录|745/745|1365255|1365280|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/final/runs/s65-h1024-full|同目录|745/745|1315677|1316695|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/probe/runs/s17-base|同目录|601/601|1342548|1342573|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/runs/s1024-all|同目录|53401/53401|9447046|9448070|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/runs/s1024-attn|同目录|53401/53401|9463291|9463316|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/runs/s1024-base|同目录|53401/53401|9926012|9926037|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/runs/s1024-ffn|同目录|53401/53401|9905935|9905960|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/runs/s1024-finish|同目录|53401/53401|9962805|9962830|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/runs/s1024-fixed|同目录|53401/53401|9327497|9328521|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/runs/s1024-landing|同目录|53401/53401|10069466|10070490|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/runs/s1024-packed|同目录|53401/53401|9807090|9807115|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/runs/s1024-q|同目录|53401/53401|9806763|9806788|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/runs/s256-all|同目录|4249/4249|3123955|3124961|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/runs/s65-h1024-all|同目录|745/745|1271425|1272262|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v2/runs/s1024-joint|同目录|53401/53401|9156283|9157307|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v2/runs/s1024-leader|同目录|53401/53401|9692793|9692818|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s1024-base|同目录|53401/53401|9926012|9926037|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s1024-full|同目录|53401/53401|8918115|8919139|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s1024-joint|同目录|53401/53401|9156283|9157307|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s1024-lean|同目录|53401/53401|9024224|9024249|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s1024-weights|同目录|53401/53401|9462136|9462161|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s17-base|同目录|601/601|1342548|1342573|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s17-full|同目录|601/601|1292377|1293389|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s17-joint|同目录|601/601|1369109|1370121|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s17-lean|同目录|601/601|1348213|1348238|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s17-weights|同目录|601/601|1355947|1355972|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s256-base|同目录|4249/4249|3185728|3185753|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s256-full|同目录|4249/4249|3015935|3016947|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s256-joint|同目录|4249/4249|3094886|3095898|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s256-lean|同目录|4249/4249|3063541|3063566|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s256-weights|同目录|4249/4249|3033484|3033509|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s512-base|同目录|14489/14489|4823057|4823082|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s512-full|同目录|14489/14489|4386510|4387534|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s512-joint|同目录|14489/14489|4511981|4513005|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s512-lean|同目录|14489/14489|4480414|4480439|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s512-weights|同目录|14489/14489|4630234|4630259|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s64-base|同目录|601/601|1670977|1671002|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s64-full|同目录|601/601|1579629|1580646|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s64-joint|同目录|601/601|1599128|1600152|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s64-lean|同目录|601/601|1587446|1587471|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s64-weights|同目录|601/601|1607532|1607557|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s65-base|同目录|1433/1433|2548802|2548827|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s65-full|同目录|1433/1433|2429592|2430622|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s65-h1024-base|同目录|745/745|1365255|1365280|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s65-h1024-full|同目录|745/745|1315677|1316695|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s65-h1024-joint|同目录|745/745|1279966|1280984|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s65-h1024-lean|同目录|745/745|1306340|1306375|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s65-h1024-weights|同目录|745/745|1310896|1310921|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s65-joint|同目录|1433/1433|2528812|2529842|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s65-lean|同目录|1433/1433|2402664|2402689|output.bin, resident_observed.bin, sst.log|
|persistent_prefill_20261215/v3/runs/s65-weights|同目录|1433/1433|2440347|2440372|output.bin, resident_observed.bin, sst.log|
|prefill_baseline_20261207/cleanup/mixed-s2|同目录|1148/1148|1128656|2194382|output.bin|
|prefill_baseline_20261207/cleanup/runs/s1024|同目录|53401/53401|9129660|9129664|output.bin, resident_observed.bin|
|prefill_baseline_20261207/cleanup/runs/s512|同目录|14489/14489|4660832|4660836|output.bin, resident_observed.bin|
|prefill_baseline_20261207/cleanup/runs/s65|同目录|1433/1433|2472703|2472707|output.bin|
|prefill_baseline_20261207/mixed-s2|同目录|1148/1148|1128656|2194382|output.bin|
|prefill_baseline_20261207/runs/s1024|同目录|53401/53401|9129660|9129664|output.bin, resident_observed.bin|
|prefill_baseline_20261207/runs/s512|同目录|14489/14489|4660832|4660836|output.bin, resident_observed.bin|
|prefill_baseline_20261207/runs/s65|同目录|1433/1433|2472703|2472707|output.bin|
|prefill_dma_pool_20261207/runs/s1024-baseline|同目录|53401/53401|9070233|9070237|output.bin, resident_observed.bin|
|prefill_dma_pool_20261207/runs/s512-baseline|同目录|14489/14489|4661216|4661220|output.bin, resident_observed.bin|
|prefill_down_memory_20261206/runs/s1024-both|同目录|53401/53401|9284995|9284999|sst.log.zst|
|prefill_down_memory_20261206/runs/s1024-control|同目录|53401/53401|9373617|9373621|output.bin, resident_observed.bin, sst.log.zst|
|prefill_down_memory_20261206/runs/s1024-prefetch|同目录|53401/53401|9271243|9271247|sst.log.zst|
|prefill_down_memory_20261206/runs/s1024-release|同目录|53401/53401|9256612|9256616|output.bin, resident_observed.bin, sst.log.zst|
|prefill_down_memory_20261206/runs/s512-both|同目录|14489/14489|4766278|4766282|sst.log.zst|
|prefill_down_memory_20261206/runs/s512-control|同目录|14489/14489|4725871|4725875|output.bin, resident_observed.bin, sst.log.zst|
|prefill_down_memory_20261206/runs/s512-prefetch|同目录|14489/14489|4735936|4735940|sst.log.zst|
|prefill_down_memory_20261206/runs/s512-release|同目录|14489/14489|4801504|4801508|sst.log.zst|
|prefill_down_read_c_20261206/resource_profiles/runs/s1024-both|同目录|53401/53401|9129660|9129664|output.bin, resident_observed.bin, sst.log.zst|
|prefill_down_read_c_20261206/resource_profiles/runs/s512-both|同目录|14489/14489|4660832|4660836|output.bin, resident_observed.bin, sst.log.zst|
|prefill_down_read_c_20261206/runs/s1024-b-order|同目录|53401/53401|9196565|9196569|sst.log.zst|
|prefill_down_read_c_20261206/runs/s1024-baseline|同目录|53401/53401|9153396|9153400|output.bin, resident_observed.bin, sst.log.zst|
|prefill_down_read_c_20261206/runs/s1024-both|同目录|53401/53401|9129660|9129664|output.bin, resident_observed.bin, sst.log.zst|
|prefill_down_read_c_20261206/runs/s1024-private-c|同目录|53401/53401|9210561|9210565|sst.log.zst|
|prefill_down_read_c_20261206/runs/s512-b-order|同目录|14489/14489|4679413|4679417|sst.log.zst|
|prefill_down_read_c_20261206/runs/s512-baseline|同目录|14489/14489|4667501|4667505|output.bin, resident_observed.bin, sst.log.zst|
|prefill_down_read_c_20261206/runs/s512-both|同目录|14489/14489|4660832|4660836|output.bin, resident_observed.bin, sst.log.zst|
|prefill_down_read_c_20261206/runs/s512-private-c|同目录|14489/14489|4666545|4666549|sst.log.zst|
|prefill_global_lifetime_20261202/s1024-lifetime|同目录|53401/53401|9901676|9901680|sst.log.zst|
|prefill_global_lifetime_20261202/s1024-tiles|同目录|53401/53401|10079257|10079280|sst.log.zst|
|prefill_global_lifetime_20261202/s512-lifetime|同目录|14489/14489|4731406|4731410|sst.log.zst|
|prefill_global_lifetime_20261202/s512-tiles|同目录|14489/14489|4887178|4887211|sst.log.zst|
|prefill_memory_policy_20261206/runs/s1024-control|同目录|53401/53401|9373617|9373621|output.bin, resident_observed.bin, sst.log.zst|
|prefill_memory_policy_20261206/runs/s1024-coordinated|同目录|53401/53401|9194707|9194711|output.bin, resident_observed.bin, sst.log.zst|
|prefill_memory_policy_20261206/runs/s1024-direct|同目录|53401/53401|9304390|9304394|output.bin, resident_observed.bin, sst.log.zst|
|prefill_memory_policy_20261206/runs/s1024-reclaim|同目录|53401/53401|9256612|9256616|output.bin, resident_observed.bin, sst.log.zst|
|prefill_memory_policy_20261206/runs/s1024-reuse|同目录|53401/53401|9243448|9243452|sst.log.zst|
|prefill_memory_policy_20261206/runs/s1024-reuse-reclaim|同目录|53401/53401|9249649|9249653|sst.log.zst|
|prefill_memory_policy_20261206/runs/s1024-reuse-reclaim-kv|同目录|53401/53401|9153396|9153400|output.bin, resident_observed.bin, sst.log.zst|
|prefill_memory_policy_20261206/runs/s512-control|同目录|14489/14489|4725871|4725875|output.bin, resident_observed.bin, sst.log.zst|
|prefill_memory_policy_20261206/runs/s512-coordinated|同目录|14489/14489|4774521|4774525|output.bin, resident_observed.bin, sst.log.zst|
|prefill_memory_policy_20261206/runs/s512-direct|同目录|14489/14489|4774521|4774525|output.bin, resident_observed.bin, sst.log.zst|
|prefill_memory_policy_20261206/runs/s512-reclaim|同目录|14489/14489|4725871|4725875|output.bin, resident_observed.bin, sst.log.zst|
|prefill_memory_policy_20261206/runs/s512-reuse|同目录|14489/14489|4704488|4704492|output.bin, resident_observed.bin, sst.log.zst|
|prefill_memory_policy_20261206/runs/s512-reuse-reclaim|同目录|14489/14489|4704488|4704492|output.bin, resident_observed.bin, sst.log.zst|
|prefill_memory_policy_20261206/runs/s512-reuse-reclaim-kv|同目录|14489/14489|4667501|4667505|output.bin, resident_observed.bin, sst.log.zst|
|prefill_memory_policy_20261206/runs/s65-control|同目录|1433/1433|2542724|2542728|sst.log.zst|
|prefill_memory_policy_20261206/runs/s65-default|同目录|1433/1433|2472703|2472707|output.bin, sst.log.zst|
|prefill_memory_policy_20261206/runs/s65-reuse-reclaim|同目录|1433/1433|2451104|2451108|sst.log.zst|
|prefill_memory_policy_20261206/runs/s65-reuse-reclaim-kv|同目录|1433/1433|2472703|2472707|output.bin, sst.log.zst|
|prefill_overlap_release_20261202/s1024-both|同目录|53401/53401|9819544|9819548|sst.log.zst|
|prefill_overlap_release_20261202/s1024-control|同目录|53401/53401|9901676|9901680|sst.log.zst|
|prefill_overlap_release_20261202/s1024-overlap|同目录|53401/53401|9772042|9772046|sst.log.zst|
|prefill_overlap_release_20261202/s1024-release|同目录|53401/53401|9786170|9786174|sst.log.zst|
|prefill_overlap_release_20261202/s512-both|同目录|14489/14489|4770216|4770220|sst.log.zst|
|prefill_overlap_release_20261202/s512-control|同目录|14489/14489|4731406|4731410|sst.log.zst|
|prefill_overlap_release_20261202/s512-overlap|同目录|14489/14489|4755214|4755218|sst.log.zst|
|prefill_overlap_release_20261202/s512-release|同目录|14489/14489|4721603|4721607|sst.log.zst|
|prefill_peer_down_20261201/s512-control|同目录|14489/14489|4874212|4874245|sst.log.zst|
|prefill_peer_down_20261201/s512-stream|同目录|14489/14489|4759914|4759947|sst.log.zst|
|prefill_resident_tiles_20261207/runs/s1024-baseline|同目录|53401/53401|9129660|9129664|output.bin, resident_observed.bin|
|prefill_resident_tiles_20261207/runs/s1024-grouped|同目录|53401/53401|9070233|9070237|output.bin, resident_observed.bin|
|prefill_resident_tiles_20261207/runs/s512-baseline|同目录|14489/14489|4660832|4660836|output.bin, resident_observed.bin|
|prefill_resident_tiles_20261207/runs/s512-grouped|同目录|14489/14489|4661216|4661220|output.bin, resident_observed.bin|
|prefill_tile_stream_20261201/s1024-control|同目录|53401/53401|10095597|10095622|sst.log.zst|
|prefill_tile_stream_20261201/s1024-tiles|同目录|53401/53401|10079257|10079280|sst.log.zst|
|prefill_tile_stream_20261201/s512-control|同目录|14489/14489|4759914|4759947|sst.log.zst|
|prefill_tile_stream_20261201/s512-release|同目录|14489/14489|4923524|4923557|sst.log.zst|
|prefill_tile_stream_20261201/s512-tiles|同目录|14489/14489|4887178|4887211|sst.log.zst|
