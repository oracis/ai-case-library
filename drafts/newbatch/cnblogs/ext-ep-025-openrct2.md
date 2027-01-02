<!-- 调性体检：通过（cnblogs，硬禁忌 0 项） -->
# OpenRCT2，用 C++ 重实现过山车大亨 2

一个 2002 年用 x86 汇编写成的模拟经营游戏，二十多年后还能在现代系统上跑、支持多人联机、有脚本插件和自动化测试，靠的不是「兼容性魔法」，而是一群人把原版的行为边界逐条重写成了可维护的 C++ 工程。OpenRCT2 是《过山车大亨 2》（RollerCoaster Tycoon 2，RCT2）的开源重实现：它不托管原版素材，而是把引擎、资源管线、命令行工具与图形界面拆成几个可以独立构建的目标。本文按公开仓库的 README 与顶层 CMake 配置逐段拆解，只写能在源码里核对的工程事实。

## 它是什么

OpenRCT2 重新实现了 RCT2 的游乐园经营玩法：建造与维护游乐设施、商店与配套建筑，在维持公园声誉和游客满意度的同时把账目做正。它同时提供场景模式（在限定时间内完成目标）与沙盒模式（可放开资金与限制自由搭建）。按仓库 README 的说明，原版 RCT2 由 Chris Sawyer 用 x86 汇编编写，其引擎又源自更早的 Transport Tycoon——后者同样有一个开源重实现 OpenTTD。也就是说，OpenRCT2 承接的不只是一款游戏的玩法，还有一条从汇编时代延续下来的模拟经营代码谱系。

相对原版，OpenRCT2 增加了现代平台支持、改进的界面与游客/员工 AI、更多编辑工具、更高的系统上限以及合作多人联机；它还把初代《过山车大亨》里一些未被 RCT2 保留的机制带了回来，例如山体工具、「have fun」目标、发射式过山车与部分工具栏按钮。许可证为 GPLv3 及其后版本，具体条款以仓库的 `licence.txt` 为准。

## 零成本到什么程度

代码本身可以免费获取、阅读、修改和自行编译，这一点没有付费门槛。但「零成本」有一个必须先讲清楚的边界：运行 OpenRCT2 需要原版 RCT2 的游戏文件，README 明确写明可以从 Steam 或 GOG.com 购买；如果手上还有初代《过山车大亨》及其资料片，也可以在程序中指向它们来运行原版场景。项目还提供一组可下载的开放资源（标题序列、物件、音效与音乐），但原版公园素材不等于开放资源，二者不能混为一谈。

所以准确的口径是：引擎与工具链零费用，原版游戏资源需自备，二次分发与商用前还要逐条核对 GPLv3+ 与资源各自许可。把「源码开源」直接理解成「完整游戏免费下载」，是这个项目最容易被误读的地方。

## 三个构建目标：核心库、CLI 与图形界面

顶层 `CMakeLists.txt` 把最低版本钉在 `cmake_minimum_required(VERSION 3.24)`，项目声明为 `project(openrct2 CXX C)`——注释写明 C 语言是 `quickjs-ng` 所需，主代码则以 C++ 为主，并要求 `CMAKE_CXX_STANDARD 20` 且强制生效；GCC 编译器低于 13 会直接报错终止。仓库还明确禁止源码内构建：一旦构建目录与源码目录相同，CMake 就抛出 `FATAL_ERROR` 要求另建 build 目录并清理 `CMakeCache.txt`。这类硬性前置条件看起来不近人情，却能把「构建污染源码树」这类最难排查的问题挡在配置阶段。

源码按三个子项目纳入顶层配置：`src/openrct2/CMakeLists.txt` 产出 `libopenrct2` 核心库，`src/openrct2-cli/CMakeLists.txt` 产出 `openrct2-cli` 命令行工具，`src/openrct2-ui/CMakeLists.txt` 产出图形界面可执行目标 `openrct2`，并在 `DISABLE_GUI` 打开时跳过。测试由 `WITH_TESTS` 控制，开启后 `enable_testing()` 并加入 `test/tests`。

这个拆分带来的直接好处是「核心逻辑不绑定界面」：CLI 目标可以独立存在，图形界面只是核心库之上的一层。资源生成管线正是依赖这一点——顶层自定义目标 `graphics` 依赖 `OpenRCT2::openrct2-cli`，由 CLI 去执行 `sprite build` 生成图形数据文件，再让 GUI 目标依赖 `graphics`。如果引擎、CLI、UI 被揉成一个可执行文件，这条自举式的资源构建链就没法成立。

## 资源不是附属品：assets.json 与图形生成管线

OpenRCT2 的构建配置里，资源被当成和代码同等重要的工程对象。顶层读取 `assets.json`，从中解析 `title-sequences`、`objects`、`opensfx`、`openmusic`、`replays` 各自的 URL 与 SHA256，再由 `cmake/download.cmake` 的下载逻辑在安装阶段取回。带上哈希校验意味着资源包不是「随便从网上拉一个最新文件」，版本与内容完整性都可以被验证；`DOWNLOAD_TITLE_SEQUENCES`、`DOWNLOAD_OBJECTS`、`DOWNLOAD_OPENSFX`、`DOWNLOAD_OPENMUSIC` 默认打开，`DOWNLOAD_REPLAYS` 则随 `WITH_TESTS` 联动。

图形资源另走一条确定性生成路径。`resources/` 下有 `g2`、`fonts`、`palettes`、`tracks` 四个目录，各自带 `sprites.json`；CMake 对每个目录注册自定义命令，调用 `./openrct2-cli sprite build` 生成 `g2.dat`、`fonts.dat`、`palettes.dat`、`tracks.dat`，并依赖对应目录下所有文件的变化触发重建。这实际上把「美术素材 → 运行时二进制数据」变成了一条可复现的构建步骤，而不是把生成结果手工提交进仓库、任由它与源素材脱节。

## 可裁剪的开关与分发形态

顶层配置给出了一组面向不同场景的编译期开关：`ENABLE_SCRIPTING` 默认开启，控制脚本与插件支持；`DISABLE_NETWORK` 关掉多人联机，`DISABLE_HTTP` 关掉 HTTP 支持，`DISABLE_OPENGL`、`DISABLE_TTF`、`DISABLE_FLAC`、`DISABLE_VORBIS` 分别裁掉对应图形或音频后端，`DISABLE_VERSION_CHECKER` 关掉新版本检查；`DISABLE_GUI` 则直接切到无界面构建。`PORTABLE` 与 `APPIMAGE` 决定 RPATH 的组织方式（`ORIGIN` 或 `ORIGIN/../lib`），`STATIC`、`FORCE32`、`USE_MMAP`、`OPENRCT2_USE_CCACHE` 分别对应静态链接、32 位构建、数据段映射与重编译加速；`ENABLE_ASAN`、`ENABLE_UBSAN`、`ENABLE_HEADERS_CHECK` 则把 sanitizer 与头文件检查纳入构建选项。

分发侧同样分层：README 提到官网提供 `master` 与 `develop` 分支的便携包与安装器，还有可自动更新的启动器，覆盖 Windows、macOS 与 Linux；Linux 用户可选 Flathub 的 Flatpak，或用 Arch、Gentoo、NixOS、openSUSE OBS 与 Ubuntu PPA 的发行版包。macOS 侧则由 `MACOS_USE_DEPENDENCIES` 决定是否使用项目自带依赖包，相关依赖从 `OpenRCT2/Dependencies` 发布页按固定版本与 SHA256 获取。把「开发构建 / 便携分发 / 发行版打包」三条路径都写进同一套 CMake 选项里，是项目能长期维持多平台交付的关键。

## 可迁移的工程判断

把 OpenRCT2 当作工程案例来读，能带走的不是某段汇编对照表，而是几条跨项目成立的做法：

- **重写老程序要先划边界**：把核心库、CLI、UI 分成三个目标，既让自动化测试和工具链能绕开界面直接跑，也让「从汇编逆推行为」这件工作有了可逐块验证的落点。
- **资源与代码同进构建图**：带 SHA256 的资产清单、由 CLI 自举生成的 `.dat` 文件，把外部素材的版本漂移与「源素材改了但产物没更新」的风险一起收进可复现的构建流程。
- **把环境前置条件变成硬失败**：CMake 3.24、C++20、GCC 13+、禁止源码内构建——这些限制在配置阶段就给出明确错误，比编译到一半报一堆难以定位的模板错更省时间。
- **许可边界必须写在使用说明里**：GPLv3+ 的引擎与需自备的原版资源是两件事，把安装前提写清楚，本身就是对使用者和贡献者的保护。

从 x86 汇编到 C++20，OpenRCT2 说明了一件事：让一款老游戏活下来的，从来不只是「能跑」，而是把它的行为、资源和构建过程重新整理成后来者能读懂、能修改、能验证的工程结构。

<!-- 调性体检：通过（cnblogs，硬禁忌 0 项） -->
