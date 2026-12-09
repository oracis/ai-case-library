#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""一次性：把 B站一号 FIFO 队首 ai-voice-calls 草稿（aid=344832）正文
按 2026-12-08 回源真值重写的深度母版整篇灌回（用户裁定「按回源新值重写厚再发」）。

原稿硬伤：标题带金额+来源句「MRR $335，TrustMRR 实时核对」、
客单价 $167.5 模型除法、备注堆内部注记（⚠历史峰值/队列缓存/本条以实测为准）。
台账已按回源更新为 MRR $326 / 近30天 $325 / 累计 $3564（2026-12-08 同步）。
深度母版 drafts/deep/ai-voice-calls.md（2699 字）已清全部红线。

做法：md → strip_source_links → md_to_blocks → blocks_to_html（与 cmd_draft
同一条管线，保证「改出来的」与「以后重建的」逐字一致）→ 从 draft/view 抄
title/image_urls/发布参数 → build_arg → save_draft 更新原草稿（article_id 不变）。
双回读：draft/view + 编辑页 innerText，都要求新值命中、旧值清零。

用法（同一条命令内起 9223 chrome-debug-profile）：
    python scripts/_oneoff/fix_bili1_voice_body_20261208.py --dry
    python scripts/_oneoff/fix_bili1_voice_body_20261208.py --go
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

import chrome_cdp_launch as L          # noqa: E402
import cdp_core                        # noqa: E402
import bili_draft_api as api           # noqa: E402
import toutiao_publish as tt           # noqa: E402
import wechat_publish as wp            # noqa: E402

AID = "344832"
MD = os.path.join(ROOT, "drafts", "deep", "ai-voice-calls.md")
TITLE = "AI voice calls：用现成 API 拼起来的语音外呼生意"
EDITOR_URL = "https://member.bilibili.com/york/read-editor?aid=%s"
JS_READ_EDITOR = r"""(function(){
  var el = document.querySelector('.tiptap.ProseMirror.eva3-editor');
  return JSON.stringify({ok: !!el, t: el ? (el.innerText || '') : ''});
})()"""

MUST_HAVE = ["数据时点", "326", "325", "3,564"]
MUST_GONE = ["MRR $335", "MRR$335", "TrustMRR 实时核对", "客单价为",
             "167.5", "历史峰值", "队列缓存", "本条以实测为准"]


def norm(s):
    t = re.sub(r"<[^>]+>", "", str(s or ""))
    return re.sub(r"\s+", "", html.unescape(t)).strip()


def build_body():
    md = open(MD, encoding="utf-8").read()
    # 去掉安装用 source 注释块（注释本身不会进 blocks，但保险）
    md, dropped = tt.strip_source_links(md)
    body = tt.blocks_to_html(tt.md_to_blocks(md), footer=False)
    return body, norm(body), dropped


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--go", action="store_true")
    ap.add_argument("--port", type=int, default=0)
    a = ap.parse_args()
    if not (a.dry or a.go):
        raise SystemExit("需 --dry 或 --go")
    port = a.port or L.PLAT_PORT

    body, body_norm, dropped = build_body()
    print("[body] %d 字节 / 归一 %d 字 / 来源注释丢弃 %d"
          % (len(body), len(body_norm), dropped))
    for good in MUST_HAVE:
        if good not in body_norm:
            raise SystemExit("母版缺新值 %r" % good)
    for bad in MUST_GONE:
        if bad in body_norm:
            raise SystemExit("母版仍含旧值 %r" % bad)
    if a.dry:
        print("[dry] 不写平台草稿")
        return 0

    cdp = cdp_core.CDP(port)
    api._bili_tab(cdp)
    old = api.view_draft(cdp, AID) or {}
    if not old:
        raise SystemExit("读不到草稿 %s" % AID)
    print("[old] 标题《%s》正文 %d 字" % ((old.get("title") or "")[:30],
                                       len(norm(old.get("content")))))

    arg = api.build_arg(
        TITLE, body, article_id=AID,
        image_urls=(old.get("origin_image_urls") or old.get("image_urls")),
        private_pub=old.get("private_pub", 2),
        original=old.get("original", 0),
        reprint=old.get("reprint", 1))
    out = api.save_draft(cdp, arg)
    if not isinstance(out, dict) or out.get("code") != 0:
        raise SystemExit("✗ draft/add 失败：%s" % json.dumps(out, ensure_ascii=False)[:200])
    print("[save] code=0，article_id 保持 %s" % AID)
    try:
        cdp.close()
    except Exception:
        pass
    time.sleep(2)

    # 独立回读 1：draft/view 接口
    cdp2 = cdp_core.CDP(port)
    api._bili_tab(cdp2)
    after = api.view_draft(cdp2, AID) or {}
    got = norm(after.get("content"))
    print("[readback/api] 标题《%s》正文 %d 字" % ((after.get("title") or "")[:30], len(got)))
    for good in MUST_HAVE:
        if good not in got:
            raise SystemExit("✗ 接口回读缺新值 %r" % good)
    for bad in MUST_GONE:
        if bad in got:
            raise SystemExit("✗ 接口回读仍含旧值 %r" % bad)
    if (after.get("title") or "").strip() != TITLE:
        raise SystemExit("✗ 接口回读标题不符：%s" % after.get("title"))

    # 独立回读 2：编辑页 innerText
    tid = cdp2.new_target(EDITOR_URL % AID)["id"]
    time.sleep(6)
    sub = cdp_core.CDP(port)
    if not sub.connect_target(tid):
        raise SystemExit("✗ 编辑页 target 连不上")
    txt = ""
    for _ in range(4):
        try:
            r = json.loads(sub.eval(JS_READ_EDITOR, refresh_context=True) or "{}")
            txt = norm(r.get("t"))
        except Exception as e:
            print("  [editor] %s" % str(e)[:60])
        if len(txt) > 500:
            break
        time.sleep(2)
    print("[readback/editor] %d 字" % len(txt))
    for good in MUST_HAVE:
        if good not in txt:
            raise SystemExit("✗ 编辑页回读缺新值 %r" % good)
    for bad in MUST_GONE:
        if bad in txt:
            raise SystemExit("✗ 编辑页回读仍含旧值 %r" % bad)
    try:
        sub.close_target(tid)
    except Exception:
        pass
    print("✓ 双回读通过：ai-voice-calls 草稿已按回源真值重写为深度稿")
    return 0


if __name__ == "__main__":
    sys.exit(main())
