#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 B站一号草稿《Boothie》(aid=343826) 从 1161 字符薄版+注记，
就地重建为完整母版正文（out/articles/boothie-ai-photo-editor.md，2556 字符、无注记）。

与 clean_bili1_draft_notes.py 的区别：那条从 batch_clean_log 取 16 条、且对
「平台缺母版」的 boothie 拒绝自动改；本脚本**只处理这一条**，且用户已明确
裁定「455 字太少、改成 2000 字左右」⇒ 有意用完整母版覆盖薄稿。

安全设计：
- 标题/封面/原创/private_pub 全部从 draft/view 抄，只替换正文；
- 干跑只显示 diff，不写；--go 才 draft/add 覆盖；
- 双回读：接口 draft/view + 编辑页 innerText，两者都要求「注记消失 + 正文≈母版 +
  标题不变」；任一不符判失败（失败不抛异常、不记账）。
用法：
  python -X utf8 scripts/_oneoff/rewrite_bili1_boothie_full.py            # 干跑
  python -X utf8 scripts/_oneoff/rewrite_bili1_boothie_full.py --go       # 真改
"""
import argparse
import html
import json
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
           "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)
os.environ["no_proxy"] = "127.0.0.1,localhost"
os.environ["NO_PROXY"] = "127.0.0.1,localhost"

import toutiao_publish as tt          # noqa: E402
import wechat_publish as wp           # noqa: E402
import bilibili_publish as bp         # noqa: E402
import bili_draft_api as api          # noqa: E402
import chrome_cdp_launch as L         # noqa: E402

MARK = "我去核了一遍"
AID = "343826"
CID = "boothie-ai-photo-editor"
MD = os.path.join(ROOT, "out", "articles", CID + ".md")
EDITOR_URL = "https://member.bilibili.com/york/read-editor?aid=%s"
EDITOR_GLYPHS = ("▶", "｜", "|", "►", "▸")
JS_READ_EDITOR = r"""(function(){
  var el = document.querySelector('.tiptap.ProseMirror.eva3-editor');
  return JSON.stringify({ok: !!el, t: el ? (el.innerText || '') : ''});
})()"""


def build_body(md_path):
    with open(md_path, encoding="utf-8") as f:
        md = f.read()
    md, dropped = tt.strip_source_links(md)
    return tt.blocks_to_html(tt.md_to_blocks(md), footer=False), dropped


def norm(s):
    return re.sub(r"\s+", "", html.unescape(re.sub(r"<[^>]+>", "", str(s or "")))).strip()


def norm_editor(s):
    t = norm(s)
    for g in EDITOR_GLYPHS:
        t = t.replace(g, "")
    return t


def diff_stats(master, plat):
    import difflib
    sm = difflib.SequenceMatcher(None, master, plat, autojunk=False)
    dele = ins = 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "delete":
            dele += i2 - i1
        elif tag == "insert":
            ins += j2 - j1
        elif tag == "replace":
            dele += i2 - i1
            ins += j2 - j1
    return dele, ins


def read_editor_body(cdp, port, settle=6):
    tid = sub = None
    try:
        tid = cdp.new_target(EDITOR_URL % AID)["id"]
        sub = wp.CDP(port)
        if not sub.connect_target(tid):
            return ""
        sub.send("Emulation.setDeviceMetricsOverride",
                 {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False})
        for _ in range(settle):
            time.sleep(1)
        raw = sub.eval(JS_READ_EDITOR, refresh_context=True)
        j = json.loads(raw) if isinstance(raw, str) else (raw or {})
        return (j.get("t") or "") if j.get("ok") else ""
    except Exception:
        return ""
    finally:
        if sub is not None:
            try:
                sub.close()
            except Exception:
                pass
        if tid:
            try:
                wp.CDP(port).close_target(tid)
            except Exception:
                pass


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true")
    a = ap.parse_args(argv)
    port = bp.PUB_PORT
    wp._autostart_chrome_if_needed(port, profile=L.PLAT_PROFILE)
    cdp = wp.CDP(port)
    api._bili_tab(cdp)

    body, dropped = build_body(MD)
    plain = tt.strip_md(body)
    if MARK in plain:
        print("✗ 母版自身带注记，中止"); return 1
    print("母版正文 %d 字（归一 %d），dropped=%d" % (len(plain.replace("\n", "")), len(norm(body)), dropped))

    old = api.view_draft(cdp, AID) or {}
    title = (old.get("title") or "").strip()
    old_body = old.get("content") or ""
    print("平台草稿 aid=%s 标题=《%s》 正文归一 %d 字 含注记=%s"
          % (AID, title, len(norm(old_body)), MARK in str(old_body)))
    dele, ins = diff_stats(norm(body), norm(old_body))
    print("平台相对母版：缺 %d 字 / 多 %d 字（缺的多 = 薄稿，符合本次有意覆盖）" % (dele, ins))
    if not a.go:
        print("（干跑）不写盘。加 --go 用完整母版覆盖正文。")
        return 0

    arg = api.build_arg(
        title, body, article_id=AID,
        image_urls=(old.get("origin_image_urls") or old.get("image_urls")),
        private_pub=old.get("private_pub", 2),
        original=old.get("original", 0),
        reprint=old.get("reprint", 1))
    out = api.save_draft(cdp, arg)
    if not isinstance(out, dict) or out.get("code") != 0:
        print("✗ draft/add 失败：%s" % json.dumps(out, ensure_ascii=False)[:200])
        return 1
    time.sleep(1.5)
    # 回读 1：接口
    after = api.view_draft(cdp, AID) or {}
    if (after.get("title") or "").strip() != title:
        print("✗ 接口回读标题变了"); return 1
    got = after.get("content") or ""
    if MARK in str(got):
        print("✗ 接口回读仍带注记"); return 1
    d1, i1 = diff_stats(norm(body), norm(got))
    print("接口回读：缺 %d / 多 %d" % (d1, i1))
    if d1 > 40 or i1 > 120:
        print("✗ 接口回读与母版不符"); return 1
    # 回读 2：编辑页 innerText
    eb = read_editor_body(cdp, port)
    if not eb:
        print("✗ 编辑页读不到正文"); return 1
    if MARK in eb:
        print("✗ 编辑页仍带注记"); return 1
    d2, i2 = diff_stats(norm(body), norm_editor(eb))
    print("编辑页回读：缺 %d / 多 %d（归一 %d 字）" % (d2, i2, len(norm_editor(eb))))
    if d2 > 40 or i2 > 120:
        print("✗ 编辑页与母版不符"); return 1
    print("✓ 双回读通过：标题不变、注记已清、正文≈完整母版（2000 字左右深度稿）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
