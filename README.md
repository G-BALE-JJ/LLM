# LLM 架构与四阶段测试

**论文研究入口**　[多核 Prefill 的 SRAM 规划、LTCM 与 DMA 协同研究路线图](docs/ICCAD_PREFILL_RESEARCH_ZH.md)汇总研究目标、当前进度、阶段验收和实验对照。新纯 Prefill 研究使用单层 Transformer 计算 TTFT。

**最新进展（2026-12-29）**　Decode GQA2 的 S2048 Stream / LocalKV 相对同构建 GQA4 AlignOnly 分别缩短 TPOT 6.00% / 5.28%。Prefill Attention 的 12 组正式运行通过功能与资源验收，S2048 仅开 Join 时 TTFT 缩短 5.23%，完整组合未达到两个长形状联合 5% 的门槛。 [M4 项目状态与对照表](docs/M4_STATUS_20261229_ZH.md)

**四头 GQA 公开进展（2026-12-26）**　M4-ALIGN-03B 的 8 组 Prefill + Decode 全部逐位通过，S512 纯 Prefill 保持 3,102,866 cycles。S1024 单头修复消除 2,001,792 字节 Decode 冗余写回。四头 GQA 共享面板将 KV 逻辑和物理读均减少 75%，平均 TPOT 较同构建 B0 缩短 3.75%。四头 Attention 活跃跨度较单头增加 22,020 cycles。 [实验报告](docs/m4_align03b_20261226/DECODE_GQA_PANEL_REPORT_ZH.md) · [逐组数据](docs/m4_align03b_20261226/decode_gqa_and_fix_comparison.csv)

**S1024 LM 输入进展（2026-12-19）**　S1024 统一通过 HBM 供应 LM Head 末行输入后，B5 逐核规划为 4,943,176 cycles，B6 协作规划为 4,964,663 cycles。B6 的 Down 提前 2,013 cycles，完整 TTFT 增加 21,487 cycles（0.435%）。下一轮用固定末行路径的留出输入验证组外争用与最晚回执。[配对报告](docs/PREFILL_V02_FFN_COMMON_LM_ROUTE_20261219_ZH.md) · [逐项数据](experiment/results/ffn_v02_lm_hbm_control_20261219/comparison/contrast.csv)

**TileMC v0.2 单层进展（2026-12-18）**　[新基线](docs/PREFILL_PROJECTION_BASELINE_20261218_ZH.md)使用 FP16 包、FP32 部分和以及按有效 K 计算的 Projection 时序。[77 次配对实验](docs/PREFILL_V02_PIPELINE_20261218_ZH.md)中，标准管理器下静态布局加紧凑页对齐在七形状上均改善，完整 TTFT 几何平均降低 9.75%。[逐组数据](docs/PREFILL_V02_RUNS_20261218.csv)和[实验入口](experiment/static_prefill/v02_matrix.py)保留原标准排程作为对照。

**历史单层结果（2026-12-17）**　[100 次全图实验](docs/PREFILL_L1_PIPELINE_20261217_ZH.md)中，LM 权重页对齐和已有直达路径相对 split+seam 原路径使七形状 TTFT 几何平均降低 10.41%。S1024 从 4,527,610 降至 4,244,495 cycles。协作规划与独立逐核规划十组对照各胜五组，尚未采用为默认策略。完整目标软件调度成本仍待验证。

[逐组结果](docs/PREFILL_L1_PIPELINE_20261217.csv) · [交互式时间线（下载后打开）](docs/PREFILL_L1_TIMELINE_20261217.html) · [复现与归档说明](docs/PREFILL_ARTIFACT_REVIEW_20261217_ZH.md)。报告中的原始轨迹、冻结库和大型归档仅在实验主机保留。

公共架构源码位于 `src/sst/elements/`。Hybrid TE、SFU v5、LTCM 管理和 Prefill/Decode 实验现由主项目维护。标准 Hybrid 入口使用集中维护的 Prefill 基线。四阶段测试入口位于 `test/`。[2026-12-07 Prefill 基线与验收](experiment/results/prefill_baseline_20261207/REPORT_ZH.md)

```bash
python3 experiment/run.py --prompt 512 --decode 0 --out experiment/results/my-s512
```

标准 Hybrid 配置在 1 GHz 下使用 512 GB/s 的 NoC 链路、1,024 GB/s 的路由器 crossbar、256 GB/s 的 GM/LTCM 网口和 512 GB/s 的 HBM 网口。共享 LTCM 的读、写各 1 个端口，每端口 256 B/cycle。TE 私有 partial-C SRAM 的读写也各为 256 B/cycle。每次真实后端运行记录解析后的速率。[实验入口](experiment/README.md) · [配置定义](experiment/architecture.py)

```text
LLM/
├── src/sst/elements/              公共架构源码（Golem、NoC、内存等）
├── config/                       SST 构建配置
├── scripts/                      构建、环境及功能工作区工具
├── experiment/                   Hybrid 实验源码和本地验收结果
├── test/
│   ├── GEMM/                     通用 GEMM / WCP
│   ├── Attention/                QK → softmax → PV
│   ├── GQA/                      多 Query head 共享 KV
│   ├── prefill/                  embedding → decoder → final norm → LM head
│   ├── golem/                    共享 guest、主机验证、SST 拓扑配置
│   ├── attention_cluster_8qk_8pv/ 共享驱动、审计及历史技术记录
│   ├── archive/                  更早的基线方案
│   ├── history/                  历史工作区与原始结果，只存一份
│   └── maintenance/              磁盘清理清单及核对记录
├── docs/                         项目进度材料与迁移记录
├── build/、install/               本工作区独立构建与安装产物
├── Muticore-Attention-all-gemm/    现有最新架构实验区，保留原分支和本地改动
└── exp-<功能>/                   今后新建的独立架构实验工作区
```

每个阶段都有 `baseline.json`、`run.sh`、`experiments/`；输出进入该阶段的
`results/<时间>/`，不会覆盖历史结果。共享实现只维护一份，四个阶段使用同一公共架构。
SST 上游组件自带测试仍保留其原生布局；本项目 Golem 测试已实际搬入 `test/golem/`。
`baseline/` 与 `Muticore-Attention/` 已移除，驱动直接使用 `test/`，依赖实体位于 `deps/`。
`archive`、`src/.../golem/tests` 与 `results` 仍保留必要的原生构建/历史证据兼容链接。
旧仓库源码与结果归档到 `test/history/legacy-primary/`；原 Git 历史独立保存在
`.git/legacy-experiments.git`，最新实验区无需依赖旧目录。
具体映射与验收见 [路径迁移记录](docs/PATH_MIGRATION_2026-10-27.md)。
移除旧路径后已再次完成四阶段正式回归，结果与迁移前一致，见
[迁移后回归报告](docs/PATH_MIGRATION_REGRESSION_2026-10-27.md)。

## 运行阶段测试

```bash
cd /data/jjgong/LLM/test/GEMM     # 可替换为 Attention、GQA、prefill
./run.sh --check                # 主机契约、数值与资源测试
./run.sh --show-config          # 查看实际运行命令
./run.sh --dry-run              # 参数检查；prefill 只生成调度
./run.sh --smoke                # 小规模 SST 与原有验证
./run.sh --run                  # 当前阶段 baseline.json 对应配置
```

Attention 与 GQA 支持 `-- --causal --rope` 等原 runner 参数。
`prefill --run` 使用 `SELECTED_PREFILL_2026-10-26.json`，保留 guest/library
SHA256 检查及原数值、资源验证；它是合成 workload，不是完整真实模型推理。
此历史选择固定的是旧库；重新构建 FP16 SFU 后会触发库哈希保护，不能直接视为新模式已验收。
各阶段的 `stage_invocation.json` 会记录实际 `sfu_internal_precision`。
`prefill --smoke` 为独立小规模配置，其结果不能替代正式配置验收。
新延迟报告统一使用 **cycles**，宿主运行/验证时间单独标注。

2026-10-27 已完成四阶段正式重跑。完整两层 prefill 为 **6,084,167.75 cycles**，
与已选配置差值为 0；数值、DMA、资源与投影面板审计均通过。
配置、四阶段延迟及完整分解见 [正式回归记录](docs/FORMAL_REGRESSION_2026-10-27.md)。

公共架构重新编译：

```bash
cd /data/jjgong/LLM
scripts/build_and_install_local.sh
source scripts/env_local_install.sh
```

## 新功能开发与合并

仅调整测试参数时，在对应阶段 `experiments/<名称>/` 记录配置、基线引用及结论。
需要修改架构或数据流时，从公共 Git 版本建立新的文件夹与分支：

```bash
cd /data/jjgong/LLM
scripts/new_experiment.sh exp-new-feature
cd exp-new-feature
scripts/build_and_install_local.sh
test/GEMM/run.sh --check
test/Attention/run.sh --check
test/GQA/run.sh --check
test/prefill/run.sh --check
```

也可从公共测试入口指定 `--workspace /data/jjgong/LLM/exp-new-feature`。
各工作区使用独立 `build/`、`install/`，依赖与历史证据通过链接共享。
功能分支完成四阶段回归和相关 SST 数值/资源验证后，使用同构建、同硬件资源、
同数值契约的基线/候选成对端到端证据决定是否采纳，再在公共目录审阅并合并。

现有 `Muticore-Attention-all-gemm` 仍使用原分支；原有架构和本地改动已保留，
本次只对历史数据引用做路径适配，迁移前补丁保存在 `test/maintenance/path_migration_2026-10-27/`。
其架构源文件路径与公共目录一致，可先比较 `src/` 的差异，再将通过验证的
新改动移入公共仓库的功能分支。不要将旧测试目录整体覆盖回公共源码树。

磁盘清理明细见 `test/maintenance/cleanup_2026-10-27/`。
历史结果中的原始单位和测量边界保留原样，新报告遵守 cycles 约定。

## GitHub 与本地工作区

公共仓库为 [G-BALE-JJ/LLM](https://github.com/G-BALE-JJ/LLM)，
当前维护分支为 `main`，对应 `/data/jjgong/LLM/`。`main` 延续原
`all-gemm-reuse-window` 的提交历史；原 `softmax-update`、`all-gemm-reuse-window`
和 `wt-huti-v0-full` 分支保留历史用途。

```bash
git clone --branch main https://github.com/G-BALE-JJ/LLM.git LLM
cd LLM
git status -sb
# 本地改动提交并验证后：
git push origin main
```

GitHub 收录源码、四阶段测试、已选配置及两轮正式回归的紧凑 JSON/CSV/Markdown 报告。
`build/`、`install/`、`deps/`、历史工作区、大型张量与完整仿真日志留在本地。
新克隆需另行准备 SST core、DRAMSim3、Ramulator2 与 RISC-V 工具链后构建；
正式 prefill 的已选库/guest 哈希检查和历史物化参考检查仍严格保留，
需要提供配置中引用的本地参考数据，或使用驱动参数指定保留的参考结果。
独立克隆不会包含 `.git/legacy-experiments.git` 或 `test/history/` 的本地归档。
