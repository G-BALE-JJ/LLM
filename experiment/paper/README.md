# LLM-PREFILL-ICCAD 论文入口

用 Python 3 在项目根目录执行。资产源于阶段 1 核查的冻结记录。旧实验路径在 SST 进程的挂载命名空间中被屏蔽。可写范围是本次运行目录，底层库、源码和历史目录在只读挂载下。

```bash
python3 -B -m experiment.paper.cli verify-assets
python3 -B -m experiment.paper.cli smoke --shape s17
python3 -B -m experiment.paper.cli run --shape s64 --case B2 --campaign example_s64_b2
```

精确 S17 冒烟使用 Wave 72×4 的冻结配置和计划。中性 S17 程序只保留一份。两个改动页通过注册的差分重建 Wave 程序，参考输出共用中性工作负载的副本。带槽复用时由现有工作区规划器盲生成槽绑定，核对槽绑定的 SHA-256 后开始仿真。

普通命名配方从注册图生成计划。B0 用中性描述符，B1 及后续配方应用同一套静态重排。B2 变体沿用局部动态准入。B3、Ref 和 Ours 系列使用冻结 Wave 耦合配置，注意力目录预留统一为 16 项。Ours-SW 和 Ours-Full 共同使用 v3 规划，只有 Ours-Full 生成静态槽绑定。B2-d128-ideal 必须显式传入 `--allow-idealized`，并标记为敏感性分析。锁定 SST 的 RTL 定时模型会拒绝未校准的 128 项目录。

`batch` 入口接受多个 `--case SHAPE:RECIPE`、`--jobs` 和总 `--budget-gib`。所有 case 先盲封存，再启动首个 SST。每个 case 单独保存计划、验收、节点差分和加载路径，失败保留日志。历史结果比较通过 `python3 -B -m experiment.paper.eval_report <campaign-dir>` 在隔离仿真结束后生成。

普通入口默认加载冻结库并使用 `legacy`。用 `--candidate-lib-dir` 指定本次运行目录内的候选库，用 `--sfu-timing-profile rtl_v1` 选择新的 SFU 原语时序。批次可用 `--case SHAPE:RECIPE:PROFILE` 逐组覆盖。候选目录须包含新编译的 `libgolem.so` 和 `libhybrid.so`，以及与资产池哈希相同的 Merlin、MemHierarchy、Ramulator 和 DRAMSim3 库。实际映射路径由 `strace` 核验。

新留出形状可按工作负载 ID 登记。manifest 给出 prompt、KV 头数、FFN 宽度、几何和阶段，形状 ID 不参与推断。含 Decode 的运行可登记一个带齐输入、编译后 sidecar 和 schedule_env.json 的混合工作负载，将 manifest 的 paper_runtime_profile 设为 mixed-prepared-v1，再用 run --case prepared-mixed。该入口按完整请求检查实际 token、TTFT、TPOT、数值、KV 和资源排空。M4 的配对配方包含 `B0-mixed`、`Ours-Full-mixed-gqa1` 和 `Ours-Full-mixed-gqa4`。GQA4 使用编译期四行描述符，逐头 SFU 及黄金参考沿用源图。 [M4 验收报告](../../docs/m4_align03b_20261226/DECODE_GQA_PANEL_REPORT_ZH.md)

## 循环与存储证据

- TTFT、首 token、逐位校验、KV、架构审计与资源排空复用已经验收的代码。
- Transformer 主体按首个 Transformer 层任务派发至末个 Transformer 层任务退休计。有效 SRAM 指发布的驻留视图时间平均占用除以每核 GM 容量。
- 全量路由日志、配置、指标、摘要、槽表和逐节点输出差分保存在对应冒烟目录。程序与参考输入按哈希登记。恢复时先重建冻结 Wave 程序，在新目录按原 manifest 和 4 KiB 轮转生成初始化节点。每个输出由对应初始化节点加页差分还原，按 hbm_archive.json 的 SHA-256 验证。单次验收已逐字节复核四个差分的完整还原。
- libhybrid.so 的冻结 ELF 仍保存原绝对 RUNPATH。默认运行将资产池的库目录传给 SST 和动态加载器，候选运行传入显式指定的目录。runtime_paths.json 和完整 strace 记录实际映射路径。稳定 SST 进程、OpenMPI 和主机 ABI 仍由本机提供。

## 单元测试

新测试位于本包的 tests/。既有测试用只读项目挂载执行。LTCM_PLANNER_TEST_DIR、HYBRID_BUILD_DIRECTORY 和 TMPDIR 指向该命名空间内的临时目录，使旧测试生成的计划和 SIMD 参考组件不会写回历史目录。

GitHub 检出可运行 `python3 -m unittest discover -s experiment/paper/tests`。依赖本地冻结输入或历史档案的测试会显示跳过原因。完整 SST 复验需要实验主机的冻结资产池、SST/OpenMPI 和封存的输入。
