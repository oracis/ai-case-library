#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 4 条新补公众号孤儿的 published_at 校正为公开页真时点（默认干跑）。

为什么还要这一步
----------------
`backfill_wx_orphans_20261130.py` 的 published_at 取自 `wechat_standalone.json`
的历史旁证，但那批时点其实是**建稿/草稿流转时间**，不是公开页展示的发表时间。
逐条真开公开页读到的时间（2026-11-30 14:0x 实测）：

  upvoty                   2026-11-06 13:48  （standalone 记 13:52）
  ep-004-quake             2026-10-31 23:18  （standalone 记 20:44，差 2h34m）
  ep-002-2048              2026-10-31 22:56  （standalone 记 23:00）
  ep-001-super-mario-bros  2026-10-31 22:47  （standalone 记 22:52）

按 #246 口径 `published_at` 要真时点，且 `ext-ep-003-freedoom` 已按公开页
23:03 入账 ⇒ 这里统一校正，避免同一批游戏厅稿两套时间。

只改 published_at（db 同步 updated_at / manifest 同步 at），不碰 id、标题、
URL、status、note。任一表当前值与预期旧值不符则 refuse，不猜、不覆盖。

用法::
    python scripts/_oneoff/fix_wx_orphan_published_at_20261130.py
    python scripts/_oneoff/fix_wx_orphan_published_at_20261130.py --apply
"""
import argparse
import datetime
import os
import shutil
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import atomicio  # noqa: E402
from multiplatform import state  # noqa: E402

PUB_JSON = os.path.join(ROOT, "data", "wechat_published.json")
STANDALONE = os.path.join(ROOT, "data", "wechat_standalone.json")
MANIFEST = os.path.join(ROOT, "data", "publish_manifest.json")
DB = os.path.join(ROOT, "data", "ledger.db")
TMP = os.path.join(ROOT, "tmp")

# key -> (standalone 旧值, 公开页真值, 线上真 id)
TIMES = {
    "upvoty": ("2026-11-06 13:52", "2026-11-06 13:48", "2247485022"),
    "ep-004-quake": ("2026-10-31 20:44", "2026-10-31 23:18", "2247484937"),
    "ep-002-2048": ("2026-10-31 23:00", "2026-10-31 22:56", "2247484935"),
    "ep-001-super-mario-bros": ("2026-10-31 22:52", "2026-10-31 22:47",
                                "2247484934"),
}


def check(pub, sa, manifest, drows):
    """旧值→待改；新值→已校正跳过；别的→refuse（不猜、不覆盖）。"""
    errors, todo = [], []
    for key, (old, new, pid) in TIMES.items():
        row_errors = []
        for label, got in (
                ("wechat_published", (pub.get(key) or {}).get("published_at")),
                ("wechat_standalone", (sa.get(key) or {}).get("published_at")),
                ("manifest", ((manifest.get(key) or {}).get("wechat") or {})
                 .get("published_at")),
                ("db", drows.get(key))):
            if got is None:
                row_errors.append("%s: %s 缺记录" % (key, label))
            elif isinstance(got, tuple):
                # db 返回 (published_at, remote_id)
                if str(got[1] or "") != pid or got[0] not in (old, new):
                    row_errors.append(
                        "%s: db published_at=%r remote_id=%r，预期 %s→%s/%s"
                        % (key, got[0], got[1], old, new, pid))
            elif got not in (old, new):
                row_errors.append("%s: %s published_at=%r，预期 %s→%s"
                                  % (key, label, got, old, new))
        if row_errors:
            errors.extend(row_errors)
            continue
        # 四表一致地停留在新值 ⇒ 已校正过，幂等跳过
        vals = ((pub.get(key) or {}).get("published_at"),
                (sa.get(key) or {}).get("published_at"),
                ((manifest.get(key) or {}).get("wechat") or {}).get("published_at"),
                (drows.get(key) or (None,))[0])
        if all(v == new for v in vals):
            print("  [skip] %s 已校正到 %s" % (key, new))
        else:
            todo.append((key, old, new, pid))
    return todo, errors


def db_rows():
    uri = "file:%s?mode=ro" % DB.replace("\\", "/")
    conn = sqlite3.connect(uri, uri=True)
    try:
        return {r[0]: (r[1], r[2]) for r in conn.execute(
            "select case_id, published_at, remote_id from platform_posts "
            "where platform='wechat'")}
    finally:
        conn.close()


def backup(stamp):
    os.makedirs(TMP, exist_ok=True)
    for p in (PUB_JSON, STANDALONE, MANIFEST, DB):
        bak = os.path.join(TMP, "%s.bak-%s" % (os.path.basename(p), stamp))
        shutil.copy2(p, bak)
        print("  [backup] %s" % bak)


def apply_changes(todo, stamp):
    backup(stamp)
    pub = atomicio.read_json(PUB_JSON, {})
    sa = atomicio.read_json(STANDALONE, {})
    for key, _old, new, _pid in todo:
        pub[key]["published_at"] = new
        sa[key]["published_at"] = new
    atomicio.write_json(PUB_JSON, pub, indent=2, sort_keys=False,
                        newline="\r\n", trailing_newline=False)
    atomicio.write_json(STANDALONE, sa, indent=2, sort_keys=False,
                        newline="\r\n", trailing_newline=True)

    conn = sqlite3.connect(DB)
    try:
        for key, _old, new, pid in todo:
            cur = conn.execute(
                "update platform_posts set published_at=?, updated_at=? "
                "where case_id=? and platform='wechat' and remote_id=?",
                (new, new, key, pid))
            if cur.rowcount != 1:
                raise RuntimeError("db 更新 %s 影响 %d 行，预期 1" % (key, cur.rowcount))
        conn.commit()
    finally:
        conn.close()

    for key, _old, new, _pid in todo:
        state.patch_manifest_one(key, "wechat",
                                 {"published_at": new, "at": new}, MANIFEST)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    pub = atomicio.read_json(PUB_JSON, {})
    sa = atomicio.read_json(STANDALONE, {})
    manifest = state.load_manifest_json(MANIFEST)
    todo, errors = check(pub, sa, manifest, db_rows())
    for key, old, new, pid in todo:
        print("  [todo] %s (%s): %s -> %s" % (key, pid, old, new))
    if errors:
        print("\n✗ refuse：")
        for e in errors:
            print("  - " + e)
        raise SystemExit(2)
    if not todo:
        print("\n✓ 4 条 published_at 已校正，0 变更。")
        return
    if not args.apply:
        print("\n干跑：需校正 %d 条。确认后加 --apply。" % len(todo))
        return
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    apply_changes(todo, stamp)
    print("\n✓ 已校正 %d 条 published_at。" % len(todo))


if __name__ == "__main__":
    main()
