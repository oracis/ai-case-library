# -*- coding: utf-8 -*-
"""B站二号 cooldock 补账：把「其实已发」的真值写进三本账（默认干跑）。

背景（2026-12-04）
------------------
12-04 早 `publish-ai` 建草稿 380886 后 SIGTERM，`send-draft` 两次 SIGTERM(480s)，
回读草稿返 `47030 该草稿已失效`、已发表列表 8 页无 Cooldock ⇒ 当时判「渠道侧
静默扣稿」记阻塞、db 无行。11:00 重查发现**稿子真发出去了**：空间列表 29→30 条，
首条 aid=54216166，article/view 正文 3309 字、关键词全中。

与 12-02 mausbot 完全同型（aid 重分配 380628→54184033）：草稿被发布消费后
`47030` 是正常表现，已发表列表有延迟，查早了会误判成丢稿。

真值来源：`article/view(54216166)` → publish_time=1796342866 = 2026-12-04 08:07:46，
ctime=1796342358 = 07:59:18（建草稿），state=0，edit_times=3。

用法::

    python -X utf8 scripts/_oneoff/backfill_bili2_cooldock_20261204.py           # 干跑
    python -X utf8 scripts/_oneoff/backfill_bili2_cooldock_20261204.py --apply   # 真写
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import db                          # noqa: E402
import publish_one as PO           # noqa: E402
from multiplatform.state import patch_manifest_one   # noqa: E402

CID = "cooldock"
PLAT = "bilibili2"
AID = "54216166"
DRAFT = "380886"
# 接口只回前 30 字，真实标题取稿件 h1（35 字）
TITLE = "Cooldock 是一款让 Mac 程序坞支持深度个性化的桌面增强工具"
URL = "https://www.bilibili.com/read/cv54216166"
PUB_AT = "2026-12-04 08:07"          # 平台 publish_time 真值，非 now()
NOTE = ("publish-ai 建草稿 380886 → send-draft 两次 SIGTERM；草稿回 47030 已失效"
        "（发布消费的正常表现）、旧 aid -404；aid 重分配 380886→54216166，"
        "列表延迟后按标题命中补账（12-02 mausbot 同型）")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真写三本账")
    a = ap.parse_args()
    now = time.strftime("%Y-%m-%d %H:%M")

    print("=== 计划写入 ===")
    print("  db.platform_posts: (%s, %s) state=published remote_id=%s draft_id=%s "
          "published_at=%s" % (CID, PLAT, AID, DRAFT, PUB_AT))
    print("  publish_manifest.json: %s.%s" % (CID, PLAT))
    print("  publish_kind_log.json: records.bilibili2 += %s @ %s" % (CID, PUB_AT))

    # 幂等：已有 published 行就不重复插
    conn = db.get_conn()
    try:
        row = conn.execute(
            "SELECT id, state, remote_id FROM platform_posts WHERE case_id=? AND platform=?",
            (CID, PLAT)).fetchone()
    finally:
        db.close_conn()
    print("  db 现状: %s" % (dict(row) if row else "无行"))

    if not a.apply:
        print("\n[干跑] 加 --apply 才写")
        return 0

    if row and row["state"] == "published" and str(row["remote_id"]) == AID:
        print("  db 已是目标状态，跳过 INSERT")
    else:
        conn = db.get_conn()
        try:
            db.upsert_post(conn, CID, PLAT, {
                "state": "published",
                "remote_id": AID,
                "url": URL,
                "title": TITLE,
                "draft_id": DRAFT,
                "attempt": 0,
                "published_at": PUB_AT,
                "updated_at": now,
                "note": NOTE,
            })
            conn.commit()
        finally:
            db.close_conn()
        print("  ✓ db 已写入")

    node = patch_manifest_one(CID, PLAT, {
        "at": PUB_AT,
        "state": "published",
        "title": TITLE,
        "remote_id": AID,
        "url": URL,
        "draft_id": DRAFT,
        "published_at": PUB_AT,
        "note": NOTE,
    })
    print("  ✓ manifest 已 patch: %s" % json.dumps(node, ensure_ascii=False)[:220])

    added = PO._append_kind_log(PLAT, CID,
                                note="列表延迟误判为阻塞，补账；aid 380886→54216166",
                                at=PUB_AT)
    print("  ✓ 档期日志 %s" % ("已补" if added else "已存在，跳过"))

    # 回读验证
    print("\n=== 回读验证 ===")
    conn = db.get_conn()
    try:
        r = conn.execute(
            "SELECT case_id, platform, state, remote_id, draft_id, published_at, title "
            "FROM platform_posts WHERE case_id=? AND platform=?", (CID, PLAT)).fetchone()
    finally:
        db.close_conn()
    print("  db: %s" % (dict(r) if r else "仍无行 ✗"))
    m = json.load(open(os.path.join(ROOT, "data", "publish_manifest.json"), encoding="utf-8"))
    print("  manifest: %s" % json.dumps((m.get(CID) or {}).get(PLAT) or {}, ensure_ascii=False)[:220])
    k = json.load(open(os.path.join(ROOT, "data", "publish_kind_log.json"), encoding="utf-8"))
    print("  kind_log 今日 bilibili2: %s" % json.dumps(
        [x for x in k["records"].get(PLAT, []) if str(x.get("at", "")).startswith("2026-12-04")],
        ensure_ascii=False))
    print("\nDONE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
