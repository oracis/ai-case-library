"""Regenerate local title artifacts after the 2026-10-14 title red-line fix.

Two pieces of local data carry the title that actually gets published:
  1. out/toutiao/<id>/meta.json  -- read by toutiao_publish at publish time
  2. data/publish_manifest.json  -- the four-platform ledger (wechat/toutiao/xhs
     title fields were never populated by publish; this makes them honest records)

Both are regenerated from the now-fixed title generators so local artifacts match
what re-save will push. Pure Python, no Chrome. Preserves file line endings.
"""
import os
import sys
import json

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import toutiao_publish as tp          # noqa: E402
import wechat_publish as wp           # noqa: E402
import xhs_publish as x              # noqa: E402

ROOT = tp.ROOT
CASES = tp.load_cases()
BY_ID = {c["id"]: c for c in CASES}


def main():
    # ---- 1) toutiao meta.json (build_article -> write_article) ----
    n_meta = 0
    for c in CASES:
        meta = tp.build_article(c)
        tp.write_article(meta)        # writes out/toutiao/<id>/{meta.json,article.html}
        n_meta += 1
    print("[1] regenerated toutiao meta.json for %d cases" % n_meta)

    # ---- 2) manifest wechat/toutiao/xhs title fields ----
    # 2026-11-03 切 SQLite：数据源走 Manifest（platform_posts 真值，load 自带
    # JSON fallback）；写回 = JSON 快照（原格式）+ db 逐条 UPDATE title。
    # 2026-11-30：改用**磁盘快照**做底座。`Manifest()` 的 data 是「JSON + db
    # 全表覆盖」，整本写回会把无关记录的历史漂移一起带进 diff。本工具只改
    # title，其余字段一个都不该动。
    from multiplatform import state as MS
    man = MS.load_manifest_json()

    fns = {
        "wechat": lambda c: wp.make_wechat_title(c),
        "toutiao": lambda c: tp.make_toutiao_title(c),
        "xhs": lambda c: x.make_xhs_title(c),
    }
    n_man = 0
    for cid, entry in man.items():
        c = BY_ID.get(cid)
        if not c:
            continue
        for plat, fn in fns.items():
            if plat in entry and isinstance(entry[plat], dict):
                entry[plat]["title"] = fn(c)
                n_man += 1

    mp = os.path.join(ROOT, "data", "publish_manifest.json")
    # 格式口径只认 `multiplatform.state.dump_manifest_text`（indent=2 +
    # sort_keys + 尾换行）。2026-11-30 事故：这里原来写死 indent=1，与磁盘
    # 现状不符 ⇒ 跑一次就把整本重排。
    from multiplatform.state import dump_manifest_text
    with open(mp, "w", encoding="utf-8", newline="\n") as f:
        f.write(dump_manifest_text(man))
    # db 侧只更新 title（别动 state/at/attempt —— 本工具只管标题）
    try:
        import db
        conn = db.get_conn()
        try:
            for cid, entry in man.items():
                for plat, fn in fns.items():
                    if plat in entry and isinstance(entry[plat], dict):
                        conn.execute(
                            "UPDATE platform_posts SET title=? "
                            "WHERE case_id=? AND platform=?",
                            (entry[plat].get("title") or "", cid, plat))
        finally:
            conn.commit()
            db.close_conn()
    except Exception as e:                             # noqa: BLE001
        print("⚠ db 同步失败（JSON 快照已写）：%s" % e)
    print("[2] updated manifest title fields for %d platform-entries" % n_man)


if __name__ == "__main__":
    main()
