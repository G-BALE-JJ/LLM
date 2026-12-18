# TileMC v0.2 FP16 Projection 基线

2026-12-18。标准 `experiment/run.py` 和 TU 组件默认采用 TileMC v0.2 FP16 Projection。A/B 每包两 lane，FP32 乘积按偶、奇 K lane 分别累加，原有 FP32 C 作为偶 lane 的初值，块末用 FP32 合并。跨 K Tile 与窗口的 C 保持 FP32，模型 Projection 最终写回编码为 FP16。完成延迟按 `peTiming.def` 计算。旧数值及旧时序入口供显式对照和旧 oracle 回放。Hybrid QK/PV 沿用既有 attention 契约。

基底为 `RISC-V-CIM-Manycore-SST` `cc1b45431f0b3687fb8e9a0bd968bbfefd046c92`。复验在两边分别从源码构建并运行 SST 模型，基底工程工作树和安装均保留。两边使用相同的 FP16 面板。数据包括抵消、FP16 最小次正规数和奇数 K 包的屏蔽 lane。对拍记录每次 TU 完成的 FP32 C、最终 FP16 编码和原生启动到完成的周期。Native 描述符的写回 ABI 是 FP32，实际 C 也通过 fusion 写出文件复核。

## 跨仓库 GEMM 对拍

| K 面板 | 每面板包数 | 原生完成延迟（cycles） | 通过路径 |
| --- | --- | --- | --- |
| 3 + 3 | 2 + 2 | 6 + 6 | 两边 Native TE 描述符，LLM Hybrid 标量和 SIMD |
| 17 + 17 | 9 + 9 | 13 + 13 | 两边 Native TE 描述符，LLM Hybrid 标量和 SIMD |
| 64 + 64 | 32 + 32 | 36 + 36 | 两边 Native TE 描述符，LLM Hybrid 标量和 SIMD |
| 128 + 128 | 64 + 64 | 68 + 68 | 两边 Native TE 描述符，TU 容量为 128 |
| 64 + 3 | 32 + 2 | 36 + 6 | 两边 Native packed TU，LLM Hybrid 标量和 SIMD |

基底 5 组共记录 20 次原生 MV 完成和 1,280 个 FP32 C 位模式。LLM Native 全部匹配。标准 64 宽的 Hybrid 标量和 SIMD 各匹配 16 次完成和 1,024 个 FP32 C 位模式，含经过既有 C 读写端口保存、清空并恢复后的累加。4 组 Native TE 描述符的实际 fusion C 写出也逐位匹配。8 种 Native PE 模式的已有独立 CU 测试在两个源码树下均通过。所有时间使用 MV 启动到 TU 完成的区间，基底与 Hybrid 的广播、数据搬运和调度各走自身实现。[跨仓库证据](../experiment/results/projection_v02_baseline_verify_20261218/alignment_verified/comparison.json)

FP16 编码单独用 Python IEEE binary16 实现校验。LLM 的 640 个 Native 结果和每种 Hybrid 路径的 512 个结果全部匹配该参考。基底旧转换函数在指数为 −25 时提前返回零。两个定向 GEMM 输出的 FP32 C 在两边同为 `0x33002000` 和 `0xb3002000`，基底的 FP16 辅助函数编码为 `0x0000` 和 `0x8000`，LLM 按最近偶数编码为 `0x0001` 和 `0x8001`。中点本身和低于中点的反例两边均编码为零。基底 Native v0.2 的实际 FP32 写出与 LLM 对齐。

## 单层 Prefill 复跑

复跑全图用标准配置，固定 1 层、`decode=0`、4 Manager、16 Worker、H2048、FFN8192、32 个 Q 头、8 个 KV 头和种子 11。沿用上轮已验证的新契约输入及独立 oracle，分别在真实后端复跑 S512 和 S1024。TTFT 从请求准入到首 token 的 HBM 写回 ACK 且 Manager 收到完成，包含最终 RMSNorm、LM Head 和 token 写回。1,000 SST ticks 为 1 cycle。

| 形状 | TTFT（cycles） | 逐位通过 | 首 token | TU 发射数 |
| --- | ---: | ---: | ---: | ---: |
| S512 | 2,966,926 | 7,249 / 7,249 | 38477 | 7,813,760 |
| S1024 | 5,177,065 | 26,705 / 26,705 | 94533 | 15,825,536 |

两个形状的程序、golden、输出、驻留观测、任务轨迹、请求事件、性能和 TU 利用率文件与上一轮 v0.2 运行逐字节一致。KV、架构检查、Down C 窗口衔接、DMA 归还和 HBM 排空均通过。90 项 Python 回归和 3 项 Native SST 回归通过。[全图复验](../experiment/results/projection_v02_baseline_verify_20261218/prefill_verification.json) · [Python 回归](../experiment/results/projection_v02_baseline_verify_20261218/python_tests.log) · [Native SST 回归](../experiment/results/projection_v02_baseline_verify_20261218/native_tests.log)

本次 LLM 隔离构建 SHA-256 为 `47c16daba0e7c3da3b827e2324878092eb0979d09faa5c61a19c0e957046d75c`（libgolem.so）和 `50cffc9430f67ac9e43f12b1480ce8076a5ce09d3adc83739d14e71bae8cb68b`（libhybrid.so）。[S512 构建证据](../experiment/results/projection_v02_baseline_verify_20261218/s512/provenance.json) · [S1024 构建证据](../experiment/results/projection_v02_baseline_verify_20261218/s1024/provenance.json)

## 复现

```bash
cd /data/jjgong/LLM
work="$PWD/experiment/results/projection_v02_baseline_replay"
prior="$PWD/experiment/results/projection_v02_l1_20261218"
mkdir -p "$work"
export HYBRID_BUILD_DIRECTORY="$work/build"
export LD_LIBRARY_PATH="/local/packages/dramsim3:$PWD/deps/ramulator2-2.1${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
python3 experiment/build.py
python3 test/golem/compare_projection_gemm.py \
    --reference /data/jjgong/RISC-V-CIM-Manycore-SST \
    --llm-build "$HYBRID_BUILD_DIRECTORY" --out "$work/gemm_comparison"
for n in 512 1024; do
    python3 experiment/run.py --prompt "$n" --layers 1 --decode 0 --compact-artifacts --down-trace \
        --source "$prior/s${n}_v02_source" --out "$work/s${n}" || exit 1
done
```

[原始实验目录](../experiment/results/projection_v02_baseline_verify_20261218/)保留完整日志、配置、程序和 HBM 镜像。[上一轮数值与时序配对](PREFILL_PROJECTION_TU_ALIGNMENT_20261218_ZH.md)记录采用此契约前的对照。
