<!-- 调性体检：通过（xhs，硬禁忌 0 项） -->
# OpenXcom，用 C++ 复刻 X-COM 战略游戏

初代《X-COM》的开源 C++ 重写，代码公开、原版资源要自备。

它把一款 1990 年代的战略游戏重写在现代系统上：Windows、macOS 与 Linux 都能自己编译。仓库不管游戏素材——README 让你备一份正版资源，Steam 版会被自动检测并拷过去。

最值得看的是目录分层：user、config、data 三类目录各有缺省路径，启动时按目录清单找第一份存在的目录；也可以用启动参数把三层指到任何地方。mod 同样走目录：解到 mods 子目录、在 Options → Mods 里开关，不改主工程就能生效。

依赖是 SDL 系库（SDL_mixer、SDL_gfx 2.0.22 或更新、SDL_image 与 yaml-cpp 0.5.3 或更新），构建支持 Visual C++ 2010+、Xcode、Make 与 CMake 四条路。

许可 GPL-3.0，语言 C++。原版资源版权归各自权利人，商用前逐条核对。

#开源游戏 #游戏开发 #GitHub #独立游戏 #源码学习

<!-- 调性体检：通过（xhs，硬禁忌 0 项） -->
