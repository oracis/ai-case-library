"""用案例官网真实截图 + 本地确定性渲染器生成案例专属封面（红线 #38/#404）。

路线：CDP 打开官网 → 视口截图 → `render_game_shot_cover.render()` 叠渐变遮罩 +
单一源标题压字 → 超 5MB 缩到 1920 宽 → `publish_guard` 双判据复检。
不调用 LLM 文生图；画面来自该案例官网真实页面，按案例区分。

用法（稳定名）：
    python -X utf8 scripts/_oneoff/capture_official_shot.py \
        --port 9223 --case ai-prank-call --url https://prankcaller.fun/ \
        --title "AI Prank Call：..." --out out/toutiao/ai-prank-call/cover.png [--tall]
"""
import argparse
import base64
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, HERE)

import cdp_core  # noqa: E402
import publish_guard as PG  # noqa: E402
import render_game_shot_cover as R  # noqa: E402
from scale_preview import scale  # noqa: E402


def shot(port, url, path, wait=6):
    c = cdp_core.CDP(port)
    tid = c.new_target(url)["id"]
    c.connect_target(tid)
    c.send("Page.enable")
    c.send("Emulation.setDeviceMetricsOverride", {
        "width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False})
    time.sleep(wait)
    info = c.eval("JSON.stringify({url:location.href,title:document.title,"
                  "text:(document.body.innerText||'').slice(0,160)})")
    r = c.send("Page.captureScreenshot", {"format": "png"})
    if "error" in r or "data" not in r.get("result", {}):
        raise SystemExit("截图失败：%s" % r)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(base64.b64decode(r["result"]["data"]))
    # 关掉临时标签页，避免占住浏览器
    try:
        c.send_browser("Target.closeTarget", {"targetId": tid})
    except Exception:
        pass
    return info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=9223)
    ap.add_argument("--case", required=True)
    ap.add_argument("--url", required=True)
    ap.add_argument("--title", required=True)
    ap.add_argument("--desc", default="")
    ap.add_argument("--out", required=True)
    ap.add_argument("--tall", action="store_true")
    ap.add_argument("--wait", type=int, default=6)
    a = ap.parse_args()

    shot_path = os.path.join(ROOT, "tmp", "case-shots", a.case + ".png")
    info = shot(a.port, a.url, shot_path, wait=a.wait)
    print("官网截图：%s | %s" % (shot_path, info))

    c = {"id": a.case, "name": a.title, "cover_desc": a.desc,
         "cover_image": os.path.abspath(shot_path)}
    out = os.path.abspath(a.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    w, h = R.render(c, out, 1 if a.tall else 2, tall=a.tall)
    if os.path.getsize(out) > R.MAX_BYTES:
        small = out + ".small.png"
        scale(out, small, 1920)
        shutil.move(small, out)
        w, h = R.png_size(out)
    if PG.is_placeholder_cover(out) or PG.is_generic_placeholder_cover(out):
        os.unlink(out)
        raise SystemExit("FAIL 命中占位图判据，已删除：%s" % out)
    st = PG._png_idat_stats(out)
    print("OK %s | %dx%d | %.2f MB | ratio=%.5f uniq=%d"
          % (out, w, h, os.path.getsize(out) / 1048576.0, st[3], st[1]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
