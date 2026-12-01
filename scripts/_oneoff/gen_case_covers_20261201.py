#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gen_case_covers_20261201.py — 给 12-01 发出去的 4 篇出 case 专属封面

🚨 起因：12-01 四平台（博客园 / CSDN / B站二号 / 腾讯云）发布时，用的
`out/articles/<cid>-cover.png` 全部是 `mk_cover.py` 的**同一张通用插图**
（四张 md5 一致 `5bb76bd…`、2511 B、无标题无 case 标识）。四篇不同案例
共用一张封面，内容上重复。本脚本补 **case 专属** 封面。

版式复用 `toutiao_publish.tt_cover_html()`（单一真理，别另写一套）：
产品名 + 一句话介绍，水平居中、缩略图可读、**不含金额**，主题色按
`wechat_publish._cover_theme(cid, "toutiao")` 从 case id 取。

渲染走**无头 Chrome**（同 `wechat_cover_render.render` 的手法），不连 CDP：
本机 DETACHED 浏览器随命令结束会被整组回收，离线截图没有这个问题。

产物（两处都写，用途不同）：
  · `out/toutiao/<cid>/cover.png`   —— 头条 / B站 封面位的正统路径（3840x2160）
  · `out/articles/<cid>-cover.png`  —— 12-01 四平台实际读的那条路径
旧的四张通用图先备份到 `tmp/covers_generic_20261201/`。

⚠️ 只出图，**不碰平台**：线上四篇的文章封面仍是那张通用图，换图要按平台
单独走 `csdn_set_cover.py` / B站封面接口 / 腾讯云重提，属独立动作。

用法：
    python scripts/_oneoff/gen_case_covers_20261201.py          # 干跑（只打印）
    python scripts/_oneoff/gen_case_covers_20261201.py --go     # 落盘
    python scripts/_oneoff/gen_case_covers_20261201.py --only uizze --go --keep-html
"""
import argparse
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import toutiao_publish as TT                                 # noqa: E402
import wechat_cover_render as WCR                            # noqa: E402

CASES = os.path.join(ROOT, "data", "cases.json")
OUT_TT = os.path.join(ROOT, "out", "toutiao")
OUT_ART = os.path.join(ROOT, "out", "articles")
BACKUP = os.path.join(ROOT, "tmp", "covers_generic_20261201")

# 12-01 四平台这一批
TARGETS = ["blawgy-com", "advanced-gsc-mcp", "uizze", "aesty"]

# 封面第二行（一句话介绍）。**不含金额**。
# 为什么手写而不吃 `cover_desc()` 兜底：aesty 的 one_liner 是
# 「MRR $10,064 的时尚搭配应用…」，兜底剔金额后撕成残句「064 的时尚搭配应用」
# （`_desc_from_text` 的子句级丢弃没兜住这种「金额贴在中文字前」的形状）。
# 四条的文案都按「它是干什么的」写，与正文一致。
DESC = {
    "blawgy-com": "自动发布博客文章，提升 AI 与搜索引擎可见度",
    "advanced-gsc-mcp": "把 SEO 数据收进对话的 MCP 服务",
    "uizze": "为 AI 编码代理提供 UI 参考与设计材料",
    "aesty": "跳过衣物数字化的时尚搭配应用",
}


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(33)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        raise SystemExit("✗ 不是 PNG：%s" % path)
    return struct.unpack(">II", head[16:24])


def md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def render(cid, c, out_path, keep_html=False):
    """渲染一张 3840x2160 横版封面，返回 (path, w, h)。"""
    html = TT.tt_cover_html(c)
    if keep_html:
        html_path = os.path.splitext(out_path)[0] + ".html"
    else:
        html_path = os.path.join(tempfile.mkdtemp(prefix="cov_"), "cover.html")
    with open(html_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(html)

    chrome = WCR.pick_chrome()
    cmd = [chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars",
           "--force-device-scale-factor=2",
           "--window-size=%d,%d" % (TT.TT_COVER_W, TT.TT_COVER_H),
           "--screenshot=" + out_path,
           "file:///" + html_path.replace("\\", "/").lstrip("/")]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if not os.path.isfile(out_path):
        raise SystemExit("✗ Chrome 没出图（%s）：%s\n%s"
                         % (cid, r.returncode, (r.stderr or "")[-400:]))
    if not keep_html:
        try:
            os.remove(html_path)
            os.rmdir(os.path.dirname(html_path))
        except OSError:
            pass
    w, h = png_size(out_path)
    return out_path, w, h


def main(argv=None):
    ap = argparse.ArgumentParser(description="12-01 四篇的 case 专属封面")
    ap.add_argument("--go", action="store_true", help="真写盘（默认干跑）")
    ap.add_argument("--only", help="只做这一条 case id")
    ap.add_argument("--keep-html", action="store_true", help="留源 HTML 便于手改")
    ap.add_argument("--min-w", type=int, default=1600,
                    help="最小可接受宽度（默认 1600，同 agnes_cover 口径）")
    a = ap.parse_args(argv)

    ids = [a.only] if a.only else TARGETS
    cases = {c["id"]: c for c in json.load(open(CASES, encoding="utf-8"))}
    miss = [i for i in ids if i not in cases]
    if miss:
        raise SystemExit("✗ cases.json 里没有：%s" % miss)

    if a.go:
        os.makedirs(BACKUP, exist_ok=True)

    rows, ok = [], True
    for cid in ids:
        c = dict(cases[cid])
        # 覆盖封面第二行：写在 cover_kv.desc 优先级最高的那档
        ck = dict(c.get("cover_kv") or {})
        ck["desc"] = DESC.get(cid, TT.tt_cover_desc(c))
        c["cover_kv"] = ck
        desc = TT.tt_cover_desc(c)
        name = (c.get("name") or cid).strip()

        tt_path = os.path.join(OUT_TT, cid, "cover.png")
        art_path = os.path.join(OUT_ART, cid + "-cover.png")

        if not a.go:
            old = md5(art_path) if os.path.isfile(art_path) else "(无)"
            rows.append((cid, name, desc, len(desc), tt_path, art_path, old, "-"))
            continue

        os.makedirs(os.path.dirname(tt_path), exist_ok=True)
        # 旧的通用封面先备份（同一张图被四个 case 共用，备份一份就够，
        # 但按 case 各存一份便于逐条回滚）
        if os.path.isfile(art_path):
            shutil.copy2(art_path, os.path.join(BACKUP, cid + "-cover.png"))

        p, w, h = render(cid, c, tt_path, a.keep_html)
        shutil.copy2(p, art_path)
        w2, h2 = png_size(art_path)
        good = (w >= a.min_w and h >= 900 and (w2, h2) == (w, h))
        ok = ok and good
        rows.append((cid, name, desc, len(desc), tt_path, art_path,
                     md5(p)[:12], "%dx%d%s" % (w, h, "" if good else " ✗尺寸")))

    print("%-16s %-16s %-3s %s" % ("case", "封面名", "字数", "结果"))
    print("-" * 96)
    for cid, name, desc, dl, tt_p, art_p, m, dim in rows:
        print("%-16s %-16s %3d %s" % (cid, name[:16], dl, dim))
        print("    desc: %s" % desc)
        if a.go:
            print("    md5=%s  →  %s" % (m, os.path.relpath(art_p, ROOT)))
    print("-" * 96)

    if not a.go:
        print("（干跑）真写盘加 --go；旧通用图会备份到 tmp/covers_generic_20261201/")
        return 0

    if len(ids) > 1:
        digests = {r[6] for r in rows}
        distinct = len(digests) == len(rows)
        print("互不相同：%s（%d 张图 / %d 个 md5）"
              % ("是" if distinct else "🚨 否——有重复", len(rows), len(digests)))
        ok = ok and distinct
    print("结论：%s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
