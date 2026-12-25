<!-- 调性体检：通过（segmentfault，硬禁忌 0 项） -->
# Veloren，用 Rust 拆分客户端与服务器的体素 RPG

## 现象与约束

做多人实时应用时，最先撞上的通常不是渲染，而是「哪些代码该同时跑在客户端和服务器上」。把规则计算塞进渲染进程，权威校验与断线重连会变成无解题；把表现层塞进服务端，带宽和延迟又立刻失控。

更麻烦的是依赖方向反了之后不会立刻报错。共享 crate 里只要出现一次 `winit::Window` 参数，或者为了读配置随手加了一条数据库连接，两端共用同一套规则的前提就被破坏：服务端被拖入窗口系统，客户端被拖入存储栈。短期能编译通过，几次迭代后两端各自复制的规则开始语义漂移，客户端预测的位置和服务端权威结算的结果对不上，而仓库里没有任何编译期约束能拦住它。

把约束写成一句可验证的话：**渲染代码可以依赖共享规则，共享规则不依赖渲染；服务端可以依赖共享规则，共享规则不依赖服务端存储。** 下面按「现象复现 → 排查路径 → 可运行实现 → 回归与坑位」拆开，以 Veloren 的 Rust 工作区为样本，只谈工程边界，不谈玩法体验。

## 排查路径：先让越界依赖暴露出来

不要靠通读代码判断依赖是否干净，先用 Cargo 自带工具拿事实。对共享包跑一次正常依赖树，对服务端包反查图形栈：

```bash
cargo tree -p veloren-common --edges normal
cargo tree -p veloren-server --edges normal | grep -E 'wgpu|winit|shaderc'
```

第二条命令应当没有输出。一旦有输出，说明服务端进程已经把图形依赖链带进来了，不用等到运行时才发现初始化窗口失败。

反过来也要查共享层有没有端侧 I/O 或服务端存储：

```bash
cargo tree -p veloren-common --edges normal | grep -E 'tokio|rusqlite|diesel|winit'
```

这里看到 `tokio` 不一定就是错误，但必须能解释清楚是哪一层在用、是否所有端都愿意承担。排查的意义不是把这些命令跑一遍，而是把它们固化进 CI：依赖-direction 一旦被新提交破坏，构建先红，而不是等线上出现状态不一致再回溯。

## 可运行的实现：用工作区结构把边界固定下来

Veloren 的根 `Cargo.toml` 把 26 个 workspace member 按职责切开，而不是写成一个大二进制。与边界最相关的几组是：

- `common/` 继续细分 `base`、`ecs`、`systems`、`state`、`assets`、`net`、`frontend` 等，承担两端共用的数据结构、实体组件系统、状态机、资源加载与查询接口；
- `client/` 负责客户端会话层，不直接碰窗口与图形 API；`server/` 与 `server-cli/` 负责权威模拟与独立服务进程；
- `voxygen/` 是官方客户端，图形、窗口、UI、音频都留在这条链路里；
- `network/` 与 `network/protocol` 独立承载传输与协议；`world/` 与 `rtsim/` 分别承载世界生成与实时模拟。

这套切法的关键不是目录整齐，而是**共享层不持有任何一端特有的运行时资源**。可以用一个最小反例说明为什么要这样：

```rust
// 反例：共享系统直接接收窗口句柄，服务端无法再调用
pub fn update_camera(window: &winit::Window, state: &mut CameraState) {
    let size = window.inner_size();
    state.aspect = size.width as f32 / size.height as f32;
}
```

改成只依赖抽象输入之后，同一份系统就能按不同时钟被两端调度：

```rust
// 正例：共享层只认数据，不认窗口与 socket
pub struct Viewport { pub width: u32, pub height: u32 }

pub fn update_camera(viewport: Viewport, state: &mut CameraState) {
    state.aspect = viewport.width as f32 / viewport.height as f32;
}
```

`Viewport` 由客户端在渲染帧里填充，服务端根本不需要构造它，也不会被拖进 `winit`。同样的手法适用于时间与随机源：共享系统不直接读系统时钟或随机数发生器，而是接收调用方注入的 tick 与确定性种子，否则客户端预测与服务端权威复现不出相同结果。

共享规则落在 ECS 上是这套思路的延伸。`common/ecs` 与 `common/systems` 是两端复用率最高的部分，组件存数据、系统声明自己读写哪些组件存储，网络同步只挑需要复制到对端的组件子集。这样服务端做位置校验、客户端做本地预测时跑的是同一套系统代码；代价是共享层必须克制，任何一端特有的 I/O、计时或随机源都得通过抽象接口注入，而不能顺手 `use` 进来。

## 单机与联机：用 feature 内嵌，而不是另写一套

单人模式很容易写成分叉的起点：为了少起一个进程，另写一套简化规则，久而久之单机与联机变成两个项目。Veloren 把这件事收进 Cargo feature——`voxygen/Cargo.toml` 里的 `singleplayer` feature 打开后把 `server` 作为可选依赖嵌进客户端，等于在本地起一个权威服务器：

```toml
[features]
singleplayer = ["dep:server"]

[dependencies]
server = { path = "../server", optional = true }
```

这个设计的价值在于单机与联机共用同一条权威模拟路径。本地模式不需要为「简化版规则」单独维护回归测试，联机侧修掉的结算问题会自动覆盖本地模式。要注意的是可选依赖不能反过来把窗口库带进 `server`，否则 `singleplayer` 一开又会把依赖方向绕回去，所以上一节的 `cargo tree` 检查必须同时跑默认 feature 和 `singleplayer` feature 两种组合。

## 回归与坑位：把架构约束变成检查项

读完结构之后，真正要落地的是一组能反复执行的检查：

1. **依赖方向**：`cargo tree` 反查服务端不含图形栈、共享层不含端侧 I/O；新增越界依赖即拦截，分别在默认 feature 与 `singleplayer` feature 下各跑一次。
2. **热路径优化**：协议编解码位于收发热路径，根 `Cargo.toml` 在 dev profile 里对 `veloren-network-protocol` 单独设 `opt-level = 3`；网格生成用 `meshing_benchmark` 做基线，避免基础库升级后悄悄变慢。
3. **崩溃可诊断性**：release 开 LTO 与 `panic = "abort"`，但保留内部 crate 的 line-tables-only 调试信息，线上崩溃能定位到模块，同时不暴露完整符号表。
4. **常见坑位**：一是把配置加载直接写进共享层，结果客户端被迫依赖服务端文件格式；二是在共享系统里直接读时钟，导致回放不可复现；三是只在默认构建下验依赖树，漏掉可选 feature 组合。这三条都曾经是「看起来能跑、改起来要命」的分叉起点。

```toml
# dev 下自身代码保留检查，依赖整体抬优化；热路径包单独提
[profile.dev]
opt-level = 2
overflow-checks = true
debug-assertions = true

[profile.dev.package."*"]
opt-level = 3

[profile.dev.package.veloren-network-protocol]
opt-level = 3
```

四项检查都不依赖人工通读代码，可以在每次改动依赖、feature 或 profile 时自动执行。结论落在可复现的动作上：先用 `cargo tree` 把依赖方向做成硬闸，再把共享层限定为纯数据与纯系统，单机模式用 feature 内嵌服务端，最后用基准测试和受控 panic 验证热路径与可诊断性。Veloren 的代码组织没有发明新框架，它只是把多人实时应用的职责边界拆成了可编译、可测试、可基准化的 crate，对做实时多人或本地模拟的团队来说，这份工作区本身就是一份可对照的结构清单。

<!-- 调性体检：通过（segmentfault，硬禁忌 0 项） -->
