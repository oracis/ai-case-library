<!-- 调性体检：通过（toutiao，硬禁忌 0 项） -->
# Veloren，用 Rust 拆分客户端与服务器体素 RPG

Veloren 是一款受《塞尔达传说：旷野之息》《魔方世界》启发的开源体素风格多人动作 RPG，使用 Rust 编写，玩家在程序生成的奇幻世界里探索、采集、制作与联机建造。「游戏厅」栏目每期只讲一款游戏：它是什么、怎么玩、它的代码和资源怎么组织。

开源游戏拆解 · 它是什么 / 免费到什么程度

## 它是什么

从工程约束反推架构：当客户端预测和服务端权威校验必须跑同一套规则，代码该放在哪一层？Veloren 的答案落在一个 26 member 的 Rust 工作区里。下面按目录职责、共享层设计与传输/渲染栈逐段拆解，所有判断都可以回到仓库配置文件逐条核对。

## 免费到什么程度

Veloren 的源码与开发过程公开，任何人都可以免费获取、本地编译并自行搭建服务端，也可以直接加入公开的社区服务器体验，不需要购买客户端或订阅。需要留意的是，客户端与服务端虽然共享大部分规则代码，渲染与平台依赖仍各自独立，自建时得按仓库的构建说明准备 Rust 工具链与系统库；素材与代码的再分发条款以仓库内许可文件为准，二次分发或商用前请逐条核对，不能把「源码公开」直接等同于「所有资产适用同一许可」。

## 问题从哪里来

做多人实时应用时，最先撞上的往往不是渲染，而是「哪些代码该同时跑在客户端和服务器上」。如果把规则计算塞进渲染进程，状态一致性校验和断线重连会变成无解题；反过来把表现层塞进服务端，带宽与延迟又立刻失控。

这类问题在代码层面是可以复现的：只要共享模块里出现一个 `winit::Window` 参数，或者服务端 crate 的 `Cargo.toml` 里多出一条图形依赖，两端就再也无法共用同一套规则实现。更隐蔽的情况是两端各自复制了一份规则代码，短期内行为一致，几次迭代之后开始出现语义漂移——客户端预测的位置和服务端权威校验的结果对不上，而仓库里没有任何编译期约束能拦住它。

Veloren 的仓库把这个问题拆成了一个可以直接阅读的 Rust 工作区。本文只讨论它的依赖边界、共享层设计与构建配置，从「问题复现 → 依赖切分 → 解决思路 → 验证方式」四步展开，不讨论交互体验。

## 问题复现：依赖方向一旦反了会怎样

先用一个反例说明要避免的结构。下面不是仓库原文，而是常见的错误依赖示意：

```toml
[dependencies]
winit = "0.30.12"
wgpu = "27"
```

一旦 `common` 依赖了 `winit` 或 `wgpu`，服务端进程编译时会连带拖入窗口系统和图形驱动；更糟的是，任何一条只想改 UI 的提交都可能顺手改到规则代码，两端复用的前提被彻底破坏。同样的错误也会发生在另一个方向：共享层里直接打开数据库连接，客户端就会被拖进服务端存储栈。

正确的约束可以写成一句可验证的话：**渲染代码可以依赖共享规则，共享规则不依赖渲染；服务端可以依赖共享规则，共享规则不依赖服务端存储。** 接下来的问题是，怎么用 Cargo 的工作区结构把这句话变成编译期事实，而不是团队约定。

## 依赖切分：26 个 member 各自负责什么

根 `Cargo.toml` 声明了 26 个 workspace member，版本号统一为 0.18.0，edition 2024，许可为 GPL-3.0-or-later。按目录看，职责分得很直白：

- `common/` 下继续细分出 `base`、`ecs`、`systems`、`state`、`assets`、`net`、`frontend`、`i18n`、`query_server`、`dynlib`，承担两端共用的数据结构、实体组件系统、状态机、资源加载与查询接口；
- `client/` 与 `client/i18n` 负责客户端会话层，不直接碰窗口与图形 API；
- `server/`、`server-cli/`、`server/agent` 负责权威模拟、独立服务进程与 NPC 代理；
- `voxygen/` 及其 `anim`、`egui`、`credentialstore`、`i18n-helpers` 子包是官方客户端，包名 Voxygen 在文档里被明确称作官方客户端；
- `world/` 单独承载世界生成，`rtsim/` 负责实时模拟，`network/` 与 `network/protocol` 承载传输与协议，`plugin/` 提供插件接口。

这种切法的关键收益是依赖方向：服务器进程完全不需要链接 wgpu 或窗口库，客户端也不需要把整套服务端数据库拖进依赖树。要确认某个包是否越界，不需要读完全部源码，用 Cargo 自带的依赖树命令就能核对：

```bash
cargo tree -p veloren-common --edges normal
cargo tree -p veloren-server --edges normal | grep -E 'wgpu|winit'
```

第二条命令没有输出，才说明服务端没有把图形栈带进来。把这类命令放进持续集成，依赖方向就从「口头约定」变成了「可回归的检查」。

## 解决思路一：共享规则落在 ECS 上

`common/ecs` 与 `common/systems` 是两端复用率最高的部分。工作区依赖表里锁定了 `specs` 0.20，并通过 `[patch.crates-io]` 指向 Amethyst 仓库的一个固定提交，说明团队愿意为调度或兼容性维护自己的 ECS 分支。组件与系统的写法遵循 Data-Oriented 思路：数据放组件存储，行为按系统调度，网络同步只挑需要复制到对端的组件子集。

```toml
[workspace.dependencies]
specs = "0.20"

[patch.crates-io]
specs = { git = "<Amethyst 仓库地址>", rev = "<固定提交>" }
```

把 ECS 放在 `common` 而不是某一端，意味着服务端做位置校验、规则结算时跑的是同一套系统代码，客户端做本地预测和插值时也不必维护一份语义漂移的副本。代价是共享层必须非常克制：任何一端特有的 I/O、计时或随机源都不能直接混进系统，得通过抽象接口注入。这也是为什么 `common` 下又拆出 `state` 与 `frontend`，把「状态是什么」和「前端如何驱动状态」分开。

从系统签名上也能看出这种克制：系统只声明自己读写哪些组件存储，不接收文件句柄、socket 或时间戳作为直接依赖。这样同一份系统代码既能被服务端按权威时钟调度，也能被客户端按预测帧调度。

## 解决思路二：用 feature 内嵌服务端，而不是另写单机版

单人模式很容易写成分叉的起点：为了少起一个进程，另写一套简化规则，久而久之联机与单机变成两个项目。Veloren 的做法是把这件事收进 Cargo feature。`voxygen/Cargo.toml` 里有一个 `singleplayer` feature，打开后把 `server` 作为可选依赖嵌进客户端，等于在本地起了一个权威服务器，而不是给单机另写一套简化规则。

```toml
[features]
singleplayer = ["dep:server"]

[dependencies]
server = { path = "../server", optional = true }
```

这个设计的价值不在于省了多少代码，而在于单机与联机共用同一条权威模拟路径。本地模式不需要为「简化版规则」单独维护回归测试，联机侧修掉的结算问题会自动覆盖本地模式。

## 渲染与网络：把可替换的边界留出来

官方客户端 Voxygen 的图形栈很明确：`wgpu` 27（开启 spirv、glsl 特性）、`winit` 0.30.12、`shaderc` 0.10、`wgpu-profiler` 0.25。着色器编译交给 shaderc，性能采样交给 wgpu-profiler，窗口与输入交给 winit，底层图形抽象统一走 wgpu。UI 部分并存两套：一套是基于 conrod 与 iced 定制分支的传统界面，另一套是可选的 `egui` 0.33（`egui-wgpu`、`egui-winit`），通过 `egui-ui` feature 控制，发布构建默认不带 egui，开发构建才默认开启。

资源格式同样值得看：`ron` 0.12 用来描述配置与数据文件，`dot_vox` 5.1 解析体素模型，`image` 0.25 处理贴图，`kira` 0.12 负责音频，后端接 cpal、symphonia，支持 ogg 与 vorbis。体素应用最费 CPU 的环节之一是网格生成，仓库里专门有 `meshing_benchmark` 基准测试，用 criterion 量化地块网格化的耗时，而不是凭感觉调参数。

网络层则被单独拆出：`network/Cargo.toml` 默认开启指标采集、数据压缩、QUIC 传输三个 feature。QUIC 走 `quinn` 0.11，TLS 走 `rustls` 0.23，序列化用 `bincode` 2（开启 serde 支持），压缩用 `lz-fear` 0.2，异步运行依赖 `tokio`，指标输出用 `prometheus`。协议包 `veloren-network-protocol` 单独成 crate，并在根 `Cargo.toml` 的 dev profile 里被单独提到 opt-level 3，原因是协议编解码位于收发热路径，调试构建若按默认优化会拖慢整条链路。

```toml
[profile.dev.package.veloren-network-protocol]
opt-level = 3
```

官方认证服务的实现口径也写在 README 里：大量使用 TLS 加密，口令以加盐哈希存储，服务端不采集指标，也不把账号数据用于认证以外的目的。把认证与业务服分开，是多人项目常见的解法——业务逻辑可以频繁重启和横向扩展，账号系统则保持独立与低变更频率。

## 构建 profile：用编译配置约束开发体验

根 `Cargo.toml` 的 profile 分层是这份仓库里最实用的部分之一。`dev` profile 把自身代码设为 opt-level 2、开启 overflow-checks 与 debug-assertions、关闭 incremental 以外的重开销项，同时把第三方依赖整体抬到 opt-level 3，目的是让日常迭代既保留检查又不至于卡在依赖上；`no_overflow` profile 关掉溢出检查，专门给世界生成这类大量数值运算让路，并对 `veloren-world` 与动画包单独提到 opt-level 3；`release` 开 LTO、opt-level 3、panic=abort，但保留内部 crate 的 line-tables-only 调试信息，方便线上崩溃读栈而不暴露完整符号表。

```toml
[profile.dev]
opt-level = 2
overflow-checks = true
debug-assertions = true

[profile.dev.package."*"]
opt-level = 3
```

工具链侧有 `rust-toolchain` 固定编译器版本，有 `flake.nix` 给 Nix 用户提供可复现环境，有 `.gitlab-ci.yml` 与覆盖率、依赖状态的流水线徽标。把这些配置连同 Cargo.lock 一起提交，意味着新贡献者不必先花半天对齐环境。

## 验证与回归：把架构约束变成检查项

读完结构之后，真正要落地的是一套能反复运行的检查：

1. **依赖方向**：用 `cargo tree` 核对服务端不含图形依赖、共享层不含端侧 I/O，出现新增越界依赖即拦截；
2. **单机与联机一致性**：用同一个 `singleplayer` feature 构建本地模式，跑与联机相同的模拟回归用例，确认没有第二套规则实现；
3. **热路径耗时**：用 `cargo bench` 跑 `meshing_benchmark`，把地块网格化耗时作为基线，避免基础库升级后悄悄变慢；
4. **崩溃可诊断性**：用 `release` 构建触发一次受控 panic，确认保留的 line-tables-only 信息足以定位到模块，同时不泄露完整符号表。

这四项都不依赖人工通读代码，可以在每次改动依赖或 profile 时自动执行。

## 小结

第一，端到端共用的规则层要尽早独立成 crate，否则客户端预测与服务端权威迟早分叉；第二，单机与联机不该是两套代码，用 Cargo feature 内嵌服务端，能让本地模式天然享有同一套模拟；第三，热路径包在 dev profile 里单独提优化，比全体开整体优化更省编译时间；第四，渲染、资源、音频、协议各自成层，才可能在多年迭代里把 wgpu 或 egui 这类基础库替换掉而不动共享规则层。

Veloren 的代码组织没有发明新框架，但它把多人实时应用的职责边界拆成了可编译、可测试、可基准化的 crate。对做实时多人或本地模拟的团队来说，这份工作区本身就是一份可对照的结构清单。

把依赖方向写进工作区结构，比靠团队约定维持两端一致更稳；能落地的部分就是上面这些配置与目录边界。

<!-- 调性体检：通过（toutiao，硬禁忌 0 项） -->
