# Prefill 静态调度与控制开销审计

**状态（2026-12-16）**　按本轮决定，Vanadis 逐任务调度成本暂缓接入。当前继续比较固定硬件 SST 的纯 Prefill 数据路径，保留已有隔离测量供后续接手。没有在主图中补填人为延迟。下方“后续接手”列出恢复工作所需的具体证据。

## 前端、运行时和目标 CPU 的分工

1. 项目自研的 Python 离线编译器原型读取任务图，输出二进制任务、依赖、驻留和交换计划。[Program](../experiment/program.py) 生成初始任务和独立参考值，[Replay](../experiment/replay_pipeline.py) 提供冻结输入，本轮的 [Compiled](../experiment/static_prefill/compiler.py) 在最终图上变换并调用 [plan](../experiment/dataflow_plan.py) 重新生成计划。它不生成 RV64 指令。主机编译时间不在 TTFT 内。
2. SST 的 hybrid.Driver 用宿主 C++ 维护任务图与调度状态。数据搬运、执行单元、端口、NoC、ACK 和 LTCM 分配服务已进入主图。处理器读取描述符、查就绪队列、计算准入和登记回包的工作仍有缺口。
3. 下文的 RV64 代码由交叉 GCC 编译，在 Vanadis 另行运行，输入来自已完成实验的事件与预检轨迹。现有 Guest 只提交和等待整条请求。把各 Manager 软件完整地移到目标 CPU 或以实测校准的模型接入仍是独立任务。

本轮沿用现有硬件。编译器在请求前决定任务归属、拓扑序、输入输出地址和驻留候选，运行时继续用现有分配器决定物理页、段和 Handle。禁用差量描述符、Persistent 绑定和新增提前分配路径。组合实验只调用上轮已有开关。计时从请求准入到首 token 写回 ACK 且所属 Manager 收到完成，1,000 SST ticks 为 1 cycle。主机准备、SST 墙钟时间和数值校验时间单列。

## 哪些操作已有实现

|路径|现有数据和状态|容量、仲裁和完成语义|证据边界|
|---|---|---|---|
|Guest → RoCC → Driver|Guest 传预装槽 0 和长度 8，WAIT 传 token 1。RoCC 保存 command、response 和 submitted/active/completed 状态|一条未完成命令，链路每段 1 cycle。WAIT 在完成事件到达后回复|仅支持整请求。找不到逐对象申请、容量快照读取、Handle 回包、清账或逐任务派发的 Guest 指令|
|编译器 → 调度器|每任务 40 个 64-bit 字，按 320 B 预装。任务表、后继列表、剩余依赖、就绪集合和组信息由 SST 宿主维护|现有循环扫描 Worker 就绪集合，检查 TE/SFU 通道和共享权重组。Copy 和 KV commit 占两通道。GEMM 允许按既有 Tile 规则提早启动|预装表及查找、跨 Manager 依赖同步没有目标指令和片上存储映射。离线分析文件不进入设备|
|Manager → Worker|每个 Manager 管理连续四个 Worker。普通派发的 tensorPayload 为完整任务 320 B，主通道完成没有附加 payload，SFU 完成携带 8 B 任务号|由真实 GlobalMemory 端点、Merlin 网格和回执传递，收到完成后退休。模型另外计入 sizeof(ControlTransportMessage) 和可变数据|sizeof 受宿主 ABI 影响。NIC 背压时 send_retry_queue 排队，后续重试。此容器和 Driver inbox 没有独立的硬件深度证明，不能将主机结构大小当成已综合协议|
|软件 → 每 Worker LTCM Manager|RTL 一笔请求头含 reserve/progress/new 三个 5-bit 计数、first_dma、mode、10-bit 页余量和 7-bit 目录余量。描述符为 22-bit 字节数、4-bit 段限制、3-bit 用途、64-bit 扩展句柄、1-bit 借页。最多 16 条|请求、描述符和授权均有 valid/ready。授权返回 3-bit 状态与最多 16 个 64-bit Handle。direct 单页新建为 8 cycles，II 9 cycles，复合请求按实际路径执行|SST 调用 reserveDetailed，能计分配器服务与拒绝。RTL 的 available_pages、borrowable_pages、available_entries、progress_pending 输出没有通到 Guest 的可执行读口|
|Handle → LTCM|2 MiB/Worker，512 个 4 KiB 页，72 目录项，每项最多 4 段。软件 Handle 高位标记、35-bit 代号、7-bit 目录索引、21-bit 对象内字节偏移|pin 用 64-bit Handle 和 22-bit 长度，翻译 II 1 cycle，最多 64 笔 pin。每段返回 21-bit 物理地址和 22-bit 长度。跨段逐片提交，末片 ACK 后 unpin。close 不等于物理回收|free_frame、free_directory 标识回收。跨 Worker 禁止解引用对方 Handle。每 Worker 72 个 64-bit Handle 已需 576 B，每 Manager 四个 Worker 至少 2,304 B，另需计数、在途状态和映射表|
|TE、SFU、DMA → 共享本地存储|1R/1W，每方向 256 B/cycle，2 cycles 基础服务，单请求最多 4,096 B，本地队列深度 64|端口忙或翻译失败时重试。TE 使用 64 个 TU 与原有 64 KiB 私有 C。SFU 使用原 64 KiB 行缓冲和 256 KiB staging|本轮是原 local_access_model 默认 legacy 端口模型。没有启用另一个 banked 模型，不能据此声称测到了物理 bank 冲突|
|数据搬运|每 Worker 16 个 DMA 在途额度，4 KiB 页轮转到 4 个 HBM 节点。Direct read 共用原额度，另限最多 8 个直接读|本地排队的 DMA 保持原额度。映射按实际行列步长切片，不跨 HBM 页，读等落地和本地取数，写等最终回包。共享权重占四个 8 KiB 槽，源端本地读、NoC 和接收端本地写均计时|网格 4×6，链路 512 GB/s、交叉开关 1,024 GB/s、本地 NIC 256 GB/s、HBM NIC 512 GB/s，72 B flit，128 KB 缓冲。按实际 send_bit_count 另计端点字节与路由链路字节跳数，均与逻辑 HBM 字节分开|
|Down 进展|同一 Worker 的单读者 A 首窗 256 KiB。32 块 C 共 512 KiB，现有 TE 私有 64 KiB，保护请求为 448 KiB 即 112 页和 1 项|首窗在授权后才允许写。保护中保留需求 DMA 进展，只准先于 Down 完成的私有 B、临时 C 与共享槽借页。未归还时 Claim 返回页不足。第二窗失败按末读 ACK 回收复用|双读者计划按实际路径申请两个目标，失败回退。层间和跨 Worker 顺序由读写依赖、共享组和回执建立|

代码入口包括 [Guest](../software/native/apps/prefill_guest.cpp)、[RoCC](../src/sst/elements/golem/hybrid/prefillRoCC.h)、[任务选择、派发与回收](../src/sst/elements/golem/hybrid/hybridRuntime.cc)、[端点发送](../src/sst/elements/golem/globalmemory/globalmemory.cc)、[DMA](../src/sst/elements/golem/hybrid/networkMemory.h)、[共享权重](../src/sst/elements/golem/hybrid/weightShare.h)、[RTL](../experiment/rtl/ltcm_manager/ltcm_manager.sv)、[分配器](../src/sst/elements/golem/ltcm/ltcmManager.cc)、[分段与 ACK](../src/sst/elements/golem/ltcm/ltcm.cc)、[网络及本地端口](../experiment/real_config.py)。direct 既有标定范围见[原时序报告](LTCM_SINGLE_PREFILL_20261215_ZH.md)。本轮没有更改 RTL 或分配器时序。

## 提前窗口到底花在哪里

在原采样开关下追加只读 window_checks.csv。记录实际判断时刻、普通空闲页、尚未借出的保护页、空闲目录、关闭及可回收项、下一项回收页数、累计回收、按角色的目录与页数。关闭项与实际立即可用空间分开，快照中的 closing_handles 是仍在关闭的句柄。数据只供事后审计，不回流调度。

S1024 原 FFN 候选两层的 32 次早期预检中，偶数 Worker 全部为 64 普通空闲页、112 空闲保护页、54 空闲项，奇数 Worker 全部为 80、112、56。偶数 Worker 多出的 16 页为两个各 4×8 KiB 的共享权重区。两者都满足目录下限。只有奇数 Worker 达到 64 页窗口加 16 页 DMA 的预检门槛。实际提交的余量仍为 1 页、1 项，未修改为 16、16。预检失败与分配器拒绝分别统计。

[RV64 预检内核](../experiment/static_prefill/window_cost.c)从真实 trace 读出窗口地址、消费者、回收量、空闲表和返回 Handle。使用现有 [Vanadis CPU 配置](../experiment/prefill_guest_config.py)的 1 GHz 单核、32 KiB 八路统一 L1、64 B 行、32 MiB 简化内存。每个 Manager 独立回放其四个 Worker，另外回放整批。预热一次，以 33 遍与 1 遍差分，校验授权数。按每次决策计，四组的 CPU 计数为 162.00–163.12 cycles，rdcycle 差分为 161.31–162.44 cycles，约 42.75 条退休指令、14.95–15.07 次 load 发射、5.64 次 store 发射。包含读取快照、初始化本地状态、预算判断和记录 Handle。尚未包含外设快照获取、逐对象请求和回包、检查前的就绪集合扫描、失败后的重新唤醒、与其他调度工作交错。计数只刻画这段可执行软件。没有插入到 TTFT。

## 派发开销与结论适用范围

[事件回放内核](../experiment/static_prefill/dispatch_cost.c)按每个 Manager 真实 dispatch/retire 次序串行处理四个 Worker 的两条通道。同周期先退休再派发，逐次核对占用、Worker 和任务号，重复派发或错误退休会导致校验失败。events 组只读取任务索引和所有者并记账，full 组再把 40 个 64-bit 字逐一写入目标内存，unrolled 组对同一代码启用编译器循环展开。完整数据来自仿真图，所有访问均在独立 Guest 地址空间。以 rdcycle 测复放区间，SST 累计的指令、分支和访存统计还包含进程起止开销。

各 Manager 独立串行处理所属四个 Worker，表中取四个核各自实测周期的最大值，单位为 cycles。最后一列 straight 显式要求编译器将 40 个字全部展开，保留所有 64-bit 读写。四种实现都使用对应任务图的同一份事件顺序。

|S1024 任务图|最忙核的任务数|events|full|unrolled|straight|
|---|---:|---:|---:|---:|---:|
|direct|14,265|2,668,130|17,360,244|12,865,856|6,640,770|
|分散拼接|13,497|2,497,200|16,238,627|12,016,079|6,233,732|
|直接写|12,985|2,391,708|15,517,145|11,424,209|5,803,936|

逐字循环与编译器自动展开两种实现的服务需求都超过原数据路径 TTFT。全展开明显降低了处理成本。分散拼接使各 Manager 的任务数接近，直接写减少 2,048 条派发和 655,360 B 描述符 payload。测量不含任务就绪搜索、跨 Manager 依赖传递、发包、设备寄存器写或分配器事务。此实验没有提供新的硬件队列或 ISA。任何一个回放值都不能视作普适下界，也不能与全图延迟直接相加。正式硬件性能需要补足 Manager 侧目标执行、元数据存储、设备访问、并发和重试时序，并重新验证全图。此处保留 direct 对照，所有结果仅在注明的比较边界内成立。

[预检证据](../experiment/results/prefill_static_dynamic_20261216_01/cost/) · [派发证据](../experiment/results/prefill_static_dynamic_20261216_01/dispatch/) · [预检入口](../experiment/static_prefill/cost.py) · [派发入口](../experiment/static_prefill/dispatch_cost.py)

## 后续接手

- 先确定 Manager CPU 型号、频率、程序存储和数据缓存、每个 Manager 是否独占一核，以及共享元数据通过哪个真实端口读写。不要把当前单核独立回放等价为四核无争用运行。
- 定义就绪计数、在途任务、对象版本、末读者和物理回收回执如何进入目标软件。逐笔对齐正常、保护、借页、拒绝、回退和重试。分开量化指令、访存、等待响应与可重叠周期，测量四个 Worker 同时就绪时的队列等待和处理峰值。
- 先核实能否仅通过既有接口闭环。需要新寄存器、ISA、FIFO、额外端口或控制状态机时，先说明必要性、替代方案、资源和验证计划并报批。获批后才进入 RTL、并发和反压测试、综合、1 GHz STA、延迟与 II 测量、逐周期对照和整图复核。
- 与 direct、static、joint 三组分别做关闭开关轨迹回归和启用后的匹配全图实验。保留原来请求边界，同时单列 Guest 提交到 WAIT 返回边界。用完成事件驱动控制流，禁止把平均值乘任务数直接加到 TTFT。比较首次可用时间、Worker 阻塞、状态存储高水位与数值正确性后再判断是否更新基线。

从项目根目录执行以下命令可在新的空目录复测现有隔离证据。需要本机 SST、Vanadis、MMU、memHierarchy、交叉工具链和原有任务与预检轨迹，不依赖 HBM 节点镜像。该命令不会改变主图模型。

```bash
base=experiment/results/prefill_static_dynamic_20261216_01
next=$(mktemp -d /tmp/llm-control.XXXXXXXX)
python3 experiment/static_prefill/cost.py "$base/runs/s1024-ffn" "$next/cost" --groups all 0 1 2 3
ln -s "$PWD/$base/runs" "$next/runs"
python3 experiment/static_prefill/dispatch_cost.py "$next" s1024-direct s1024-spread s1024-inline --modes events full unrolled straight
```
