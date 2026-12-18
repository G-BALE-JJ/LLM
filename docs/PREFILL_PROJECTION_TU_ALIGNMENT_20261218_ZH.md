# 单层 Prefill Projection 与 TileMC v0.2 对齐

2026-12-18。标准 `experiment/run.py` 单层 Prefill，4 Manager、16 Worker、H2048、FFN8192、32 Q 头、8 KV 头、词表 128,256、种子 11、`decode=0`。真实内存后端为 Merlin、Directory、MemController 和 Ramulator2。TTFT 从请求准入到首 token 写回 ACK 且所属 Manager 收到完成，覆盖最终 RMSNorm、全词表 LM Head 和 token 写回。1,000 SST ticks 为 1 cycle。

## 全图结果

| 单层形状 | 旧数值、旧时序 | 新数值、旧时序 | 新数值、新时序 | TTFT 变化 | 每组逐位通过 | 首 token |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| S512 | 2,958,879 | 2,958,879 | **2,966,926** | +8,047（+0.27%） | 7,249 / 7,249 | 38477 |
| S1024 | 5,232,674 | 5,232,674 | **5,177,065** | −55,609（−1.06%） | 26,705 / 26,705 | 94533 |

表内时间均为 cycles。六组全部通过 KV、首 token、架构和资源清账。固定旧时序后只切换数值契约，两种形状的任务与请求事件逐字节一致。新旧 oracle 在 QKV、Wo、Gate/Up/Down、最终 RMSNorm 和 logits 上出现位级差异，两形状的贪心首 token 一致。[六组汇总](../experiment/results/projection_v02_l1_20261218/summary.json) · [S512 oracle 差异](../experiment/results/projection_v02_l1_20261218/s512_oracle_numeric_differences.json) · [S1024 oracle 差异](../experiment/results/projection_v02_l1_20261218/s1024_oracle_numeric_differences.json)

- S512 切换时序后，LM Head 提前 22,490 cycles 派发，LM 首发到最后一个 LM 回执的跨度延长 30,530 cycles。LM 最晚回执 Worker 从 14 变为 6，其两批从末次 MV 完成到 Worker 结束合计由 282,030 增至 311,826 cycles。末段回执到首 token 增加 7 cycles。
- S1024 的 LM Head 提前 44,163 cycles 派发，LM 跨度缩短 11,452 cycles，末段回执到首 token 增加 6 cycles。
- 各形状的 TU 发射数分别固定为 7,813,760 和 15,825,536 次。Projection 发射分别占 7,666,304 和 15,268,480 次，原生完成时间均从 64 cycles 缩短到 36 cycles。全阶段 TU 忙周期利用率分别由 16.505% 降至 9.395%、由 18.902% 降至 11.041%。
- 六组各核对了 2,048 个 Down A Tile 的写入、末读和关闭。S512 每组核对 1,008 个 Down C 窗口衔接，S1024 每组核对 2,032 个。S512 的 C 随 peer A 准入申请，S1024 经 `peer_window_c` 单独申请，所有观测的 C grant 都早于所属 Down 的 Worker 启动。运行结束时每核 LTCM 帧清零，DMA 落地申请与归还配对，四个 HBM 节点队列均排空。

| 形状 | 逻辑 HBM 读 B，旧 → 新 | 逻辑 HBM 写 B，旧 → 新 | LTCM 平均占用，旧 → 新 | LTCM 页 / 目录拒绝，旧 → 新 |
| --- | ---: | ---: | ---: | ---: |
| S512 | 1,075,181,056 → 1,075,394,048 | 37,079,556 → 37,243,396 | 31.02% → 30.49% | 392 / 2 → 409 / 1 |
| S1024 | 1,615,522,304 → 1,615,284,736 | 47,180,292 → 46,942,724 | 36.98% → 36.79% | 572 / 100 → 572 / 71 |

2026-12-17 的 split+seam 历史结果为 S512 2,591,850 cycles、S1024 4,527,610 cycles。该组采用离线 joint+role 图、4 段 LTCM、RTL allocator 时序和 split+seam 调度。当前标准入口使用 8 段 LTCM 及标准排程，TTFT 变化以本轮同构建对照为准。[历史配置与结果](PREFILL_TU_L1_20261217_ZH.md)

## 数值与 TU 事件

Projection 权重和输入在进入既有 TU 时已经由 FP16 解码。标量路径复用基底 CU 的两 lane 归约，宿主 SIMD 按相同顺序并行执行独立输出。FP32 partial-C 先作为偶 K lane 初值，两 lane 的 FP32 部分和在每个 K Tile 末尾合并。跨 Tile 和跨窗口沿用 FP32 C 的写出与恢复，最终 Projection 写回才编码成 FP16。TE 的广播、输入分发、端口竞争、反压和完成回执沿用现有路径。基底参考为 `cc1b454`。QK/PV 沿用原 float 数值路径和标准满宽 64 cycles。Native 描述符仍走已有 packed A/B 与 raw C，描述符完成后释放全阵列精度选择。

FP16 原生 MV 启动到完成的延迟为 `ceil(active_K / 2) + 4` cycles。K3 为 2 包、6 cycles，K64 为 32 包、36 cycles。K128 直接用容量为 128 的 Native TU 复核为 64 包、68 cycles。标准 Prefill 的 TU 宽度为 64，逻辑 K128 在该图上按两个 K64 Tile 执行。基底独立点积的启动间隔能力为 `P+1`，实际重发射仍由现有单份操作数上下文及 TE 回执决定。

[定向数值反例](../test/golem/unit/projection_alignment_test.cpp)同时区分逐步 FP16、单链 FP32 与双 lane FP32。基底和当前实现逐位同为 `0x3f802800`，最终半精度为 `0x3c01`。将该非零 C 保存并恢复后执行带屏蔽 lane 的 K3 尾块，两份实现同为 `0x00000000`。[标量及 SIMD 小图](../experiment/results/projection_v02_l1_20261218/small_interface.log)均通过 121 个张量与 KV 的逐位校验，覆盖 Prefill 加一步 Decode。[独立尾 K GEMV](../experiment/results/projection_v02_l1_20261218/gemv_k67_n129/validation.json)以 K67、N129 复核 LM Head 使用的同一流式 GEMV 路径，原生事件为三个 K64 和三个 K3，全部完成。[Native 测试](../experiment/results/projection_v02_l1_20261218/native_tests.log)使用本轮隔离库验证 8 种精度的 packed 数据、K 尾块和逐 TU 完成，另验证普通 TE 描述符的数值与纯时序模式。[Python 回归](../experiment/results/projection_v02_l1_20261218/python_tests_final.log)共 89 项。

## 复现

每个形状的三组共享逐字节相同的程序镜像、输入、任务图、存储计划和网络参数。两份新数值组共用同一个独立 golden 文件，旧数值组用旧 oracle。运行器读取 `--source` 的数值契约，旧图回放需显式选择 `--projection-contract legacy-fp16`。

```bash
cd /data/jjgong/LLM
export LD_LIBRARY_PATH="/local/packages/dramsim3:$PWD/deps/ramulator2-2.1${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
work="$PWD/experiment/results/projection_v02_l1_replay"
mkdir -p "$work"
export HYBRID_BUILD_DIRECTORY="$work/build"
for n in 512 1024; do
    python3 experiment/run.py --prompt "$n" --layers 1 --decode 0 --compact-artifacts --down-trace \
        --out "$work/s${n}_v02" || exit 1
    python3 experiment/run.py --prompt "$n" --layers 1 --decode 0 --compact-artifacts --down-trace \
        --source "$work/s${n}_v02_source" --projection-timing legacy \
        --out "$work/s${n}_v02_old_timing" || exit 1
    python3 experiment/run.py --prompt "$n" --layers 1 --decode 0 --compact-artifacts --down-trace \
        --projection-contract legacy-fp16 --out "$work/s${n}_legacy" || exit 1
done
```

[运行目录](../experiment/results/projection_v02_l1_20261218/)保留原始逐节点 HBM 输入与输出、完整汇集输出、golden、SST 日志、逐组的 `provenance.json`、[源码补丁](../experiment/results/projection_v02_l1_20261218/source.patch)和[复核脚本](../experiment/results/projection_v02_l1_20261218/audit_runs.py)。隔离构建源码基准为 `3562377a669e33f838479abe9ad568c0684d785f`。库 SHA-256 为 `d725ebd03f1c8b79713e11d9bc9a8d9aed7ea177394e89dd0d870f9d50c9f022`（libgolem.so）和 `ada7470269c166a625dcc7accc9ab1ecb5f2717c27f194289b28a321c6f2fe91`（libhybrid.so）。`--compact-artifacts` 保留完整 TU 事件及专门启用的 Down 操作数事件。LM 段内的 HBM 事务级归因需要完整资源轨迹。
