#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""体检两项收尾（用户「ext-top-arcade-78 和 autoreels-ai 也一起修了」）。

两篇都是腾讯云稿，已用「匿名公开页 + 登录态 articleList 三视图 + 回收站」双路确证：

1. ext-top-arcade-78 / tencentcloud / 文章 2803494：
   - 公开页 HTTP 200，线上标题「把街机游戏拆成引擎：渲染分层与固定步长的取舍」
   - 登录态 hostStatus=2（已发布）在线；db 存的是发稿期旧标题
   - ⇒ 只补正 title 为线上真值（不动状态），note 追加说明。按 #83 反向同步。

2. autoreels-ai / tencentcloud / 文章 2779407：
   - 公开页 HTTP 404；登录态 0/2/3 三视图都没有；回收站 hostStatus=6 命中
   - ⇒ 已删进回收站（用户手工删，同 TrustMRR），state published→deleted
   - ⚠ 不用 pub_reconcile 的通用 --apply-cloud（它把 GONE 降级到 auditing=未确认，
     那是"读不到≠没有"的保守口径；这里有回收站硬证据，deleted 更准确）。

db 走 db.upsert_post 单行改；manifest 走 pub_reconcile.patch_manifest + dump_manifest_text
（项目唯一写盘口径，保持 indent/尾换行，绝不手工整本 dump）。

用法：--dry 只打印；去掉 --dry 执行。
"""
import argparse
import json
import os
import sys

ROOT = __file__.rsplit("scripts", 1)[0].rstrip("\\/")
sys.path.insert(0, ROOT + "/scripts")

import db
import pub_reconcile as PR
from multiplatform.state import dump_manifest_text

PF = "tencentcloud"
TODAY = "2026-12-14"

OLD_TITLE = "78 个开源街机仓库的结构对比：引擎派与裸写派"
NEW_TITLE = "把街机游戏拆成引擎：渲染分层与固定步长的取舍"

NOTE_TITLE = (" [2026-12-14 体检收尾] 公开页 HTTP 200、线上标题「%s」，"
              "登录态 articleList hostStatus=2 在线；db 存发稿期旧标题"
              "「%s」，按 #83 平台侧同步反向补正 title，状态不动。"
              % (NEW_TITLE, OLD_TITLE))
NOTE_GONE = (" [2026-12-14 体检收尾] 公开页 HTTP 404；登录态 articleList "
             "hostStatus=0/2/3 三视图均无此文；回收站 hostStatus=6 命中"
             "（与 2777761 同批）。判已删进回收站（用户手工删，同 TrustMRR），"
             "state published→deleted，remote_id/url/published_at 保留作历史证据。")


def note_of(old, tip):
    return str(old or "") + tip


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()

    recs = PR.load_rows(PF)
    changes = []          # (cid, row, force)
    man = {}

    r1 = recs.get("ext-top-arcade-78") or {}
    assert str(r1.get("remote_id")) == "2803494", r1
    assert r1.get("state") == "published", r1.get("state")
    assert r1.get("title") == OLD_TITLE, r1.get("title")
    new_note1 = note_of(r1.get("note"), NOTE_TITLE)
    changes.append(("ext-top-arcade-78",
                    {"title": NEW_TITLE, "note": new_note1}, False))
    # manifest 里此 case 的 tencentcloud 从无记录（null）⇒ 补一条完整镜像，
    # 而不是只写 title 留半条。字段取 db 真值（remote_id/url/state/at/attempt/
    # draft_id/title/note），保持与库一致。
    man[("ext-top-arcade-78", PF)] = {
        "at": r1.get("published_at") or r1.get("updated_at") or "",
        "attempt": r1.get("attempt", 0),
        "draft_id": r1.get("draft_id") or "",
        "error": new_note1.strip(),
        "remote_id": str(r1.get("remote_id") or ""),
        "state": r1.get("state") or "published",
        "title": NEW_TITLE,
        "url": r1.get("url") or "",
    }

    r2 = recs.get("autoreels-ai") or {}
    assert str(r2.get("remote_id")) == "2779407", r2
    assert r2.get("state") == "published", r2.get("state")
    new_note2 = note_of(r2.get("note"), NOTE_GONE)
    changes.append(("autoreels-ai",
                    {"state": "deleted", "note": new_note2}, True))
    man[("autoreels-ai", PF)] = {"state": "deleted", "error": new_note2.strip()}

    print("=== 改动预览 ===", flush=True)
    for cid, row, force in changes:
        print("  %s: %s (force=%s)" % (cid,
              {k: (v[:70] if isinstance(v, str) else v) for k, v in row.items()},
              force), flush=True)
    print("  manifest: %s" % {k: v for k, v in man.items()}, flush=True)
    if args.dry:
        print("（--dry：未写盘）", flush=True)
        return 0

    # db：逐条 upsert，带 force_state 允许 published → deleted（_STATE_RANK 会拒降级）
    conn = db.get_conn()
    try:
        for cid, row, force in changes:
            r = dict(row)
            if force:
                r["force_state"] = True
            db.upsert_post(conn, cid, PF, r)
    finally:
        db.close_conn()
    print("[db] 两条已更新", flush=True)

    # manifest：标准单条 patch + 唯一写盘口径
    d = json.loads(open(ROOT + "/data/publish_manifest.json", encoding="utf-8").read())
    for (cid, plat), rec in man.items():
        cur = dict((d.get(cid) or {}).get(plat) or {})
        cur.update(rec)
        d.setdefault(cid, {})[plat] = cur
    with open(ROOT + "/data/publish_manifest.json", "w", encoding="utf-8", newline="") as f:
        f.write(dump_manifest_text(d))
    json.loads(open(ROOT + "/data/publish_manifest.json", encoding="utf-8").read())
    print("[manifest] 两条已 patch，JSON 合法", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
