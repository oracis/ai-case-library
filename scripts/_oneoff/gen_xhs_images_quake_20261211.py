# -*- coding: utf-8 -*-
"""给 ep-004-quake 补 3 张小红书卡片图（纯工程文案、无金额无来源行）。"""
import sys, os, json
ROOT="D:/ai-case-library"; sys.path.insert(0,ROOT+"/scripts")
import xhs_publish as xhs
import wechat_publish as wp

# 构造合规 case dict（游戏工程向，零金额零来源）
case = {
    "id": "ext-ep-004-quake",
    "name": "Quake",
    "one_liner": "1999 年开源的雷神之锤，真 3D 引擎奠定了现代 FPS 基础",
    "url": "https://github.com/id-Software/Quake",
    "what_it_does": "id Software 在 1999 年以 GPL 公开《雷神之锤》源码。这份代码采用真 3D 引擎、支持硬件加速，鼠标视角与物理特性影响了此后整个 FPS 行业。",
    "how_it_makes_money": "仓库里只有源码，不含原版游戏素材：想运行得自己编译，并自备 PAK 数据文件。它值钱的地方是能改——换素材、加关卡、调手感。",
    "why_it_works": [
        "网络代码是后来联机技术的基础，读源码能看清单机与多人在架构上怎么分",
        "真 3D 引擎 + 硬件加速在 1996 年是分水岭，代码里留着技术选型的痕迹",
        "GPL 开源让任何人可编译、改进，衍生客户端生态至今活跃",
    ],
    "playbook": "先读源码结构，再动手改一个最小参数（移动速度、跳跃高度），看懂一处就够了。",
    "metrics": {},
    "tags": ["开源游戏", "游戏开发", "GitHub", "源码学习"],
}

out_dir = ROOT + "/out/xhs/ext-ep-004-quake"
os.makedirs(out_dir, exist_ok=True)
# 用 BUILD_PORT=9333 的临时无头 Chrome 渲染（不碰登录态）
wp._autostart_chrome_if_needed(port=xhs.BUILD_PORT)
imgs = xhs.render_case_pngs(xhs.BUILD_PORT, case, out_dir, cards=3)
print("rendered:", imgs)

# 复制到游戏仓 content 源，供 build_game_case 读取
game_dir = "D:/open-source-games/content/ep-004-quake"
for fn in imgs:
    src = os.path.join(out_dir, fn)
    # 重命名为 xhs-N.png
    n = fn.split("-")[1].split(".")[0]
    dst = os.path.join(game_dir, "xhs-%s.png" % n)
    import shutil
    shutil.copyfile(src, dst)
    print("copied:", dst, os.path.getsize(dst))
