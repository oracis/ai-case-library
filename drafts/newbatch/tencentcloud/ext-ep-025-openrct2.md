<!-- 调性体检：通过（tencentcloud，硬禁忌 0 项） -->
# OpenRCT2 构建分层与资源校验：核心库、CLI 与图形界面怎么拆

OpenRCT2 把一款模拟经营游戏拆成核心库、命令行工具与图形界面三个构建目标，并把外部资源清单与图形数据生成纳入同一套 CMake 流程。下面只讨论公开仓库里能核对的配置与目录契约，不猜内部实现。

## 为什么重实现要先划边界

这款项目重实现的是 2002 年由 Chris Sawyer 用 x86 汇编写成的 RollerCoaster Tycoon 2，也就是中文语境里常说的过山车大亨 2。它的引擎谱系还可以继续往上追到 Transport Tycoon，后者同样有一个开源重实现 OpenTTD。二十多年后，这样一套汇编写成的模拟经营程序仍能在现代操作系统上运行，支持多人联机、脚本插件与自动化测试，靠的不是兼容性层，而是把原版可观察的行为边界逐条重写成可维护的 C++ 代码。

玩法层面的范围并不窄：建造与维护游乐设施、商店与配套建筑，在维持公园声誉和游客满意度的同时把账目做正；既有在限定时间内完成目标的场景模式，也有放开资金与限制自由搭建的沙盒模式。相对原版，重实现增加了现代平台支持、改进的界面与游客和员工 AI、更多编辑工具、更高的系统上限以及合作多人联机，还把初代过山车大亨里一些未被二代保留的机制带了回来，例如山体工具、have fun 目标、发射式过山车和部分工具栏按钮。

许可证为 GPLv3 及其后版本，具体条款以仓库的 licence.txt 为准。引擎代码可以免费获取、阅读、修改和自行编译，但运行 OpenRCT2 需要原版 RCT2 的游戏文件，仓库 README 明确写明可以从 Steam 或 GOG.com 购买；如果手上还有初代过山车大亨及其资料片，也可以在程序中指向它们运行原版场景。项目另提供一组可下载的开放资源，包括标题序列、物件、音效与音乐，但原版公园素材不等于开放资源，二者不能混为一谈。准确口径是引擎与工具链零费用，原版游戏资源需自备，二次分发与商用前还要逐条核对 GPLv3+ 与资源各自许可。

## 配置阶段就设下的硬约束

顶层 CMakeLists.txt 把最低版本钉在 cmake_minimum_required(VERSION 3.24)，项目声明为 project(openrct2 CXX C)。声明 C 语言的注释写明是 quickjs-ng 所需，主代码则以 C++ 为主，要求 CMAKE_CXX_STANDARD 20 且强制生效；GCC 编译器低于 13 会直接报错终止。

仓库还明确禁止源码内构建：一旦构建目录与源码目录相同，CMake 就抛出 FATAL_ERROR，要求另建 build 目录并清理 CMakeCache.txt。这类限制看起来不近人情，却把构建污染源码树这种最难排查的问题挡在配置阶段，比编译到一半再定位模板错误省时间得多。把环境前置条件变成硬失败，是这类老程序重实现能长期维持可复现构建的基础。

## 三个目标与一条自举资源链

顶层配置按三个子项目纳入：src/openrct2/CMakeLists.txt 产出 libopenrct2 核心库，src/openrct2-cli/CMakeLists.txt 产出 openrct2-cli 命令行工具，src/openrct2-ui/CMakeLists.txt 产出图形界面可执行目标 openrct2，并在 DISABLE_GUI 打开时跳过。测试由 WITH_TESTS 控制，开启后调用 enable_testing() 并加入 test/tests。

这个拆分带来的直接好处是核心逻辑不绑定界面。CLI 目标可以独立存在，图形界面只是核心库之上的一层。资源生成管线正是依赖这一点：顶层自定义目标 graphics 依赖 OpenRCT2::openrct2-cli，由 CLI 执行 sprite build 生成图形数据文件，再让 GUI 目标依赖 graphics。如果引擎、CLI、UI 被揉成一个可执行文件，这条自举式的资源构建链就没法成立，自动化测试也得先在图形环境里跑起来才能验证核心逻辑。

从工程角度看，这里同时解决了两个老程序重写常见的麻烦。一是逆向行为需要可逐块验证的落点：核心库脱离窗口系统后，任何一处与原版不一致的算式或状态流转都能用独立用例固定下来。二是工具链与运行时解耦：图形数据文件的生成不再依赖人工提交二进制产物，而是从源素材重新推导，源素材与运行时数据之间不会长期漂移。

## 带哈希校验的资源清单

顶层配置读取 assets.json，从中解析 title-sequences、objects、opensfx、openmusic、replays 各自的 URL 与 SHA256，再由 cmake/download.cmake 的下载逻辑在安装阶段取回。带上哈希校验意味着资源包不是随便从网上拉一个最新文件，版本与内容完整性都可以被验证；DOWNLOAD_TITLE_SEQUENCES、DOWNLOAD_OBJECTS、DOWNLOAD_OPENSFX、DOWNLOAD_OPENMUSIC 默认打开，DOWNLOAD_REPLAYS 则随 WITH_TESTS 联动。

图形资源另走一条确定性生成路径。resources 目录下有 g2、fonts、palettes、tracks 四个子目录，各自带 sprites.json；CMake 对每个目录注册自定义命令，调用 openrct2-cli sprite build 生成 g2.dat、fonts.dat、palettes.dat、tracks.dat，并依赖对应目录下所有文件的变化触发重建。这实际上把美术素材到运行时二进制数据变成了一条可复现的构建步骤，而不是把生成结果手工提交进仓库、任由它与源素材脱节。

两类资源在构建图里的角色不同。assets.json 管的是从外部获取、但内容必须可校验的素材包，重点是版本锁定与完整性；resources 下四个目录管的是随源码一起维护、需要编译成运行时格式的素材，重点是变更可追踪与增量重建。把这两条路径分开写清楚，比把它们笼统称为游戏资源更接近真实的工程结构。

## 可裁剪开关与分发形态

顶层配置给出了一组面向不同场景的编译期开关。ENABLE_SCRIPTING 默认开启，控制脚本与插件支持；DISABLE_NETWORK 关掉多人联机，DISABLE_HTTP 关掉 HTTP 支持，DISABLE_OPENGL、DISABLE_TTF、DISABLE_FLAC、DISABLE_VORBIS 分别裁掉对应图形或音频后端，DISABLE_VERSION_CHECKER 关掉新版本检查，DISABLE_GUI 则直接切到无界面构建。

另一组选项处理链接与分发：PORTABLE 与 APPIMAGE 决定 RPATH 的组织方式，分别对应相对可执行文件的目录和向上一层目录；STATIC、FORCE32、USE_MMAP、OPENRCT2_USE_CCACHE 分别对应静态链接、32 位构建、数据段映射与重编译加速；ENABLE_ASAN、ENABLE_UBSAN、ENABLE_HEADERS_CHECK 把 sanitizer 与头文件检查纳入构建选项。这些开关共同决定了同一份源码能产出哪些形态的构建，而不是靠另起一套分支去适配不同平台。

分发侧同样分层。README 提到官网提供 master 与 develop 分支的便携包与安装器，还有可自动更新的启动器，覆盖 Windows、macOS 与 Linux；Linux 用户可选 Flathub 的 Flatpak，或用 Arch、Gentoo、NixOS、openSUSE OBS 与 Ubuntu PPA 的发行版包。macOS 侧则由 MACOS_USE_DEPENDENCIES 决定是否使用项目自带依赖包，相关依赖从 OpenRCT2/Dependencies 发布页按固定版本与 SHA256 获取。把开发构建、便携分发和发行版打包三条路径写进同一套 CMake 选项，是项目能长期维持多平台交付的关键。

## 可迁移的工程判断

1. 重写老程序要先划边界。把核心库、CLI、UI 分成三个目标，既让自动化测试和工具链能绕开界面直接跑，也让从汇编逆推行为这件事有了可逐块验证的落点。
2. 资源与代码同进构建图。带 SHA256 的资产清单、由 CLI 自举生成的 dat 文件，把外部素材的版本漂移与源素材改了但产物没更新的风险一起收进可复现的构建流程。
3. 把环境前置条件变成硬失败。CMake 3.24、C++20、GCC 13 以及禁止源码内构建，这些限制在配置阶段就给出明确错误，而不是把成本推迟到编译中期。
4. 许可边界必须写在使用说明里。GPLv3+ 的引擎与需自备的原版资源是两件事，把安装前提讲清楚，本身就是对使用者和贡献者的保护。

从 x86 汇编到 C++20，这个项目的价值不只是让一款老游戏继续能跑，而是把行为、资源和构建过程重新整理成后来者能读懂、能修改、能验证的工程结构。

<!-- 调性体检：通过（tencentcloud，硬禁忌 0 项） -->
