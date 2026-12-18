# TileMC v0.2 单层 Prefill 流水和多核驻留复验

**建议将静态布局加紧凑页对齐作为标准管理器下的新研究对照。** 相比标准入口，七形状完整 TTFT 比值几何平均降低 9.75%，全部改善。S1024 从 5,177,065 降到 4,819,891 cycles。该策略未出现 DMA 页等待，未替换默认设置。启用另一种已有准入与时序配置后，联合方案加 N 窗重叠在 S1024 得到 4,732,590 cycles，仍有明显 DMA 页压力。两套管理器结果分开评价。

[逐形状总表](PREFILL_V02_SWEEP_20261218.csv) · [77 组实测](PREFILL_V02_RUNS_20261218.csv) · [配对效应](PREFILL_V02_EFFECTS_20261218.csv) · [Down 间隔](PREFILL_V02_DOWN_20261218.csv)

## 测试什么

1. 复现 [v0.2 基线](PREFILL_PROJECTION_BASELINE_20261218_ZH.md)，检查权重页对齐、静态编译和已有窗口重叠在新数值与时序下是否有效。标准组共 32 次，含 S1024 的 gamma 单独移址对照。
2. [已有映射落地策略](../experiment/persistent_policy.py)要求统一准入、QK 进展保护和 direct 时序。因此在另一套匹配配置内对照原路径、直达、布局及其组合，共 40 次，含 S512 和 S1024 的仅共享 B 映射对照。
3. S1024 增加 5 个同图 FFN 候选，测量限制驻留与伙伴信息的增量。

准确计数按[可执行矩阵](../experiment/static_prefill/v02_matrix.py)计算。七形状乘 11 个主策略，共 77 个逻辑点。S17 和标准宽度 S65 已对齐，各复用四个同图点，剩 69 个独立运行。另有 3 次诊断和 5 次 FFN 对照，总计 77 次。每个形状只用种子 11，没有按结果切换策略。

## 两套配置

固定 L1、decode=0、16 Worker、4 Manager、每核 64 TU，单份 A/B，64 KiB TE 私有 C、2 MiB LTCM、4 KiB 页、64 项目录、最多 8 段，1R/1W 各 256 B/cycle。其余参数见逐组 manifest 和 resolved_network。标准宽度 H2048、FFN8192、32 Q 头、8 KV 头，窄模型 H1024、FFN4096、16 Q 头、4 KV 头。S512 沿用标准入口 20 项 Attention 余量，其余为 16。每对同配置，未跨形状计算直接差值。

- **standard** 采用标准入口的准入与时序。**direct** 只切换到已存在的统一 SRAM 准入、QK 工作区保护、校准 direct 时序及对应显式几何。均使用原双波，未启用独立 split 分组，未改 TU、TE、LTCM、端口、控制器或同步依赖。direct 指管理器，dma 指 B 权重映射落地，两者分开。
- **page** 编译前将只读 lm_head 向前移动 2,048 B 到页首，把相邻 final.gamma 放到镜像末尾，保留 gamma 的节点与页内偏移。有效图仅增加 4,604 至 19,964 B 的地址范围，无运行时拷贝。其余张量位置不变。同步移动输入和独立参考，核验逆映射与空洞。8 KiB 的 LM 权重从跨三页变为跨两页。S1024 只移 gamma 为 5,214,921 cycles，同时对齐为 4,970,612 cycles。两者相差 244,309 cycles，实际地址变化也影响 DRAM 映射，不能全算作分片服务时间。
- **static** 使用现有离线编译器，平衡词表尾批，在适用形状打包 Gate/Up、按头打包 Q，并省去符合条件的冗余 RMS2 副本。未改变算子顺序。按图核对写入覆盖、读者和同形状 schedule.bin。该组是静态变换组合，内部各项未逐一消融。
- **dma** 启用 persistent_weights=2，含共享与合格非共享 packed B。**shared** 为 1，仅共享路径。仍经真实 HBM、NoC、LTCM 翻译与写端口，等待最后片段 ACK。映射读至多 8 笔，与其他 DMA 共用 16 笔额度。所有运行都核查 mapped_tiles、mapped_acks 和字节数，禁用未校准的绑定。
- **joint** 为 direct 下 static、page、dma 组合。**seam** 仅开启已有 GOLEM_REUSE_WINDOW_OVERLAP_N，允许满足条件的下一 N 窗与上一输出写回重叠。原单输出槽及最后 ACK 仍约束退出，未给 TU 新增上下文。**joint_seam** 为 joint 再加 seam。

## 完整单层 TTFT

请求准入到首 token 的 HBM 写 ACK 和所属 Manager 确认，包含末归一化、完整词表和 argmax，直接读取 performance.json。每 1,000 SST ticks 为 1 cycle。每行取相同输入。第三列相对第二列、第五和第六列相对第四列做同管理器比较。

|形状|standard|static_page|direct|joint|joint_seam|
|---|---:|---:|---:|---:|---:|
|S17|1,030,363|973,630|1,047,144|1,007,522|965,900|
|S64|1,346,953|1,083,943|1,400,597|1,123,961|1,103,821|
|S65|1,581,989|1,569,271|1,636,682|1,539,798|1,516,880|
|S65 窄|911,515|805,043|968,393|757,862|757,862|
|S256|2,050,659|1,830,579|2,166,989|1,776,732|1,757,526|
|S512|2,966,926|2,612,598|3,018,800|2,475,920|2,551,045|
|S1024|5,177,065|4,819,891|5,601,473|4,762,044|4,732,590|

- 标准配置仅页对齐平均降低 7.90%，仅 static 降低 2.00%，S256 的 static 单独退化 33,315 cycles。仅 seam 平均降低 0.64%，四胜两负一平。
- direct 内开启 dma 平均降低 7.10%。固定 dma 再加页对齐降低 8.59%。在这一背景加入 static 反而平均增加 0.30%，四胜三负。joint_seam 相对 direct 降低 15.59%，其中 seam 独立贡献平均降低 0.89%，五胜一负一平。不能将 15.59% 标为相对 standard 的收益。
- S1024 仅映射共享 B 为 5,110,361 cycles，扩展到非共享 B 后为 5,155,642 cycles，两者到 LM 首发的耗时均为 4,290,992 cycles。S512 对应 2,840,202 与 2,742,219 cycles。不能把共享路径的改善全归给 LM。

## 流水重叠和串行等待

[计时分析](../experiment/static_prefill/tu_analysis.py)按原生模式和 active K 校验。Projection K64 是 32 包、36 cycles，QK/PV 保留 Attention 契约。S1024 标准双波 Gate、Up、Down 的同窗典型启动间隔均为 118 cycles，平均分别为 159.82、157.62、151.54 cycles。

- S1024 标准组到 static_page，LM 首发前耗时 4,289,450 → 4,177,191，LM 跨度 886,360 → 641,469。Down 末退 4,048,624 → 3,926,691，LM 第一批最长写请求到 Worker 结束 265,428 → 15,298。TU 忙碌率 11.04% → 11.86%，逻辑 HBM 1,662,227,460 → 1,661,064,708 B，NoC 链路字节跳数 7,990,039,364 → 7,923,208,860。实际驻留路径读 228,806,656 → 229,388,032 B，平均占用 36.79% → 37.80%，采样已发布比例 17.70% → 18.19%。峰值 511 页不变，目录峰值 61 → 51。容量拒绝均 572，目录拒绝 71 → 0。
- S1024 direct 到 direct+dma，Down 同窗 B 较晚的次数 29,748 → 12,821。按 B 本地读 ACK 超过前次第一组完成、当前需求及 A 读三者最大值的正差求和，2,980,606 → 1,024,351 worker·cycles。该口径含可与第二组计算重叠的时间，不能直接换算 TTFT。旧 split+seam 的固定 125 cycles 分解不适用。
- S1024 joint 到 joint_seam，Gate、Up 跨 N 窗平均全空闲分别从 1,537.93、1,574.17 缩到 114.86、125.96 cycles。Down 跨 K 窗从 657.58 增至 679.60。LM 首发前耗时降低 53,543，末段跨度增加 24,088，全图降低 29,454 cycles。S512 首发前只降低 10,857，末段跨度却增加 85,982，TTFT 增加 75,125 cycles。写回请求区间包括暂存、传输和回包，本轮未重新采集逐事务 HBM 时序。
- S1024 joint_seam 的 DMA 页等待合计 640,901 worker·cycles。该数为重试相关计数，不是未完成的传输数。所有组都最终排空。标准 S512、标准加页对齐和标准加 seam，容量拒绝总计与可逐项归因的记录分别相差 16、16、19 次。非统一的 exchange 和 lookahead 存在绕过准入日志的调用，差额记为 unattributed。未将其分摊给特定任务。统一准入组强制完整闭合。

## 同预算驻留规划

仅在 S1024 单读者 direct+page+dma 上比较，固定原图、共享关系、地址和所有依赖。默认图第 9 至 16 对全部回写。按这一条校准轨迹离线规划，不向 SST 注入预测周期。每核保留前 6 对候选，禁用第 7、8 对资格，在后 16 个输出中选择两个 64 KiB 候选。cap 不选尾段，用于辨别额度影响。B3 固定第 9 对，B4 取持有时间最短者，B5 逐核按本地排空估计，B6 按两侧最晚本地完成联合规划。只使用原有写回和准入回退。模型受限于固定组和固定容量，本轮没有新的留出样本。

|策略|TTFT cycles|DMA 页等待 worker·cycles|晚段实际保留个数|末次 Down 退休|
|---|---:|---:|---:|---:|
|原始 direct+page+dma|4,903,403|609,976|0|4,070,409|
|cap|4,989,378|0|0|4,069,677|
|B3|4,907,244|267,775|32|4,052,545|
|B4|4,887,133|0|32|4,043,476|
|B5|4,949,166|46,349|32|4,054,738|
|B6|4,964,663|33,256|32|4,052,725|

B6 相对 B5 的末次 Down 退休提前 2,013 cycles，LM 首发前耗时减少 1,244，LM 跨度增加 16,774，尾部确认减少 33，合计多花 **15,497 cycles**。八组晚段跨度合计也增加 43,696 组·cycles。B4 在这组同预算比较中更快，且没有 DMA 页等待。它相对未限制资格的原始路径增加3,145,728 B 的逻辑 HBM 读写。当前证据支持把持有时间和需求 DMA 余量作为下一个模型的显式约束。B6 尚无稳定优势，不将它或任何单次最优策略改为默认。联合 DMA 的消费者驱动 B7 尚未实现，涉及运行时或硬件关键机制需另行审批。

## 验证与空间

[本机总表](../experiment/results/v02_pipeline_20261218_01/analysis/totals.json)覆盖 77 个唯一运行目录，662,260 个任务、605,781 项张量全部逐位通过。KV、首 token、控制与架构检查、映射落地及回执、每节点 HBM 排空、NoC 额度归还均通过。61,440 个 Down A 块按写 ACK、末读和关闭顺序核验。direct 组 192 笔单读者 Down C 保护全部兑现。标准配置按原来的 C 授权路径核查，不外推为相同的预保护保证。所有运行均检查每核分配与关闭相等、结束占用为零。保留[分组轨迹](../experiment/results/v02_pipeline_20261218_01/final/groups.csv)、[阶段统计](../experiment/results/v02_pipeline_20261218_01/final/operators.csv)、[晚段决策](../experiment/results/v02_pipeline_20261218_01/final/suffix_tasks.csv)和[逐核 LM](../experiment/results/v02_pipeline_20261218_01/final/lm_workers.csv)。

- 基线代码本地提交 96efe34。仿真复用 12 月 18 日冻结构建及网络库。libhybrid.so 为 `50cffc9430f67ac9e43f12b1480ce8076a5ce09d3adc83739d14e71bae8cb68b`。新运行器仅改变主机组织与证据保存。S512、S1024 标准控制的程序、参考、输出、驻留观测、任务、准入、事件和性能与已验收记录匹配。S17 首次元数据检查多枚举了一份主机 oracle 库，独立核对后补发完成标记。五份仿真库均未变化。
- 运行目录约 164 GiB，去除历史只读硬链接后本轮独占约 158.3 GiB。新输入、参考、计划和初始化节点可只读共享，四个输出节点为每组独立的稀疏文件。主机在内存中组装 HBM 做完整验证，保留覆盖驻留观测前的 assembled.json 哈希。使用不同分块方式[独立重组 77 次](../experiment/results/v02_pipeline_20261218_01/analysis/assembly_recheck.json)，结果全匹配。未删除、覆盖或归档历史及新实验原件。node_review.csv 仅为未执行的盘点。
- [回归记录](../experiment/results/v02_pipeline_20261218_01/tests.log)共 98 项通过。原 test_attention_concurrent.py 有临时 manifest 文件的 ResourceWarning。每次运行都使用 Hybrid 的广播、分发、回执及调度，跨仓库验证范围为 Projection 数值和 TU 完成时序，尚不含完整目标处理器成本。所有性能数字均是单层代理负载。

## 复现

从项目根目录运行。依赖本机已验收的 v0.2 构建和两份标准输入。全量重跑通常需约 160 GiB 新空间，另保留 400 GiB 余量。优先阅读上方 CSV。仅验证已有数据时直接用最后的审核命令，输出到新的目录。不要覆盖日志和未完成目录。

```bash
set -e
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=2
t=experiment/static_prefill
w=$(mktemp -d "$PWD/experiment/results/v02.XXXXXXXX")
for s in s17 s64 s65 s65-h1024 s256 s512 s1024; do
    python3 "$t/v02_l1.py" "$s:prepare" --work "$w"
done
python3 "$t/v02_layout.py" --work "$w" s64 s65-h1024 s256 s512 s1024
python3 "$t/v02_layout.py" --work "$w" --gamma-only s1024
python3 "$t/v02_static.py" --work "$w" s17 s64 s65 s65-h1024 s256 s512 s1024
python3 "$t/v02_static.py" --work "$w" --page s64 s65-h1024 s256 s512 s1024
python3 "$t/v02_matrix.py" list --work "$w"
python3 "$t/v02_matrix.py" run --work "$w" --jobs 3
python3 "$t/v02_audit.py" "$w/final" --work "$w" --jobs 4
python3 "$t/v02_matrix.py" summary --work "$w"
python3 -m unittest discover -s experiment/tests
```

需要指定用例的组装输出时，用以下命令在新目录中重建。新文件按稀疏方式写零页，可用空间至少要容纳完整逻辑长度。

```bash
PYTHONPATH=experiment python3 - <<'PY'
import hashlib,json,tempfile
from pathlib import Path
from run import assemble_nodes
p=Path('experiment/results/v02_pipeline_20261218_01/runs/s1024-standard')
meta=json.loads((p/'assembled.json').read_text())
data,h=assemble_nodes(p,meta['size'])
assert h==meta['sha256']
dest=Path(tempfile.mkdtemp(dir=p.parent.parent))/'output.bin'
with dest.open('xb') as f:
    for i in range(0,len(data),1<<20):
        block=data[i:i+(1<<20)]
        if block.strip(bytes(1)):
            f.write(block)
        else:
            f.seek(len(block),1)
    f.truncate(len(data))
print(dest,h)
PY
```
