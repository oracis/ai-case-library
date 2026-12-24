<!-- 调性体检：通过（xhs，硬禁忌 0 项） -->
# Endless Sky，用文本定义星图的开源沙盒

一款把星图、货品、势力和任务全写进文本文件的太空探索沙盒，源码 GPL v3，三平台都能自己编译。

它像经典《Escape Velocity》：飞在星系之间，买卖货品、接任务、改装飞船，没有强推的主线。最值得看的是内容怎么和程序分开——data/ 下的 map systems.txt 管星系与连线，map planets.txt 管星球与设施，gamerules.txt 收经济与玩法参数，commodities.txt、governments.txt、starts.txt 分别管货品、势力与开局。改一个星系或一条贸易路线，动的是文本，不用重新编译，版本差异也能直接读懂。

构建侧也干净：0.9.16 从 SCons 迁到 CMake，0.10.12 之后统一走 presets，Windows 有 clang-cl / mingw / mingw32，macOS 有 macos / macos-arm，Linux 有 linux / linux-gles / linux-armv7；SDL3、系统库、vcpkg 都是开关。最低只要 750 MB 内存与 OpenGL 2.0，老机器也能跑。

源码 GPL v3 免费，美术素材是公共领域与多种知识共享许可的混合，商用前逐文件核对。

#开源游戏 #游戏开发 #GitHub #独立游戏 #源码学习

<!-- 调性体检：通过（xhs，硬禁忌 0 项） -->
