# Persistent Prefill 持久化执行与驻留

**仅供探索，撤回性能基线建议。** S1024 的 8,918,115 cycles 使用了每次句柄绑定 1 cycle 的假设，未充分计入查找、匹配和差量描述符编解码开销。功能验证通过，但无法据此确认 10.15% 的实际加速。后续仍以 direct 的 9,926,012 cycles 为对照。

## 同构建全图探索结果

|形状|原 direct，cycles|完整组合，cycles|节省 cycles|降幅|HBM 读写变化 B|
|---|---:|---:|---:|---:|---:|
|S17|1,342,548|1,292,377|50,171|3.74%|+124,288|
|S64|1,670,977|1,579,629|91,348|5.47%|−570,880|
|S65|2,559,725|2,429,592|130,133|5.08%|−988,800|
|S65 窄|1,365,255|1,315,677|49,578|3.63%|−194,560|
|S256|3,185,728|3,015,935|169,793|5.33%|−576,000|
|S512|4,823,057|4,386,510|436,547|9.05%|−1,777,664|
|S1024|9,926,012|8,918,115|1,007,897|10.15%|−33,939,456|

14 组全图通过共 151,038 项张量逐位比对、KV 精确比对、架构、分配、落地和保护清账。相同形状的两版共用原输入与 oracle。核对 111 个公共文件以及各形状 program。关闭持久化后，七组 direct 的任务时间戳、准入、分配、占用、DMA、performance.json 和原始任务字段均复现历史归档。S17 独立入口关闭分片观测后任务轨迹与跟踪版一致。

[配对表](../experiment/results/persistent_prefill_20261215/final/pairs.csv) · [指标](../experiment/results/persistent_prefill_20261215/final/summary.csv) · [构建](../experiment/results/persistent_prefill_20261215/final/builds.csv) · [回归核对](../experiment/results/persistent_prefill_20261215/final/logs/disabled.log)

### S1024 收益及代价

|全图区间|direct cycles|完整组合 cycles|节省 cycles|
|---|---:|---:|---:|
|Embedding|35,448|31,352|4,096|
|两层 Attention|3,991,957|3,388,684|603,273|
|两层 FFN|4,986,715|4,665,218|321,497|
|末段|911,892|832,861|79,031|

用残差完成里程碑分隔互不重叠的区间，各区间可有并发算子。正排队从 56,384,732 降至 41,192,269 task·cycles，服务总量从 158,605,352 降至 149,159,928 worker·cycles。TU 实际计算利用率从 19.89% 到 22.14%。累计等待和服务时间存在重叠，不能直接加到 TTFT。HBM 读取减少 33,595,392 B，写入减少 344,064 B。LTCM 平均占用从 43.59% 到 44.50%，采样的已发布驻留从 22.41% 到 23.20%。已发布比例不包含所有空闲工作区，也不代表每个驻留字节都被再次使用。

- Q 复用 7,184 次。全部 QK 启动到 TE 捕获 Q 的 p95 从 756 降至 306 cycles，就绪到捕获从 1,181 降至 672 cycles，就绪到退休从 1,464 降至 967 cycles。Q 作为首个矩阵请求且走 HBM 的次数从 4,575 降至 750，相关分片从 292,800 降至 1,500。7,183 项 QK 直接使用已有操作数，完整组合中只有 1,521 项仍有首矩阵请求。
- 复用 41,891 次 Attention 暂存空间、46,781 次输出空间、128 次 FFN 工作区。18,368 次主执行通道差量派发减少 4,441,088 B 描述符数据。528 个共享组的主 worker 免去 1,610,612,736 B 重复本地写。301,696 个整块权重共 2,471,493,632 B 经管理器映射直达已分配槽，ACK 数逐 worker 匹配。这些复用存在交集，不能逐项相加估算净流量。
- DMA 单页申请从 709,686 降至 95,556，管理器忙等待从 14,430,929 降至 11,652,636 worker·cycles。峰值目录从 67 降至 58 项，目录和分段拒绝分别从 5、65 降至 0。页拒绝次数含重试，从 1,038,550 增至 1,123,405。发生过分配阻塞的需求落地等待 p95 从 83 升至 198 cycles，翻译反压从 788,855 增至 1,410,130 次。样本构成随整块权重退出一般落地队列而变化。两版各 32 个 Down C 承诺逐项满足保护、首块写 ACK、C 授权、首次启动顺序。
- 仍需关注落地尾延迟和翻译反压。自适应决策使用已知的剩余读者和当前空闲页、目录与保护状态。未实现跨全部张量的全局最优调度器。单个 worker 仍按真实完成消息推进，未新增常驻硬件线程或额外存储端口。

[阶段表](../experiment/results/persistent_prefill_20261215/final/stages.csv) · [延迟分布](../experiment/results/persistent_prefill_20261215/final/latency.csv) · [分片](../experiment/results/persistent_prefill_20261215/final/fragments.csv) · [本地资源](../experiment/results/persistent_prefill_20261215/final/resources.csv) · [Down C](../experiment/results/persistent_prefill_20261215/final/claims.csv) · [拒绝归因](../experiment/results/persistent_prefill_20261215/final/pressure.csv)

## 比较口径

目标是减小更精确的管理器时序带来的性能损失。历史单步 S1024 为 9,148,646 cycles，旧 RTL 在 1 GHz 未过时序，仅作为参考。性能选择使用同构建的 direct。纯 Prefill 从请求开始到首 token 写回且所属管理器收到完成确认。每 1,000 SST ticks 对应 1 cycle。采用相同程序、调度、权重、输入、独立 golden 及物理资源。完整请求另有最后排空。

2 层、16 workers、H2048、FFN8192，窄模型 H1024、FFN4096。每 worker 2 MiB LTCM，1 读 1 写，各 256 B/cycle，4 KiB 页、72 项、4 段。保持原来的 64 TU、TE 私有 C、4 个 B 槽、16 个 DMA 额度及 HBM/NoC 配置。所有结果来自 SST 真实后端。没有改动分配器 RTL、SST 管理器、单页 II 9 cycles、翻译 II 1 cycle 或浮点舍入规则。控制器依据[上一轮验证](LTCM_SINGLE_PREFILL_20261215_ZH.md)校准。本轮的软件控制开销仍有建模假设，未对整机做门级签核。

## 持久化对象和时序

1. [Q 和工作区](../src/sst/elements/golem/hybrid/persistentPrefill.h)。每 worker 管理软件至多记录 24 个空闲句柄，其中至多 8 个保留 Q 内容，正式组合设置 4 个。只保留地址、维度、步长、用途、大小、句柄和时间等元数据。Q 的有效载荷留在首个 QK 使用的 A 工作区。仅匹配同 worker、相同不可变 RoPE Q 视图且后续仍有读者时允许复用。新读者仍通过原 TE 输入端口完成读操作。所有其它空闲对象只复用存储，重新写入后才能消费。Attention 复用 QK/PV 私有 A、B、C 和末读确认后的输出，FFN 复用 Gate/Up 的 B、C、共享槽。跨任务 Gate/Up 输入复用与 Down C 保护沿用原策略。
2. [预留和释放](../src/sst/elements/golem/hybrid/hybridRuntime.cc)。对大小、用途精确匹配的对象先标记候选。未命中的描述符仍由原管理器做真实预留，只有整笔成功后才取出空闲句柄，遇到失败可直接回收。保留对象照常计入目录、页和物理访问竞争。每个绑定计 1 cycle 软件服务，同 worker 串行，与未命中分配取较晚完成时间。只在任务退休或完整读者集合结束后重新绑定。支持扩展的输出组不参与复用。保护生效、等待必需工作区、压力升高或切换阶段时停止新增保留或释放空闲对象。Down C 及需求 DMA 的保护条件保持不变。
3. [持续执行上下文](../src/sst/elements/golem/hybrid/persistentDescriptor.h)。沿用主执行通道现有的最近一次完整任务寄存器。前一任务退休后，管理器从已知前驱描述符生成差量，包含前驱编号、变化字段位图与变化数据，经原控制 NoC 传输。接收端按前驱编号重建，并检查字段和 worker。另一路 SFU 保留完整描述符。每次仍做依赖、准入、传输、完成和退休检查。节省的是控制负载和重复预留，未假设一次发射即可无代价执行整条链。
4. [Q 布局](../experiment/persistent_policy.py)。RoPE 已按 head 产出连续行。HBM 写入及所有 Q 读取在原地址范围内按 head、行、列排列。对 S1024 整块 Q，原先跨 64 行的 128 B 请求可合并为两个对齐的 4 KiB 分片。尾块按实际页边界拆分。LTCM 仍按逻辑视图工作。输出收集阶段只用物理 HBM 输出做逆置换，然后验证逻辑张量。运行时不读取 golden 或验证副本。
5. [持久化落地页和 DMA](../src/sst/elements/golem/hybrid/networkMemory.h)。保留上限 8 页，空闲 1,024 cycles 后归还。自适应模式在保护生效、可用页少于 32 或可用项少于 6 时不保留空闲落地页，在可用页少于 128 或可用项少于 16 时最多保留两页，并对 Q、工作区复用采用对应压力限制。阈值是实验策略。独立测试了需求中剩余分片少者优先、等待 256 cycles 后恢复队列优先的策略。正式组合保留原需求优先和轮转。写等待 HBM ACK，读等待本地取数 ACK。禁止隐式额外暂存。
6. [共享权重与 FFN](../src/sst/elements/golem/hybrid/weightShare.h)。主 worker 用自身 B 槽作为共享权重源。主 worker 明确指定槽位，远端请求在此之前等待。复用槽前要求本地已消费、远端已有完整的读确认且网络接受发送，远端消费者仍需本地写 ACK。共享组完成仍等待所有成员归还。按原有满块布局直接落入目标槽时，使用原有 16 个 DMA 额度中的最多 8 个直接读取额度，经过真实 handle 翻译和本地写端口，最后一个分片 ACK 后才允许读 B。尾块或需要重排的数据仍走普通路径。过去撤回的权重路径开关保持禁用。

## 诊断与验证

- [拥塞测试](../experiment/tests/ltcm_fragmentation.cc)在队列深度 1、基础延迟 200 cycles 的单写端口上提交一个 4 KiB 本地写和两个 4 KiB DMA 写。按每拍 256 B 计算下界为 648 cycles。实测 654 cycles，418 次落地反压重试，验证两页原非零数据全部被覆盖、阻塞写数据正确且分配与翻译清账。该测试使用受控 simpleMem 响应端。正式全图走 Merlin、Directory 和 Ramulator2。
- 基线 QK 最慢的 438 个首读样本均为 Q 从 HBM 读取。平均取得最后完成分片前的 516.45 cycles 可按相同请求分成窗口满 309.12、分配器忙 206.32、入队间隔 1 cycle，其余拒绝为 0。窗口满与忙是同 worker 的发射状态，包含前序分片和并发请求的影响。对已命中 Q 且 K 也就绪的任务，整个矩阵请求可以省去。比较全部 8,704 个任务时以 worker 启动至 TE 实际捕获 Q 为准，省去的矩阵请求不填零延迟。
- [首轮探索](../experiment/results/persistent_prefill_20261215/pairs.csv)中，单独长期保留 DMA 落地页增加 143,454 cycles，单独优先接近完成的 DMA 增加 36,793 cycles。单独保留 Q 节省 119,249 cycles，单独改变 Q 布局节省 118,922 cycles，单独复用 Attention 工作区节省 462,721 cycles，单独复用 FFN 工作区节省 20,077 cycles。各项互相影响，不能累加。这轮关闭功能时空闲页的 close 端口顺序有细微差异，仅用于筛选。
- [五种配置、七种形状筛选](../experiment/results/persistent_prefill_20261215/v3/pairs.csv)中，S1024 单独映射权重为 9,462,136 cycles。复用 Attention 工作区、主执行通道描述符及共享 B 槽并映射权重为 9,024,224 cycles。完整组合去掉权重映射为 9,156,283 cycles。加入映射后为 8,918,115 cycles。S65 窄模型的无映射组合更快，选择统一策略以完整七组对照为依据。
- 第一版缩减落地池时倒序释放，改变了 close 端口顺序。S17 任务 503 多等 1 cycle，S65 筛选版对照为 2,548,802 cycles。单变量修复后七个形状的正式基线完全恢复，开启完整策略的七组任务轨迹与筛选阶段一致。此前各轮仅供诊断，文首报告最终复跑。
- [端口验证](../experiment/results/persistent_prefill_20261215/final/logs/port-1.log) · [49 项测试](../experiment/results/persistent_prefill_20261215/final/logs/tests.log) · [C++ 测试](../experiment/tests/persistent_prefill.cc) · [复查脚本](../experiment/persistent_prefill/verify.py)

## 复现

从 LLM 根目录运行。单组入口默认开启完整组合，使用 `--control` 切换到同一 direct 硬件配置。保留用户原有标准模型入口。七组配对脚本复用冻结输入，缺失时从独立模型生成。新目录需要与输入在同一文件系统，SST 的 MPI 需要本机套接字。

```bash
python3 experiment/prefill_persistent.py --prompt 1024 --out experiment/results/new-persistent --compact-artifacts --qk-fragments
python3 experiment/prefill_persistent.py --prompt 1024 --out experiment/results/new-control --compact-artifacts --control
bash experiment/persistent_prefill/reproduce.sh experiment/results/new-matched
```

仅复核已有最终归档可运行以下命令。

```bash
python3 experiment/persistent_prefill/report.py --require-pairs
python3 experiment/persistent_prefill/verify.py
python3 experiment/persistent_prefill/compare_disabled.py
```
