#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""审核态稿件复核 + 过审推进（发布流程里的自动步骤）。

为什么需要它
------------
两朵云「已提交」与「已公开」是两态：投稿返回成功 ≠ 公开页可见。台账里
`state='auditing'` 的行，有的是真在审（匿名页 404），有的**早就过审公开了**
只是没人回读（匿名页 200 + 标题命中 + 无横幅）——后者一直挂着 auditing，
既让台账失真，也让 `publish_slot` 的已发统计口径对不上。

本脚本把所有 auditing 行过一遍判据，过审的**推进**到 published：

  · 阿里云 / 腾讯云：`yun_state.judge()` 匿名公开页（200 + 标题命中 + 无横幅）。
    这是唯一可信判据，与 `yun_finalize` 发布时同一套，避免「一个说公开一个说在审」。
  · 头条：登录态已发列表按标题唯一命中（匿名公开页被反爬挡，不可用）。
    标题取自台账 title → out/toutiao/<case>/meta.json → data/toutiao_titles.json。
  · 其余平台（B站 / 公众号 / 小红书 / 博客园 / 知乎 / CSDN）：没有匿名判据，
    或 remote_id 只是草稿 aid —— 一律归「需人工」，**不硬推进**。

推进的红线（踩过坑，逐条钉死）
------------------------------
1. **时间戳沿用提交时点，不写 now**：`publish_slot._rows_yun` 把 published_at
   计入当日档期。历史过审稿若写 now，会被算成「今天发的」吃掉当天额度。
   取该行 `updated_at`（= 落 auditing 的提交时刻），note 里另记复核日。
2. **note 只追加不覆盖**：审计链，一行从 auditing 走到 published 的每段都留。
3. **双回读**：写完从 db 重新读，确认 state=published 且 published_at 没漂移。
4. **幂等**：只处理 auditing；已 published / 无判据的不动。
5. **风控插页 / 网络失败不算证据**：`judge` 的 `unverified` 行保持 auditing，
   绝不据「没取到证据」推进。

用法::

    python scripts/audit_pending_recheck.py                 # 只读报告（默认）
    python scripts/audit_pending_recheck.py --apply         # 真推进（写台账）
    python scripts/audit_pending_recheck.py --platform aliyun --apply
    python scripts/audit_pending_recheck.py --json out/audit_recheck.json

退出码：0 = 无失败；1 = 有写盘失败或回读不一致。
"""
from __future__ import print_function

import argparse
import json
import os
import sqlite3
import sys
import time

from _bootstrap import DATA, ROOT, SCRIPTS                        # noqa: E402  统一入口样板（P1-1）

import db                                                       # noqa: E402
from title_match import title_match                              # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

CLOUD = ("aliyun", "tencentcloud")
HEADLINE = ("toutiao",)

PACK_DIR = os.path.join(ROOT, "out", "toutiao")
TITLE_MAP = os.path.join(ROOT, "data", "toutiao_titles.json")


# --------------------------------------------------------------- 读
def load_auditing(conn=None):
    """所有 state='auditing' 的台账行。传入 conn 时不关闭（供测试注入）。"""
    own = conn is None
    conn = conn or db.get_conn()
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "select case_id,platform,state,remote_id,draft_id,title,"
            "updated_at,published_at,url,note from platform_posts "
            "where state='auditing' order by platform,case_id").fetchall()
        return [dict(r) for r in rows]
    finally:
        if own:
            db.close_conn()


def title_of(row):
    """台账 title → 内容包 meta.json → 标题表，逐级兜底。"""
    t = (row.get("title") or "").strip()
    if t:
        return t
    cid = row.get("case_id") or ""
    p = os.path.join(PACK_DIR, cid, "meta.json")
    if os.path.isfile(p):
        try:
            with open(p, encoding="utf-8") as f:
                t = (json.load(f) or {}).get("title") or ""
            if t:
                return t
        except (ValueError, OSError):
            pass
    try:
        with open(TITLE_MAP, encoding="utf-8") as f:
            m = json.load(f) or {}
        v = m.get(cid)
        return (v.get("title") if isinstance(v, dict) else v) or ""
    except (ValueError, OSError):
        return ""


def submitted_at(row):
    """落 auditing 的提交时刻 —— 推进时用它当 published_at，不写 now。"""
    return (row.get("updated_at") or row.get("published_at")
            or time.strftime("%Y-%m-%d %H:%M:%S"))


# --------------------------------------------------------------- 判据
def cloud_judge(row):
    """两朵云匿名公开页判据（与 yun_finalize 发布时同一套）。"""
    import yun_state as Y
    return Y.judge(row["remote_id"], title_of(row), platform=row["platform"])


def headline_published():
    """头条登录态已发列表 → {gid: title}。CDP 不在时抛错由调用方兜。"""
    import toutiao_reconcile as tr
    return {p["gid"]: p.get("title") or ""
            for p in (tr.pull_published() or []) if p.get("gid")}


# --------------------------------------------------------------- 计划（纯函数）
def plan(rows, judge=None, pubs=None, today=None):
    """算出每行动作。judge / pubs 可注入，便于单测不联网。"""
    today = today or time.strftime("%Y-%m-%d")
    pubs = pubs if pubs is not None else {}
    actions = []
    for r in rows:
        plat, cid = r["platform"], r["case_id"]
        base = {"platform": plat, "case": cid,
                "remote_id": r.get("remote_id") or "",
                "draft_id": r.get("draft_id") or "",
                "title": title_of(r), "at": submitted_at(r)}
        if plat in CLOUD:
            if not r.get("remote_id"):
                actions.append(dict(base, action="manual", why="无 remote_id，无法裁定"))
                continue
            j = (judge or cloud_judge)(r)
            if j.get("state") == "published":
                actions.append(dict(base, action="promote", via="cloud",
                                    evidence=j.get("evidence", ""), today=today))
            else:
                actions.append(dict(base, action="wait",
                                    why=j.get("evidence") or "匿名页未过审"))
        elif plat in HEADLINE:
            cand = [g for g, gt in pubs.items()
                    if base["title"] and title_match(gt, base["title"])]
            if len(cand) == 1:
                actions.append(dict(base, action="promote", via="toutiao",
                                    remote_id=cand[0], today=today,
                                    evidence="已发列表标题唯一命中 %s" % cand[0]))
            elif len(cand) > 1:
                actions.append(dict(base, action="manual",
                                    why="已发列表同标题候选 %d 个：%s" % (len(cand), cand[:4])))
            else:
                actions.append(dict(base, action="wait",
                                    why="已发列表未命中标题（%s）" % (base["title"] or "无标题")))
        else:
            actions.append(dict(base, action="manual",
                                why="平台 %s 无匿名判据，需人工" % plat))
    return actions


# --------------------------------------------------------------- 写
def apply_actions(actions, do_write=False):
    """只推进 promote 行；do_write=False 时仅预演。"""
    import yun_state as Y
    done, fail = [], []
    for a in actions:
        if a["action"] != "promote":
            continue
        if not do_write:
            done.append(dict(a, applied=False))
            continue
        try:
            if a["via"] == "cloud":
                # verdict='published' 强制推进（判据已在 plan 里确认过），
                # now=提交时点 ⇒ published_at 不吃当日档期。
                Y.record_publish(a["platform"], a["case"], a["draft_id"],
                                 a["remote_id"], a["title"],
                                 now=a["at"], verdict="published")
                conn = db.get_conn()
                conn.execute(
                    "update platform_posts set note = coalesce(note,'') || ? "
                    "where case_id=? and platform=? and state='published'",
                    ("｜[%s 审核复核] 匿名公开页过审 ⇒ auditing→published"
                     "（published_at 沿用提交时点 %s，不写 now 以免吃当日档期）"
                     % (a["today"], a["at"]), a["case"], a["platform"]))
                conn.commit()
            else:
                import ledger as L
                L.mark("toutiao", a["case"], "published",
                       remote_id=a["remote_id"], title=a["title"], at=a["at"],
                       evidence="audit_recheck",
                       note="[%s 审核复核] 已发列表标题命中 ⇒ auditing→published"
                            "（published_at 沿用提交时点 %s）" % (a["today"], a["at"]))
            done.append(dict(a, applied=True))
        except Exception as e:                                  # noqa: BLE001
            fail.append(dict(a, error="%s: %s" % (type(e).__name__, str(e)[:200])))
    return done, fail


def verify(done):
    """写后从 db 重新读，不信自报。"""
    conn = db.get_conn()
    bad = []
    try:
        conn.row_factory = sqlite3.Row
        for a in done:
            if a.get("applied") is not True:
                continue
            r = conn.execute(
                "select state,remote_id,published_at from platform_posts "
                "where case_id=? and platform=?", (a["case"], a["platform"])).fetchone()
            if not r or r["state"] != "published":
                bad.append({"case": a["case"], "platform": a["platform"],
                            "why": "state 未成 published",
                            "got": dict(r) if r else None})
            elif str(r["published_at"] or "")[:10] != str(a["at"])[:10]:
                bad.append({"case": a["case"], "platform": a["platform"],
                            "why": "published_at 漂移",
                            "got": r["published_at"], "want": a["at"]})
    finally:
        pass
    return bad


# --------------------------------------------------------------- 主流程
def run_once(apply=False, platforms=None, as_json=False):
    """跑一轮，返回 (report, rc)。供发布流程调用。"""
    rows = load_auditing()
    if platforms:
        rows = [r for r in rows if r["platform"] in platforms]

    pubs = {}
    tt_err = ""
    if any(r["platform"] in HEADLINE for r in rows):
        try:
            pubs = headline_published()
        except Exception as e:                                  # noqa: BLE001
            tt_err = "%s: %s" % (type(e).__name__, str(e)[:160])

    actions = plan(rows, pubs=pubs)
    done, fail = apply_actions(actions, do_write=apply)
    bad = verify(done)

    report = {
        "scanned": len(rows),
        "promote": [{"platform": a["platform"], "case": a["case"],
                     "remote_id": a["remote_id"], "via": a["via"],
                     "at": a["at"], "applied": a.get("applied"),
                     "evidence": a.get("evidence", "")} for a in done],
        "wait": [{"platform": a["platform"], "case": a["case"],
                  "why": a["why"]} for a in actions if a["action"] == "wait"],
        "manual": [{"platform": a["platform"], "case": a["case"],
                    "why": a["why"]} for a in actions if a["action"] == "manual"],
        "fail": fail, "verify_bad": bad,
    }
    if tt_err:
        report["toutiao_error"] = tt_err

    print("审核态 %d 条：可推进 %d / 仍审核 %d / 需人工 %d%s"
          % (len(rows), len(done), len(report["wait"]), len(report["manual"]),
             "（头条列表拉取失败，相关行归需人工）" if tt_err else ""))
    for a in done:
        print("  ✅ %-13s %-30s %s → published%s"
              % (a["platform"], a["case"][:30], a["remote_id"],
                 "" if a.get("applied") else "（干跑，未写）"))
    for a in report["manual"]:
        print("  ⚠ %-13s %-30s %s" % (a["platform"], a["case"][:30], a["why"][:60]))
    if fail:
        for f in fail:
            print("  ✗ 写盘失败 %s/%s：%s" % (f["platform"], f["case"], f["error"]))
    if bad:
        for b in bad:
            print("  ✗ 回读不一致 %s/%s：%s" % (b["platform"], b["case"], b["why"]))

    if as_json:
        print("\nJSON 报告（stdout 摘要见上）")
    return report, (1 if (fail or bad) else 0)


def main(argv=None):
    ap = argparse.ArgumentParser(description="审核态稿件复核 + 过审推进")
    ap.add_argument("--apply", action="store_true", help="真推进（默认只读报告）")
    ap.add_argument("--platform", action="append", default=[],
                    help="只复核某平台（可多次）；缺省全部")
    ap.add_argument("--json", dest="json_path", default="",
                    help="机器可读报告写到文件（摘要仍打印）")
    a = ap.parse_args(argv)

    report, rc = run_once(apply=a.apply, platforms=a.platform,
                          as_json=bool(a.json_path))
    if a.json_path:
        d = os.path.dirname(a.json_path) or "."
        if not os.path.isdir(d):
            os.makedirs(d)
        with open(a.json_path, "w", encoding="utf-8", newline="") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        print("JSON → %s" % a.json_path)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
