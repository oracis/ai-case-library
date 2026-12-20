#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""腾讯云 genius-ai / sandra-ai 驳回改稿重提后第二次驳回：止损记账（2026-12-19）。

事实（登录态 articleList 回读，21:42:20 / 21:42:54）：
  - 2815819 genius-ai：hostStatus=3 status=3 reason「内容包含广告/引流信息」
  - 2815326 sandra-ai：hostStatus=3 status=3 reason「内容包含广告/引流信息」
  改后稿正文已无品牌名/外链/价格（2079 / 2182 字，三闸全绿），提交后约 1 分钟即被驳回，
  与历史上「账号级/平台级拦截」（harperai 4 连拒、easymix 5 连拒、stan 3 连拒）同形。

处置：
  - ledger.db 单行 UPDATE：state→rejected，note 只追加第二段驳回证据（备份先做）。
  - data/yun_finalize.json 单键更新 tc_state/tc_state_at/tc_article/title。
  - 不再重试写端点；驳回稿是否删进回收站留用户裁定。

用法：
    python -X utf8 scripts/_oneoff/mark_tc_rejected2_20261219.py          # 干跑
    python -X utf8 scripts/_oneoff/mark_tc_rejected2_20261219.py --yes    # 落库
"""
import argparse
import json
import os
import shutil
import sqlite3
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import atomicio  # noqa: E402

DB = os.path.join(ROOT, "data", "ledger.db")
YF = os.path.join(ROOT, "data", "yun_finalize.json")
BAK = os.path.join(ROOT, "tmp", "ledger_backup_tc_rejected2_20261219.db")
TAG = "[2026-12-19 21:42 第二次驳回]"

JOBS = {
    "genius-ai": {
        "article": "2815819", "draft": "366149",
        "title": "门店一体化后台的工程拆解：预约状态机、支付幂等与多租户",
        "audit_time": "2026-12-19 21:42:20",
    },
    "sandra-ai": {
        "article": "2815326", "draft": "365844",
        "title": "车行 AI 语音前台的工程拆解：实时链路、DMS 适配与状态一致性",
        "audit_time": "2026-12-19 21:42:54",
    },
}


def db_row(c, case):
    c.row_factory = sqlite3.Row
    r = c.execute("select * from platform_posts where platform='tencentcloud' "
                  "and case_id=?", (case,)).fetchone()
    return dict(r) if r else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--yes", action="store_true")
    a = ap.parse_args()

    conn = sqlite3.connect(DB)
    for case, j in JOBS.items():
        old = db_row(conn, case)
        print("[%s] db 改前:" % case, json.dumps(
            {k: old.get(k) for k in ("state", "remote_id", "draft_id", "title")},
            ensure_ascii=False))
    conn.close()

    yf = json.load(open(YF, encoding="utf-8"))
    for case, j in JOBS.items():
        print("[%s] yun_finalize 改前:" % case, json.dumps(
            {k: yf.get(case, {}).get(k) for k in
             ("tc_state", "tc_article", "tc_draft", "title")}, ensure_ascii=False))

    if not a.yes:
        print("\n（干跑）加 --yes 落库")
        return 0

    os.makedirs(os.path.dirname(BAK), exist_ok=True)
    shutil.copy2(DB, BAK)
    now = time.strftime("%Y-%m-%d %H:%M:%S")

    conn = sqlite3.connect(DB)
    for case, j in JOBS.items():
        old = db_row(conn, case)
        if TAG in (old.get("note") or ""):
            print("[%s] note 已有本次标记，跳过" % case)
            continue
        note = ((old.get("note") or "").strip() + " ‖ " if (old.get("note") or "").strip()
                else "") + (
            TAG + " 改稿重提（正文已去品牌名/外链，2079/2182 字三闸全绿）"
            "提交约 1 分钟后再次驳回：hostStatus=3 status=3 reason「内容包含广告/引流信息」"
            "（auditTime=%s）。与历史账号级拦截（harperai 4 连拒 / easymix 5 连拒 / "
            "stan 3 连拒，改写法均无效）同形 ⇒ 止损，不再重试写端点。"
            % j["audit_time"])
        cur = conn.execute(
            "update platform_posts set state='rejected', note=?, updated_at=? "
            "where case_id=? and platform='tencentcloud' and state=? and remote_id=?",
            (note, now, case, old.get("state"), j["article"]))
        if cur.rowcount != 1:
            conn.rollback()
            raise SystemExit("[%s] UPDATE rowcount=%s ⇒ 回滚" % (case, cur.rowcount))
    conn.commit()
    conn.close()

    for case, j in JOBS.items():
        e = yf.setdefault(case, {})
        e["tc_state"] = "rejected"
        e["tc_state_at"] = now[:16]
        e["tc_article"] = j["article"]
        e["tc_draft"] = j["draft"]
        e["title"] = j["title"]
        e["updated"] = now
    text = json.dumps(yf, ensure_ascii=False, indent=2)
    atomicio.write_text(YF, text, newline="")

    conn = sqlite3.connect(DB)
    for case, j in JOBS.items():
        r = db_row(conn, case)
        print("[%s] db 改后:" % case, json.dumps(
            {k: r.get(k) for k in ("state", "remote_id", "draft_id", "title", "updated_at")},
            ensure_ascii=False))
        print("   note 尾:", (r.get("note") or "")[-160:])
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
