# -*- coding: utf-8 -*-
"""把 B站一号已发布稿 ext-ep-008-mindustry(aid 54366835) 的正文整篇换成厚稿。

2026-12-14 用户「B站一号 1171 字薄稿换厚」：线上正文实测 1088 字。
edit_times=3/editable=0 —— UI 不可编辑，但 edit/opus 接口层不拦（CHANGELOG #328 实战）。
保留线上标题（游戏厅：Mindustry）与封面，只替换 opus.content.paragraphs。

用法（9223 headed 同命令内）：
  python scripts/_oneoff/update_mindustry_bili_body_20261214.py --dry
  python scripts/_oneoff/update_mindustry_bili_body_20261214.py --go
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

AID = "54366835"
# 昨天 LLM 扩写的合格厚稿（可转正文 2439 字）。注意 out/articles/ 那份是
# body_char_count 对 HTML style 属性虚高计数的假厚稿（真实仅 1306 字），不可用。
HTML = ROOT + "/out/bili/ext-ep-008-mindustry/article.html"
BLOCK_RE = re.compile(r"<(h[1-6]|p|blockquote|li|div)\b[^>]*>(.*?)</\1\s*>", re.S | re.I)
NEW_HEAD = "Mindustry 是一款开源的沙盒塔防"   # 厚稿正文必含句
OLD_HEAD = "「游戏厅」栏目，每期只讲一款游戏"  # 薄稿首句，换后必须消失


def clean_html(raw):
    """剥补稿产物污染：重复标题段、空段、Markdown # 标记（曾被 html.escape 转可见）。"""
    m = re.search(r"<h1[^>]*>(.*?)</h1>", raw, re.S | re.I)
    title = re.sub(r"<[^>]+>", "", m.group(1)).strip() if m else ""

    def fix(mm):
        tag, inner = mm.group(1).lower(), mm.group(2)
        txt = re.sub(r"<[^>]+>", "", inner).strip()
        if tag != "p":
            return mm.group(0)
        if not txt or txt == title:
            return ""  # 空段 + 重复标题（补稿产物里出现 3 次）
        if txt.startswith("#"):
            return "<h2>%s</h2>" % re.sub(r"^#+\s*", "", txt)
        return mm.group(0)

    return BLOCK_RE.sub(fix, raw)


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


def flat_text(paras):
    return "".join((p.get("text", {}).get("nodes", [{}])[0].get("word", {}).get("words", ""))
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
    old_txt = flat_text(old_paras)
    print("[old] 标题=%r 段数=%d 正文字数=%d" % (old_title, len(old_paras), len(old_txt)), flush=True)
    if old_title != "游戏厅：Mindustry":
        raise SystemExit("线上标题不符预期，停手：%r" % old_title)
    if len(old_txt) >= 2000:
        raise SystemExit("线上已是厚稿(%d 字)，不做无意义空改" % len(old_txt))

    html = clean_html(open(HTML, encoding="utf-8").read())
    new_paras = paragraphs_from_html(html)
    new_txt = flat_text(new_paras)
    print("[new] 段数=%d 正文字数=%d" % (len(new_paras), len(new_txt)), flush=True)
    assert len(new_txt) >= 2000, "新稿不足 2000 字"
    assert len(new_txt) > len(old_txt) * 2, "新稿字数应显著多于薄稿"
    assert NEW_HEAD in new_txt and OLD_HEAD not in new_txt, "厚稿首句/薄稿首句校验失败"
    assert "出处：" not in new_txt, "来源元叙述红线"
    assert "Mindustry：把塔防和工厂自动化叠在一起" not in new_txt, "重复标题未剥净"
    assert not re.search(r"#[^\s#]", new_txt), "Markdown # 标记仍可见"
    print("[new] 首段=%r" % new_txt[:60], flush=True)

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
    time.sleep(5)
    v2 = bep.article_view(cdp, AID)
    p2 = (v2.get("opus") or {}).get("content", {}).get("paragraphs") or []
    t2 = flat_text(p2)
    print("[回读] 段数=%d 正文字数=%d edit_times=%s"
          % (len(p2), len(t2), v2.get("edit_times")), flush=True)
    print("[回读] 厚稿首句命中=%s | 薄稿句残留=%s"
          % (NEW_HEAD in t2, OLD_HEAD in t2), flush=True)
    cov = ((v2.get("opus") or {}).get("article") or {}).get("cover") or []
    print("[回读] 标题=%r 封面=%s" % ((v2.get("opus") or {}).get("title"), bool(cov)), flush=True)
    if len(t2) < 2000 or OLD_HEAD in t2:
        print("✗ 回读不合格", flush=True)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
