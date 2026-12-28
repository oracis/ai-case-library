<!-- 调性体检：通过（tencentcloud，硬禁忌 0 项） -->
# The Human Box，用 Rust 写一场文明模拟

The Human Box 是一个跑在浏览器里的文明沙盒：部落从石器时代演化到计算机时代，自己发明语言、文化、战争，一代代把知识传给下一代；核心模拟用 Rust 写成、编译到 WebAssembly，整个在世界在设备本地跑，不上传任何数据。本文只拆它的工程结构：这类模拟的 tick、决策、性能与确定性是怎么设计的。

## 先说清楚：它是什么形态

它是一个开源的模拟工程：仓库里是 Rust 模拟内核（`crates/sim-core`）、一个 Web 前端（React/Vite + 用 xipjs 的 WebGL2 像素地图）与 Electron 桌面壳，另有一个无 I/O 的 headless 二进制用来跑基准与对照。MIT 许可，语言以 Rust 为主。你可以直接开浏览器玩（thehumanbox.com），也可以自己 `pnpm` + `wasm-pack` 构建一份本地世界。

公开快照（2026-12-25 更新）：215 个 star、24 个 fork、6 个公开 issue，仓库创建于 2026-05-07。它不是一个只画图的小玩具——文档里写了下 800×400 的格子、10 种生态、45 个时代、约 5000 种可执行动作。

## 一个 tick 里发生什么

模拟的核心入口是 `Simulation::tick`，按固定顺序跑九个部分：记账与策略目标 → 血统聚合 → 文明 pass → 季节与物理 → 旱灾、疫情与天气 → 农场 → 每 300 tick 一次的缓慢世界演化 → 动物 → 最后是每个活着有机体各自的回合。

一个有机体的回合被切成 12 个阶段模块：setup（记下本 tick 的生命值 / 盘点亲缘与敌对）→ threats（感知环境）→ decide（选动作）→ act（执行）→ vitals（饥饿、渴、冷、感染）→ ageing → bonds（关系与奖励）→ learning（强化更新 + 与亲缘分享知识）→ routines（喂哺、教系、迁移、发明）→ pairing（求偶与繁殖）→ mortality（死亡与悼亡）。跨阶段活下来的值集中放在 `OrgFrame` 里——阶段只绑定自己需要的那几个，改完再写回。这种「一阶段一模块」的拆法，让每个 tick 的改动可以落到一个小文件而不牵一发动全身。

## 领域怎么切：12 个 domain 与 adapters

`crates/sim-core/src/sim/` 下按功能分文件夹：people、health、tribes、culture、knowledge、economy、settlements、farming、transport、war、nature、wildlife、divine。每个 domain 持自己的规则与状态——状态就是 `Simulation` 上的一个字段，比如 `sim.war`、`sim.economy`。

四条硬规则把边界钉死：

- 状态私有：`health::Sickness`、`economy::Belongings`、`transport::Travel` 都是 `Organism` 的字段，只有各自 domain 能读。
- 除了少数共享底座（hasher、tiles、日历），domain 不引用自己文件夹之外的东西。
- 每个 domain 在 `ports.rs` 里只声明自己需要的 trait（如 Patients、Healing、Chance、News），拿到的只有自己的状态加这些 trait——**从不拿整个 `Simulation`**。
- 唯一同时看到两侧的是 `sim/adapters/` 的按 domain 一个文件；端口在编译期解析、运行时零开销。`crates/sim-core/tests/domains.rs` 把这几条写成了测试：谁越界，测试红。

这类「领域边界」在游戏模拟里很少被当回事，通常三五个文件之后就长成一团。把边界变成可编译检查的事实、再让测试来守，是这个仓库最值得照抄的一层。

## 决策与学习：Q 表、四步回溯、部落习俗

一个人怎么决定做什么？

1. **感知**（perception）：观察周围，拼出一个情况字符串 key（饥饿、渴、最近的食物与水、附近亲缘、庇护、危险……）。这是 Q 表的状态。
2. **可用动作**：动作 ID 空间固定为 6144，其中不到 5930 的按范围分发、由 band 表按时代、年龄、地点、资源与资格门控；5930 到 6143 是自带定义的注册动作。`band_table`/`base_bands` 把门控算成位掩码，`eligibility` 用 `ctx_bits` 评估。
3. **选**（choose_action）：先满足生存需求，再做 epsilon-greedy 的学到的 Q 值，加上新奇种子与指令。选定的方向变成 **intent**（目的、目标、到了做什么、追多久），后面每个 tick 无论醒着还是休眠都沿着它追；到达即唤醒这个人做下一次决定。
4. **执行 → 学**：动作返回奖励，Q-learning 带一个**四步的有限回溯（trace）**，把延迟回报按衰减权重回过给最近的状态-动作对——文档明说这不是神经网络，也不是精确的 Watkins Q(λ)，只是一个短程信用分配的启发式。

还有一个巧妙的公有层：**部落习俗（customs）**。一个人一生只有几百次清醒选择，自己填不平表——部落共享一张和感知分组同键的表，每个成员的结果都汇进去；没亲身经历过的情况，按部落的值来（自己的经验仍优先）。分出去的 band 拷贝一份，部落死则习俗跟着没。

## LOD 与粗粒度时间：只算醒着的人

一个世界几千人，全跑完整回合撑不住。这个仓库的处理分三层：

- **Awake**：完整跑 12 阶段。典型 tick 上约 **3%** 的人醒着——身处需求（饿、渴、伤、病）、在水里或车上、靠战场、被玩家命令，或刚做完一个 intent。
- **Dormant**：短回合，把 intent 或 routine 推进一步，或重复手头的活，只做维护；不感知、不做学到的选择。
- **粗粒度时间**：安窜区域的定居者每步一个休眠回合，而不是每 tick 一个。一个区域是一个镇，或 32-tile 的村落。步长 8 tick 起，区域安窜 120/600/1800 tick 后依次升到 16/32/64。飞行、过路、出门的例外照常按 tick 算。

文档还留了代价记录（64 个种子对照）：**无仓庣的人从单 tick 移到 8-tick 步，饥饿翻倍**；**一步内的活重复封顶在 8，技能分掉到最多 40%**。这两个教训说明：省算力的步长不能拍脑袋，得拿同一批种子去对比。

## 确定性：同一种子，每台机器同一个世界

这个仓库对确定性的要求是：同一个 seed，在每台机器、native 与 WebAssembly 构建之间给出同一世界。落到四条约束：

- 模拟用自种子的 RNG、固定顺序；增删一次 draw 会改变其后一切。
- 不用 `HashMap`/`HashSet` 的迭代序——除非用代码已有的固定 FxHasher 且顺序不可能影响结果。
- 浮点比较与累加用**固定顺序**，不要为了简化算术去改四舍。
- 模拟里无墙钟时间、无线程、无全局可变量。

再加一个 `crates/headless`：同一引擎、无 I/O，用于 `--sweep-seeds` 做种子扫、`--profile` 做测量，和 CI 的性能闸。确定性与可测性这件在游戏里常被放弃的事，在这里被做成了可回归的工程检查。

## 5000× 的大步：stride 与 beat 记账

游戏可调到 5000×。到顶速时引擎不再每 call 跑一个 tick——一个 call 把世界推 **256 tick**（`Simulation::stride`），文档说 5000× 的产出约为原先 10 倍。

难点在那些不为每 tick 跑的系统。仓库的做法是 `beat` 记账：系统数**大步里的节拍**，而不是直接 `tick_count % period`（有了 stride 之后，多数阶段永远落不上）。周期短于大步的系统每 call 跑一次；每 tick 会摇的机率（雨、旱、病浪）在大步整体机率上摇一次；顶速时每个人每 512 tick 取一次完整回合。

还有一条诚实记录：大步模拟与正常速度不是逐位相同（109 个种子的对比里 raced 与 normal 的死人、活人数字略有差异）；于是有快进就明确记录差异。这种「先把差距量出来，再决定能不能接受」的态度，比藏起来强。

## 前端渲染：Worker 里的 WASM + 60Hz 精灵

Web 客户端把 WASM 版模拟放在一个 Worker 里跑（自己帧解码和运行时控制）；渲染用 xipjs（WebGL2）。渲染驱动是两档节拍：driver 30Hz，`rebuild` 约 10Hz（模拟帧或 UI 变化时写精灵数组），`animate` 每显示帧（插值、行走帧、深度排序）60Hz。

有两处细节值得记：

- 人、动物从类型化数组写出来，精灵一次烘焙进 atlas 页；暂停时引擎催睡（`isSettled`），**暂停世界零开销**。
- 遮挡：建筑、茅屋、树各自在自己的图层上画在行走者之下，于是近镜头时按 y 排序、与地面的交线键控再画一份拷贝（id 为 -1，拣选时忽略）。总览镜头就把它丢掉——那里人只是点。

## 上手要付的成本

- 想玩：直接开 thehumanbox.com 就行；桌面版也有安装包（目前未签名，macOS 需要对隔离属性做一次处理）。
- 想改代码：要 Rust stable、`wasm-pack`、Node 24 与 `pnpm`；`make install`、`make wasm`、`make client` 三条命令起一个本地世界。想跑模拟服务端，则在 `apps/server` 下 `cargo run --release`。
- 想贡献：`docs/ARCHITECTURE.md`、`DEVELOPMENT.md` 与 `ADDING_ACTIONS.md` 写了「加一个动作 = 一个文件加一行」的口径，CI 会跑 release 模式的测试。

## 基本信息

- 一句话简介：浏览器里的文明沙盒，Rust 到 WebAssembly，同一种子可重放
- 语言 / 许可 / 平台：Rust（前端 TypeScript） / MIT / 浏览器 + Electron
- 快照：215 star、24 fork、6 个公开 issue（2026-12-25 更新）
- 源码：https://github.com/1homsi/thehumanbox
- 站点：https://thehumanbox.com

## 版权与免责

- 每一条的源码许可证以各自仓库为准，二次分发与商用前请逐条核对
- 本文只介绍项目与代码，不托管任何文件
- 收录项目版权归各自作者所有；你是作者且不希望被收录，可以联系删除

<!-- 调性体检：通过（tencentcloud，硬禁忌 0 项） -->
