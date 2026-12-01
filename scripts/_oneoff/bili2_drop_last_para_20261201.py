#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""B站二号已发布专栏：删掉正文末尾指定那一段（其余段原样回传）。

背景：`drafts/deep/uizze-bili2.md` 文末原有一句独立成段的
「数据是 2026-10-14 的快照，不是现值。」，2026-12-01 13:4x 用户裁定这句不需要，
本地已删；这篇（aid=54165760）已发布上线，正文里同段也要删掉。

链路（9224 = 二号）：
  1) `article_view` 读 opus.content.paragraphs
  2) 逐段取纯文本，定位**完全等于**目标句的那一段（必须恰好一段，否则 refuse）
  3) `build_edit_arg` 原样回传其余段与标题，只少一段
  4) `edit/opus` 提交
  5) 独立回读：段数 15→14、目标句不存在、其余 14 段文本逐段一致

⚠ 只删这一段，不做任何改写；找不到 / 命中多段 一律 refuse，不提交。

用法：
  python -X utf8 scripts/_oneoff/bili2_drop_last_para_20261201.py --aid 54165760
  ... --go
"""
import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
           "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)
os.environ.setdefault("NO_PROXY", "*")

import bili_draft_api as ba              # noqa: E402
import bili_edit_published as EP         # noqa: E402
import wechat_publish as wp              # noqa: E402

PORT = int(os.environ.get("CDP_BILI_PORT") or 9224)
TARGET = "数据是 2026-10-14 的快照，不是现值。"


def para_text(p):
    nodes = ((p.get("text") or {}).get("nodes")) or []
    out = []
    for n in nodes:
        w = n.get("word")
        if isinstance(w, dict):
            out.append(w.get("words") or "")
    return "".join(out).strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--aid", required=True)
    ap.add_argument("--text", default=TARGET)
    ap.add_argument("--go", action="store_true")
    a = ap.parse_args()

    cdp = wp.CDP(PORT)
    ba._bili_tab(cdp)
    view = EP.article_view(cdp, a.aid)
    paras = ((view.get("opus") or {}).get("content") or {}).get("paragraphs") or []
    texts = [para_text(p) for p in paras]
    hits = [i for i, t in enumerate(texts) if t == a.text]
    print("aid=%s 段数=%d 命中=%s edit_times=%s editable=%s" % (
        a.aid, len(paras), hits, view.get("edit_times"), view.get("editable")))
    if len(hits) != 1:
        raise SystemExit("✗ 目标句命中 %d 段（要求恰好 1 段），不提交" % len(hits))
    idx = hits[0]
    print("将删除第 %d 段：%s" % (idx, texts[idx][:60]))
    if not a.go:
        print("[dry] 加 --go 提交。其余 %d 段原样回传。" % (len(paras) - 1))
        return 0

    keep = [p for i, p in enumerate(paras) if i != idx]
    keep_texts = [t for i, t in enumerate(texts) if i != idx]
    try:
        mid = ba.my_mid(cdp)
    except Exception:                                        # noqa: BLE001
        mid = 0
    arg = EP.build_edit_arg(view, mid=mid)
    arg["opus_req"]["opus"]["content"]["paragraphs"] = keep
    print("提交 edit/opus（%d 段）" % len(keep))
    r = EP.edit_opus(cdp, arg)
    print("resp: %s" % json.dumps(r, ensure_ascii=False)[:200])
    if r.get("code") != 0:
        print("✗ 提交失败 code=%s" % r.get("code"))
        return 1

    print("… 等 20s 再回读")
    time.sleep(20)
    ba._bili_tab(cdp)
    after = EP.article_view(cdp, a.aid)
    ap_paras = ((after.get("opus") or {}).get("content") or {}).get("paragraphs") or []
    ap_texts = [para_text(p) for p in ap_paras]
    print("① 回读段数：%d → %d" % (len(paras), len(ap_texts)))
    gone = a.text not in ap_texts
    same = ap_texts == keep_texts
    print("② 目标句已消失：%s" % gone)
    print("③ 其余段逐段一致：%s" % same)
    if not (gone and same):
        diff = [(i, x[:30], (ap_texts[i][:30] if i < len(ap_texts) else "-"))
                for i, x in enumerate(keep_texts) if i >= len(ap_texts) or ap_texts[i] != x]
        print("   差异 %d 处：%s" % (len(diff), diff[:3]))
        return 1
    print("✅ 完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
