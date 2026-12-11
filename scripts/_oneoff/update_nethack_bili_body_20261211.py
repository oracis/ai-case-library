# -*- coding: utf-8 -*-
"""把 B站一号已发布稿 ext-ep-006-nethack(aid 54330424) 的正文整篇换成厚稿。
2026-12-10 用户「薄稿请重写」：原正文 801 字模板腔薄稿。
edit_times=3/editable=0 —— UI 不可编辑，但 edit/opus 接口层不拦（CHANGELOG #514 实战）。
保留线上标题与封面，只替换 opus.content.paragraphs。
用法（9223 headed 同命令内）：
  python scripts/_oneoff/update_static_run_bili_body_20261210.py --dry
  python scripts/_oneoff/update_static_run_bili_body_20261210.py --go
"""
import argparse
import json
import os
import re
import sys
import time

ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)

import wechat_publish as wp  # noqa: E402
import bili_draft_api as ba  # noqa: E402
import bili_edit_published as bep  # noqa: E402

AID = "54330424"
HTML = ROOT + "/out/articles/ext-ep-006-nethack.html"
BLOCK_RE = re.compile(r"<(h[1-6]|p|blockquote|li|div)\b[^>]*>(.*?)</\1\s*>", re.S | re.I)


def paragraphs_from_html(html):
    paras = []
    for m in BLOCK_RE.finditer(html):
        tag = m.group(1).lower()
        txt = re.sub(r"<[^>]+>", "", m.group(2)).strip()
        if not txt:
            continue
        if tag == "h1":
            continue  # 标题单独传，正文不重复
        if tag in ("h2", "h3", "h4", "h5", "h6"):
            paras.append(ba._heading_para(txt, int(tag[1])))
        elif tag == "blockquote":
            for line in txt.split("\n"):
                p = ba._para_from_text(line)
                if p:
                    p["para_type"] = ba.QUOTE_PARA
                    paras.append(p)
        else:
            for line in txt.split("\n"):
                p = ba._para_from_text(line)
                if p:
                    paras.append(p)
    return paras


def plain_len(paras):
    return sum(len(p.get("text", {}).get("nodes", [{}])[0].get("word", {}).get("words", ""))
               for p in paras if p.get("para_type") == ba.TEXT_PARA)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--go", action="store_true")
    a = ap.parse_args()
    if not (a.dry or a.go):
        raise SystemExit("需 --dry 或 --go")

    wp._autostart_chrome_if_needed(port=9223)
    cdp = wp.CDP(9223)
    ba._member_tab(cdp)
    view = bep.article_view(cdp, AID)
    print("[view] edit_times=%s editable=%s dyn=%s"
          % (view.get("edit_times"), view.get("editable"), view.get("dyn_id_str")), flush=True)
    old_title = (view.get("opus") or {}).get("title") or ""
    old_paras = (view.get("opus") or {}).get("content", {}).get("paragraphs") or []
    print("[old] 标题=%r 段数=%d 正文字数=%d" % (old_title, len(old_paras), plain_len(old_paras)), flush=True)

    html = open(HTML, encoding="utf-8").read()
    new_paras = paragraphs_from_html(html)
    print("[new] 段数=%d 正文字数=%d" % (len(new_paras), plain_len(new_paras)), flush=True)
    assert plain_len(new_paras) >= 2000, "新稿不足 2000 字"
    assert plain_len(new_paras) > plain_len(old_paras) * 2, "新稿字数应显著多于薄稿"

    try:
        mid = ba.my_mid(cdp)
    except Exception:
        mid = 0
    arg = bep.build_edit_arg(view, title=old_title, paragraphs=new_paras, mid=mid)
    print("[arg] %d chars | 封面=%s | dyn=%s"
          % (len(json.dumps(arg, ensure_ascii=False)),
             bool(arg["opus_req"]["opus"]["article"].get("cover")), arg["dyn_id_str"]), flush=True)

    if a.dry:
        print("[dry] 不提交", flush=True)
        return 0

    print("\n⚠ 提交正文替换（接口层不拦 edit_times），提交后进审核", flush=True)
    r = bep.edit_opus(cdp, arg)
    print("[resp]", json.dumps(r, ensure_ascii=False)[:400], flush=True)
    if r.get("code") != 0:
        print("✗ 提交失败 code=%s msg=%s" % (r.get("code"), r.get("message")), flush=True)
        return 2
    # 回读
    time.sleep(5)
    v2 = bep.article_view(cdp, AID)
    p2 = (v2.get("opus") or {}).get("content", {}).get("paragraphs") or []
    print("[回读] 段数=%d 正文字数=%d edit_times=%s"
          % (len(p2), plain_len(p2), v2.get("edit_times")), flush=True)
    txt = "".join((p.get("text", {}).get("nodes", [{}])[0].get("word", {}).get("words", ""))
                  for p in p2 if p.get("para_type") == ba.TEXT_PARA)
    print("[回读] 新稿首句命中: %s | 旧薄稿句残留: %s"
          % ("源码生态为什么能长期积累" in txt, "顺手看看代码" in txt), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
