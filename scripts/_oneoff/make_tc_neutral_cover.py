#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成腾讯云驳回稿重提用的「无文字中性技术封面」（16:9，纯几何，零品牌/零水印）。

背景（2026-12-22）：腾讯云 2818056 因「内容包含广告/引流信息」驳回。
原地改稿重提时同步换掉带产品名/营销摘要的旧模板封面，避免视觉侧再次触发
广告判定。本脚本产出纯几何线框图（跨版本语义迁移的抽象表达），不含任何
<text>、品牌名、公众号水印或金额，并过 publish_guard 占位封面闸。

用法：
  python -X utf8 scripts/_oneoff/make_tc_neutral_cover.py [--out <path>]
"""
import argparse
import os
import struct
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import publish_guard as PG          # noqa: E402
import wechat_cover_render as WCR   # noqa: E402

DEFAULT_OUT = os.path.join(ROOT, "out", "toutiao", "downconvert-sketchup-files",
                           "cover-tc-neutral.png")
W, H = 1920, 1080

# 纯几何 SVG，零 <text>：细网格 + 两组错位三维线框 + 迁移连线 + 节点
SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">
<defs>
  <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#071426"/><stop offset="0.52" stop-color="#0c2340"/>
    <stop offset="1" stop-color="#123154"/>
  </linearGradient>
  <radialGradient id="glowA" cx="0.32" cy="0.48" r="0.42">
    <stop offset="0" stop-color="#2d8bd6" stop-opacity="0.34"/>
    <stop offset="1" stop-color="#2d8bd6" stop-opacity="0"/>
  </radialGradient>
  <radialGradient id="glowB" cx="0.72" cy="0.58" r="0.38">
    <stop offset="0" stop-color="#37c0c7" stop-opacity="0.28"/>
    <stop offset="1" stop-color="#37c0c7" stop-opacity="0"/>
  </radialGradient>
  <pattern id="grid" width="48" height="48" patternUnits="userSpaceOnUse">
    <path d="M48 0H0V48" fill="none" stroke="#8ec9f5" stroke-opacity="0.085" stroke-width="1"/>
  </pattern>
  <pattern id="micro" width="12" height="12" patternUnits="userSpaceOnUse">
    <circle cx="1" cy="1" r="0.7" fill="#9fd4ff" fill-opacity="0.10"/>
  </pattern>
  <linearGradient id="edge" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#7fd3ff" stop-opacity="0.95"/>
    <stop offset="1" stop-color="#55d6c8" stop-opacity="0.75"/>
  </linearGradient>
</defs>
<rect width="1920" height="1080" fill="url(#bg)"/>
<rect width="1920" height="1080" fill="url(#glowA)"/>
<rect width="1920" height="1080" fill="url(#glowB)"/>
<rect width="1920" height="1080" fill="url(#grid)"/>
<rect width="1920" height="1080" fill="url(#micro)"/>
<g fill="none" stroke="url(#edge)" stroke-width="2.2" stroke-opacity="0.82">
  <!-- 源版本：三维线框体 -->
  <path d="M410 350 L700 250 L930 365 L640 475 Z"/>
  <path d="M410 350 L410 680 L640 805 L640 475"/>
  <path d="M640 805 L930 690 L930 365"/>
  <path d="M525 300 L755 412 M525 630 L755 742 M410 515 L640 640 L930 528"/>
  <path d="M525 300 L525 630 M755 412 L755 742" stroke-opacity="0.45"/>
</g>
<g fill="none" stroke="#6ad6d0" stroke-width="2.2" stroke-opacity="0.8">
  <!-- 目标版本：能力集收窄后的对应线框体 -->
  <path d="M1040 420 L1280 320 L1500 430 L1260 540 Z"/>
  <path d="M1040 420 L1040 700 L1260 820 L1260 540"/>
  <path d="M1260 820 L1500 705 L1500 430"/>
  <path d="M1150 370 L1390 485 M1150 650 L1390 765 M1040 560 L1260 680 L1500 568"/>
  <path d="M1150 370 L1150 650 M1390 485 L1390 765" stroke-opacity="0.42"/>
</g>
<!-- 跨版本语义映射连线 -->
<g stroke="#a7e6ff" stroke-width="1.6" stroke-opacity="0.52" stroke-dasharray="9 7">
  <path d="M930 365 L1040 420"/><path d="M930 528 L1040 560"/>
  <path d="M930 690 L1040 700"/><path d="M640 475 L1260 540" stroke-opacity="0.22"/>
  <path d="M640 640 L1260 680" stroke-opacity="0.22"/>
</g>
<g fill="#c4f0ff">
  <circle cx="930" cy="365" r="5"/><circle cx="930" cy="528" r="5"/><circle cx="930" cy="690" r="5"/>
  <circle cx="1040" cy="420" r="5"/><circle cx="1040" cy="560" r="5"/><circle cx="1040" cy="700" r="5"/>
</g>
<g fill="none" stroke="#8ec9f5" stroke-opacity="0.18" stroke-width="1">
  <circle cx="985" cy="540" r="290"/><circle cx="985" cy="540" r="410"/>
  <path d="M0 940 H1920 M0 140 H1920"/>
</g>
</svg>"""


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        raise SystemExit("✗ 不是 PNG: %s" % path)
    return struct.unpack(">II", head[16:24])


def main(argv=None):
    ap = argparse.ArgumentParser(description="生成无文字中性技术封面")
    ap.add_argument("--out", default=DEFAULT_OUT)
    a = ap.parse_args(argv)
    assert "<text" not in SVG.lower(), "封面不得含文字"
    fd, html_path = tempfile.mkstemp(prefix="tc_neutral_cov_", suffix=".html")
    os.close(fd)
    html = ("<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
            "<style>html,body{margin:0;padding:0;overflow:hidden;background:#071426}"
            "svg{display:block}</style></head><body>" + SVG + "</body></html>")
    with open(html_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(html)
    chrome = WCR.pick_chrome()
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    cmd = [chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars",
           "--force-device-scale-factor=1",
           "--window-size=%d,%d" % (W, H),
           "--screenshot=" + a.out,
           "file:///" + html_path.replace("\\", "/").lstrip("/")]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    finally:
        try:
            os.remove(html_path)
        except OSError:
            pass
    if not os.path.isfile(a.out):
        raise SystemExit("✗ Chrome 未出图: %s %s" % (r.returncode, (r.stderr or "")[-300:]))
    w, h = png_size(a.out)
    placeholder = PG.is_generic_placeholder_cover(a.out)
    print("out=%s %dx%d %dB placeholder=%s" % (a.out, w, h, os.path.getsize(a.out), placeholder))
    if (w, h) != (W, H) or placeholder:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
