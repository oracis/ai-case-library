# -*- coding: utf-8 -*-
"""单条补账：小红书 fastwrite-io 发表成功但脚本没对上案例 id。

db 一行 UPDATE（保留 note / remote_id 空，等 user/posted 逐字回填）；
JSON 镜像单条追加；manifest 单条 patch（存在才改）。不整本重建。
"""
import json
import os
import shutil
import sqlite3
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from atomicio import write_json  # noqa: E402

DB = os.path.join(ROOT, "data", "ledger.db")
XJ = os.path.join(ROOT, "data", "xhs_published.json")
MJ = os.path.join(ROOT, "data", "publish_manifest.json")
CID = "fastwrite-io"
TITLE = "fastwrite.io：提升学术写作"
NOW = time.strftime("%Y-%m-%d %H:%M")


def main():
    bak = os.path.join(ROOT, "tmp", "ledger_backup_xhs_fastwrite_1203.db")
    shutil.copyfile(DB, bak)
    print("备份", os.path.relpath(bak, ROOT))

    con = sqlite3.connect(DB)
    try:
        cur = con.execute(
            "update platform_posts set state='published', published_at=?, "
            "updated_at=?, title=? where case_id=? and platform='xhs' "
            "and state='draft' and remote_id=''",
            (NOW, NOW, TITLE, CID))
        if cur.rowcount != 1:
            already = con.execute(
                "select state from platform_posts where case_id=? "
                "and platform='xhs' and state='published'", (CID,)).fetchone()
            if already:
                con.commit()
                print("[idempotent] db 已是 published，跳过 UPDATE")
            else:
                con.rollback()
                raise SystemExit("✗ db UPDATE rowcount=%s（期望 1），已回滚"
                                 % cur.rowcount)
        else:
            con.commit()
        row = con.execute(
            "select case_id,state,remote_id,published_at,title,note "
            "from platform_posts where case_id=? and platform='xhs'", (CID,)).fetchone()
        print("DB", row)
    finally:
        con.close()

    x = json.load(open(XJ, encoding="utf-8"))
    if not any(str(i.get("id", "")).lower() == CID for i in x):
        x.append({"id": CID, "at": NOW, "title": TITLE,
                  "note": "2026-12-03 有头 CDP 发出（headless 图片体检挂起）；"
                          "回读命中已发布列表且 URL 跳转；note_id 待 user/posted 回填"})
        write_json(XJ, x)
        print("JSON 追加 1 条，共 %d" % len(x))
    else:
        print("JSON 已有该 case，未改")

    m = json.load(open(MJ, encoding="utf-8"))
    if CID in m and isinstance(m[CID].get("xhs"), dict):
        w = m[CID]["xhs"]
        w.update({"state": "published", "title": TITLE, "published_at": NOW,
                  "note": "12-03 有头 CDP 发表成功，双回读通过"})
        write_json(MJ, m)
        print("manifest", json.dumps(w, ensure_ascii=False)[:240])
    else:
        print("manifest 无该 case.xhs 记录，跳过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
