<!-- 调性体检：通过（tencentcloud，硬禁忌 0 项） -->
# Xonotic，DarkPlaces 驱动的开源 FPS

先看一眼它的仓库：Xonotic 不是「一个游戏仓库」，而是把引擎、运行时数据、QuakeC 游戏逻辑和地图包分开维护的一组工程。顶层 `CMakeLists.txt` 用六个 `subproject` 把各块拼起来，每一块都能用环境变量单独关掉。这种分层决定了它怎么编译、怎么改游戏逻辑、怎么在不改引擎的前提下换内容包。本文只讨论公开仓库里能逐条核对的构建配置与目录契约，不猜内部实现，也不谈操作手感。

## 它是什么

Xonotic 是一款竞技场风格的开源第一人称射击游戏，官方 README 对自己的定位是「arena-style first person shooter with crisp movement and a wide array of weapons」，授权为 GPLv3+，并明确写明「is and will always be free and open source」。仓库主站是 GitLab，GitHub 上的仓库是镜像（README 原文写明「The repositories on GitHub are mirrors of GitLab's unless specified otherwise」）。

它有意思的地方不在玩法介绍，而在构建边界：引擎来自 DarkPlaces 分支，游戏逻辑用 QuakeC 写在独立的数据仓 `xonotic-data.pk3dir` 里，赛道地图又通过单独的 `update-maps` 目标从构建服务器拉取。三个部分的发布节奏和改动权限都不一样，工程上必须先弄清谁依赖谁。

## 零成本到什么程度

源码、数据、构建脚本全部公开，任何人都可以免费获取、自行编译、离线运行或自建服务器，不需要购买客户端，也没有订阅门槛。README 给出 stable release 与 beta autobuild 两套来源，并特别提醒：stable 与 autobuild 携带的源码包比完整 git clone「lighter」，编译前先按 wiki 准备工具链即可。

「零成本」的代价落在构建与维护上：它不提供一键安装包，Linux 下要自己跑 CMake 或 Make；地图包默认由 `DOWNLOAD_MAPS=ON` 对应的 `update-maps` 目标从构建服务器下载，离线环境要提前备好资源；二次分发与商用前仍要逐条核对 GPLv3+ 及仓库内 COPYING、CONTRIBUTING 的许可条款，不能把「源码公开」直接等同于「所有素材适用同一许可」。

## 顶层构建入口：六个 subproject 与可裁剪开关

`xonotic/xonotic` 根 `CMakeLists.txt` 声明 `cmake_minimum_required(VERSION 2.8.12 FATAL_ERROR)`，定义了 `subproject(id name)` 函数：先检查环境变量 `XON_NO_${id}`，非空就直接 return；否则在 `${PROJECT_SOURCE_DIR}/${name}/CMakeLists.txt` 存在时 `add_subdirectory`。这相当于给每个子系统一个编译期开关，不需要改构建文件就能做裁剪。

六个子项目及其目录对应关系可以直接从根 CMake 读出：

| 开关 id | 目录 | 承担的模块 |
|---|---|---|
| `PKI` | `d0_blind_id` | 身份认证相关组件 |
| `DAEMON` | `daemon-glue` | 守护/胶水层 |
| `DP` | `darkplaces` | DarkPlaces 引擎 |
| `QCC` | `gmqcc` | QuakeC 编译器 |
| `RADIANT` | `netradiant` | 地图编辑器 |
| `DATA` | `data/xonotic-data.pk3dir` | 游戏数据与逻辑 |

根 CMake 还给出两个 option：`DOWNLOAD_MAPS` 默认 `ON`，打开时在 `ALL` 构建里挂一个 `update-maps` 目标，调用 `misc/tools/xonotic-map-compiler-autobuild download`；`BUILD_RELEASE` 默认 `OFF`，打开时 `include(release.cmake)` 打发布包。把这两项分开是合理的：日常开发只需要本地编译，不必每次都拉地图，也不必触发发布打包流程。

## 启动脚本：同一份脚本承担两种运行模式

根目录有两个入口 `xonotic-linux-sdl.sh` 与 `xonotic-linux-dedicated.sh`，后者文件内容只有一行 `xonotic-linux-sdl.sh`，靠脚本名分流。启动脚本用 `case "${0##*/}" in *dedicated*) mode="dedicated" ;; *) mode="sdl" ;; esac` 决定模式，再用 `uname:$(uname -m)` 判架构：`Linux:x86_64` 映射为 `linux64`，其余落到 `local`（脚本注释写明 local 不是预编译产物，需要自行构建）。

二进制选择顺序也写在脚本里：优先找本地编译的 `xonotic-${mode}`，只有它不可执行时才回退到 `xonotic-${arch}-${mode}`。这使得「源码编译版」与「发行包预编译版」能共存于同一目录，而不必改启动命令。

脚本随后读取 `~/.xonotic/data/config.cfg` 里的 `seta:vid_x11_display`，也接受命令行 `+vid_x11_display` 覆盖，并在设置显示号前做字符白名单校验：遇到 `*[!0-9]*` 就打印 `Not using display ':$xserver': evil characters` 并跳过。这是一个很轻但必要的输入边界——显示号会被拼进 `DISPLAY` 环境变量，不校验就等于把配置文件内容直接送进环境。

## 数据仓：把 QuakeC、配置与校验放进同一条依赖链

`xonotic-data.pk3dir` 是多数开发发生的地方（README 原话：「xonotic-data.pk3dir is where most development takes place」）。它的 `Makefile` 把 `all` 直接挂在 `check-cvars` 之后：`all: check-cvars` 再 `$(MAKE) -C qcsrc all`，`qc` 同样先过 `check-cvars`。也就是说，变量一致性检查不是可选的 CI 步骤，而是本地构建的必经前置。

`check-cvars` 还留了一个受控旁路：只有当 `XON_BUILDSYSTEM` 为空或等于 `1` 时才通过，否则整条构建失败。注释说明这是给上层 `xonotic` 构建系统通过命令行覆盖用的，用来关掉重复的 cvar 检查——把「允许跳过」做成显式传参，而不是靠环境变量随手绕过，边界更清楚。

其他目标按产物职责拆开：`sv` 与 `qc` 进 `qcsrc` 子目录分别构建服务端与 QuakeC，`pk3` 打包资源，`skin` 用 perl 从 `qcsrc/menu/skin-customizables.inc` 生成 `gfx/menu/wickedx/skinvalues.txt`。打包参数在 Makefile 顶部写死为 `ZIP ?= 7za a -tzip -mx=9`，`ZIPEXCLUDE ?= -x\!*.pk3 -xr\!\.svn -x\!qcsrc`——生成的 `.pk3` 与 QuakeC 源码都不该再被塞回包里，排除规则直接落在打包命令上。

测试目标分成两组：`DIFFTESTS = test-genmod test-cvar-spelling` 与 `COMPTESTS = test-server test-client test-menu`，统一转发给 `$(MAKE) -C qcsrc $@`。先查生成代码与拼写差异，再验服务端、客户端、菜单三端能否编译，顺序本身反映了「先静态一致性、后编译通过」的低成本优先原则。

## CMake 侧的一致性检查：把编译器版本钉进头文件

数据仓的 `CMakeLists.txt` 以 `project(xonotic-data ASM)` 声明工程，定义 `qc-all` 与 `qc-checks` 两个聚合目标。其中 `qc-checks` 依赖 `data-check-cvars`、`qc-genmod`、`qc-headerstyle` 等条目，把 Makefile 里的检查项在 CMake 侧也表达了一遍。

最值得看的是 `qcc` 目标：当 `gmqcc_BINARY_DIR` 存在时，用 `md5sum "${gmqcc_BINARY_DIR}/gmqcc"` 生成 `gmqcc.h`，并让 `qcc` 目标依赖这个头文件。QuakeC 源码由 gmqcc 编译，把编译器二进制的 md5 写进头文件，等于让「换过编译器版本」变成一次可观察的重建，而不是让旧 `.qc` 产物悄悄陪着新编译器继续跑。这类做法成本很低，却能堵住一类很常见的增量构建脏状态。

## 版本与测试边界：为什么 gamecode 要能下发到客户端

README 在贡献指南里提到一条容易被忽略的运行事实：联机时「the server's version of the gamecode is downloaded and used by all clients」，因此想测试 git 或 autobuild 版本的 gamecode，必须离线或自建服务器。这句话把「客户端渲染」与「服务端逻辑」的耦合点说清楚了：游戏逻辑不是随客户端安装固定的，而是由服务端在同版本客户端之间同步下发，版本不一致时不能用「我本地装了新版」来推断联机行为。

对维护者而言，这意味着测试矩阵至少要有两条：一条自建服务器 + 多客户端验证 gamecode 下发与兼容，一条离线验证单人路径。只跑其中一条，覆盖不到「服务端下发逻辑」这一层。

## 可迁移的工程判断

第一，把「引擎 / 游戏逻辑 / 内容包」拆成独立目录与独立构建目标，比在一个大仓库里靠约定分包更容易长期维持；根 CMake 的 `XON_NO_*` 开关让裁剪成为构建参数而非代码分支。

第二，把校验放进默认构建链（`all: check-cvars`、`qc-checks`），比把它留在文档里更可靠；需要跳过时必须显式给出 `XON_BUILDSYSTEM=1` 这样的受控值，而不是默默不检查。

第三，增量构建里的「隐形依赖」要用可核对的指纹钉住。用 gmqcc 二进制的 md5 生成头文件，是把编译器版本从口头约定变成构建图节点的一个最小实现。

第四，启动脚本看似只是几行 shell，但它同时承担了模式分流、二进制优选与显示号白名单三件事；把这类边界收在一个入口里，比散落在各个启动方式中更不容易漏掉校验。

Xonotic 的构建配置没有引入新框架，它把 DarkPlaces 引擎、gmqcc 编译器、QuakeC 逻辑与 pk3 资源包之间的契约，写成了可读、可关、可校验的 Makefile 与 CMake 目标。对需要维护「引擎 + 数据 + 第三方内容」分层项目的团队来说，这份配置本身就是一份可对照的清单。
