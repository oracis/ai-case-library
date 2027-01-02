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
  · B站二号（bilibili2）：匿名空间公开文章列表按标题唯一命中
    （`/x/space/article?mid=409825959`，免签公开，不依赖 CDP 登录态）。
    🚨 aid 会重分配、台账 remote_id 只是草稿 aid —— **绝不按 aid 判**，
    命中后把 remote_id 换成线上真 id。一号 mid 不固定，暂归人工。
  · 51CTO：创作中心纯 HTTP 读（`cto_http_read`）—— 公开列表按标题唯一命中
    + 待审核(0)/未通过(0) + `type/is_hide` 辅助判态。只取一次 9333 的
    cookie（不开 tab、不进串行 lane），匿名公开页 EdgeOne 挑战不作判据。
  · 其余平台（公众号 / 小红书 / 博客园 / 知乎 / CSDN / 开源中国 / 思否）：没有匿名判据，
    一律归「需人工」，**不硬推进**。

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
# B站两个号都接：二号走匿名空间 HTTP 列表（mid 固定）；一号 mid 不固定，
# 走 9223 常驻 Chrome 的 CDP 页内 fetch 拉同一份已发表列表（只读，不发布）。
# 两者都**只按标题认亲，绝不按 aid**（发布后 aid 会重分配）。
BILI = ("bilibili2", "bilibili")
BILI_MIDS = {"bilibili2": "409825959"}  # 二号账号 mid（与 publish_one.VERIFY_HINT 同源）
BILI1_PORT = int(os.environ.get("CDP_BILI_PORT", 9223))
CTO = ("51cto",)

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
    plat = row.get("platform") or ""
    # 51CTO / B站 / 两朵云等平台的稿件在本地 drafts/newbatch/<平台>/<case>.md，
    # 标题就是首行 `# 标题`；比 toutiao 的 meta.json / 标题表更贴本平台。
    draft = os.path.join(ROOT, "drafts", "newbatch", plat, cid + ".md")
    if plat and os.path.isfile(draft):
        try:
            with open(draft, encoding="utf-8") as f:
                for line in f:
                    if line.lstrip().startswith("# "):
                        t = line[2:].strip()
                        if t:
                            return t
                    if line.strip() and not line.lstrip().startswith("<!--"):
                        break
        except OSError:
            pass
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


def bili_published():
    """B站二号空间公开文章列表（匿名 HTTP，不依赖 CDP）→ {aid: title}。

    与 `bili_draft_api.SPACE_ARTICLE` 同一接口。实测（2026-12-21）匿名带
    UA+Referer 可拉：`code=0, data.count=41`，41 篇全拿到。
    失败抛错由调用方归「需人工」，不据「没取到」推进。
    """
    import urllib.request
    out = {}
    for plat, mid in sorted(BILI_MIDS.items()):
        for pn in range(1, 6):                       # 最多 5 页 × 30 = 150 篇
            url = ("https://api.bilibili.com/x/space/article?mid=%s"
                   "&pn=%d&ps=30&sort=publish_time" % (mid, pn))
            req = urllib.request.Request(url, headers={
                "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                               "AppleWebKit/537.36 Chrome/124 Safari/537.36"),
                "Referer": "https://space.bilibili.com/%s" % mid,
            })
            with urllib.request.urlopen(req, timeout=15) as resp:
                d = json.loads(resp.read().decode("utf-8"))
            if d.get("code") != 0:
                break
            arts = (d.get("data") or {}).get("articles") or []
            if not arts:
                break
            for a in arts:
                aid = str(a.get("id") or "")
                if aid:
                    out[aid] = (a.get("title") or "").strip()
            if len(arts) < 30:
                break
    return out


def bili1_published(port=None):
    """B站**一号**已发表列表（9223 常驻 Chrome 页内 fetch，只读）→ {id: title}。

    一号 mid 不固定、没有稳定匿名判据；但 9223 的 B站登录态常驻，可以用
    `bili_draft_api.list_published_articles` 读同一份「已发表列表」接口
    （只读列表、不点发布）。端口不在线/连不上就抛错，由调用方归「等待」，
    绝不据「没取到」推进。
    """
    port = int(port or BILI1_PORT)
    import urllib.request
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with op.open("http://127.0.0.1:%d/json/version" % port, timeout=3) as r:
        r.read()
    import wechat_publish as wp
    import bili_draft_api as BA
    cdp = wp.CDP(port)
    try:
        has_tab = any("bilibili.com" in (t.get("url") or "")
                      and t.get("type") == "page" for t in cdp.list_targets())
        tid = BA._bili_tab(cdp)          # 连已有 B站 tab；没有才新开（只读）
        try:
            pub = BA.list_published_articles(cdp, max_page=5) or []
        finally:
            if not has_tab and tid:
                try:
                    cdp.close_target(tid)
                except Exception:                         # noqa: BLE001
                    pass
        return {str(a.get("id") or ""): (a.get("title") or "").strip()
                for a in pub if a.get("id")}
    finally:
        try:
            cdp.close()
        except Exception:                                 # noqa: BLE001
            pass


def _bili_map(bili_pubs, plat):
    """按平台取已发表列表。兼容单测/旧调用的平铺 `{aid: title}`（只给二号）。"""
    if not bili_pubs:
        return {}
    if isinstance(bili_pubs.get(plat), dict):
        return bili_pubs[plat]
    if plat == "bilibili2":
        return bili_pubs if all(not isinstance(v, dict) for v in bili_pubs.values()) else {}
    return {}


def cto_judge(row, snap=None):
    """51CTO 纯 HTTP 后台判据（snapshot 可注入，便于单测）。"""
    import cto_http_read as C
    return C.judge(title_of(row), snap=snap)


# --------------------------------------------------------------- 计划（纯函数）
def plan(rows, judge=None, pubs=None, bili_pubs=None, cto_snap=None, today=None):
    """算出每行动作。judge / pubs / bili_pubs 可注入，便于单测不联网。"""
    today = today or time.strftime("%Y-%m-%d")
    pubs = pubs if pubs is not None else {}
    bili_pubs = bili_pubs if bili_pubs is not None else {}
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
        elif plat in BILI:
            # 🚨 只按标题命中，绝不按 aid —— 台账 remote_id 是草稿 aid，
            # 发布后 aid 会重分配（viktor 350233 已失效就是这么来的）。
            # 一号/二号两份列表互不串（_bili_map 按平台取）。
            cand = [aid for aid, bt in _bili_map(bili_pubs, plat).items()
                    if base["title"] and title_match(bt, base["title"])]
            if len(cand) == 1:
                actions.append(dict(base, action="promote", via="bili",
                                    remote_id=cand[0], today=today,
                                    evidence="B站空间公开列表标题唯一命中 %s"
                                             "（aid 会重分配，按标题不按 aid）" % cand[0]))
            elif len(cand) > 1:
                actions.append(dict(base, action="manual",
                                    why="B站公开列表同标题候选 %d 个：%s" % (len(cand), cand[:4])))
            else:
                actions.append(dict(base, action="wait",
                                    why="B站公开列表未命中标题（%s）" % (base["title"] or "无标题")))
        elif plat in CTO:
            j = cto_judge(r, snap=cto_snap)
            if j.get("state") == "published":
                actions.append(dict(base, action="promote", via="cto",
                                    remote_id=j.get("remote_id") or base["remote_id"],
                                    url=j.get("url") or "",
                                    evidence=j.get("detail", ""), today=today))
            elif j.get("state") == "manual":
                actions.append(dict(base, action="manual",
                                    why=j.get("detail") or "51CTO 后台读失败，需人工"))
            else:
                actions.append(dict(base, action="wait",
                                    why=j.get("detail") or "51CTO 仍在审核"))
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
                r = Y.record_publish(a["platform"], a["case"], a["draft_id"],
                                     a["remote_id"], a["title"],
                                     now=a["at"], verdict="published")
                # 镜像同步（yun_finalize.json / manifest）：db 是真值，但不补
                # 镜像会让下一次 publish_one 的发表后镜像对账判成漂移。
                try:
                    import yun_finalize as F
                    F.sync_publish_mirrors(a["case"], a["platform"],
                                           (r or {}).get("after") or {})
                except Exception as _me:                     # noqa: BLE001
                    print("  ⚠ 镜像同步失败 %s/%s：%s"
                          % (a["platform"], a["case"], str(_me)[:100]))
                conn = db.get_conn()
                conn.execute(
                    "update platform_posts set note = coalesce(note,'') || ? "
                    "where case_id=? and platform=? and state='published'",
                    ("｜[%s 审核复核] 匿名公开页过审 ⇒ auditing→published"
                     "（published_at 沿用提交时点 %s，不写 now 以免吃当日档期）"
                     % (a["today"], a["at"]), a["case"], a["platform"]))
                conn.commit()
            elif a["via"] == "bili":
                # bilibili2 不在 ledger._SPEC（只有 bilibili 一号），账本只在
                # db.platform_posts ⇒ 单行 UPDATE，不碰 JSON（红线 #22 子集视图）。
                # remote_id 换成线上真 id：草稿 aid 发布后会重分配，旧 id 已失效。
                conn = db.get_conn()
                cur = conn.execute(
                    "update platform_posts set state='published', remote_id=?, "
                    "published_at=?, note = coalesce(note,'') || ? "
                    "where case_id=? and platform=? and state='auditing'",
                    (a["remote_id"], a["at"],
                     "｜[%s 审核复核] B站公开列表标题唯一命中 ⇒ auditing→published"
                     "（remote_id 由失效草稿 aid %s 换成线上真 id %s；"
                     "published_at 沿用提交时点 %s，不写 now 以免吃当日档期）"
                     % (a["today"], a["draft_id"], a["remote_id"], a["at"]),
                     a["case"], a["platform"]))
                conn.commit()
                if cur.rowcount != 1:                            # 幂等：只推 auditing
                    raise RuntimeError("B站推进影响 %d 行（应为 1，状态可能已漂移）"
                                       % cur.rowcount)
                # 二号游戏期（ext-ep-*）的真账簿在游戏仓：推进成功顺手补一笔，
                # 否则游戏仓一直停在 bridge 记的 unverified/drafted，二期可重发。
                if a["platform"] == "bilibili2" and str(a["case"]).startswith("ext-ep-"):
                    try:
                        import games_state as GS
                        GS.record_published(
                            "bilibili2", a["case"], remote_id=a["remote_id"],
                            title=a.get("title") or "", at=a["at"],
                            note="audit_recheck：B站公开列表标题命中 ⇒ auditing→published")
                    except Exception as _e:                      # noqa: BLE001
                        print("  ⚠ 游戏仓台账补账失败（db 已 published）：%s"
                              % str(_e)[:100])
                # 一号的已发 JSON 台账（bili_published.json）同步补上：FIFO 去重
                # 读 JSON，只写 db 会让它看不到这篇已发。at 用提交时点。
                if a["platform"] == "bilibili":
                    try:
                        import ledger as L
                        L.mark("bilibili", a["case"], "published",
                               remote_id=a["remote_id"], title=a["title"],
                               at=a["at"], evidence="audit_recheck",
                               note="[%s 审核复核] B站公开列表标题唯一命中 ⇒ "
                                    "auditing→published（published_at 沿用提交时点 %s）"
                                    % (a["today"], a["at"]))
                    except Exception as _e:                      # noqa: BLE001
                        print("  ⚠ 一号已发 JSON 台账补写失败（db 已 published）：%s"
                              % str(_e)[:100])
            elif a["via"] == "cto":
                # 51CTO 不在 ledger._SPEC（只有 db.platform_posts 是真值，
                # 匿名公开页 EdgeOne 挑战、无 JSON 台账）⇒ 单行 UPDATE。
                # published_at 沿用提交时点、note 只追加、只推 auditing。
                conn = db.get_conn()
                sets = ["state='published'", "remote_id=?", "published_at=?",
                        "note = coalesce(note,'') || ?"]
                vals = [a["remote_id"], a["at"],
                        "｜[%s 审核复核] 51CTO 后台纯 HTTP 读 ⇒ auditing→published"
                        "（%s；published_at 沿用提交时点 %s，不写 now 以免吃当日档期）"
                        % (a["today"], a.get("evidence", ""), a["at"])]
                if a.get("url"):
                    sets.append("url=?")
                    vals.append(a["url"])
                vals += [a["case"], a["platform"]]
                cur = conn.execute(
                    "update platform_posts set %s "
                    "where case_id=? and platform=? and state='auditing'"
                    % ", ".join(sets), vals)
                conn.commit()
                if cur.rowcount != 1:
                    raise RuntimeError("51CTO 推进影响 %d 行（应为 1，状态可能已漂移）"
                                       % cur.rowcount)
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
            elif a.get("remote_id") and str(r["remote_id"] or "") != str(a["remote_id"]):
                # B站 aid 会重分配、头条 gid 是新命中的 —— 回读必须核对写进去的 id
                bad.append({"case": a["case"], "platform": a["platform"],
                            "why": "remote_id 漂移",
                            "got": r["remote_id"], "want": a["remote_id"]})
    finally:
        pass
    return bad


# --------------------------------------------------------------- 腾讯云封面收尾
def verify_tencent_cover(case, article_id, cdp=None):
    """腾讯云过审后复核封面（异步 settle 的封面收尾）。返回结果 dict，绝不抛错。

    发布时（`yun_finalize.publish_tencent`）只短读一次卡片，新文还在审核中
    读不到封面 ⇒ 记 `unknown`。这里在匿名公开页已过审（plan 判 published）
    之后补读：9228 在线就走 `verify_cover_after_submit(timeout=25)`（此时
    已公开，卡片应已是「已发布 + 缩略图」）；读到才写 `ok`（带 articleId），
    读不到**不改**已有记录（不写 empty/unknown 覆盖历史）。
    `CASE_LIB_SETTLE_COVER=0` 可关掉这段（纯 HTTP 环境/自测）。
    """
    if str(os.environ.get("CASE_LIB_SETTLE_COVER", "1")).strip() == "0":
        return {"ok": False, "skipped": True, "why": "CASE_LIB_SETTLE_COVER=0"}
    try:
        import cover_verify as CV
        rec = ((CV.load_ledger() or {}).get(CV._key(case)) or {}).get(
            "tencentcloud") or {}
        if (rec.get("state") == "ok"
                and str(rec.get("remote_id") or "") == str(article_id)):
            return {"ok": True, "skipped": True, "why": "封面台账已 ok（同 articleId）"}
        import yun_finalize as F
        own = cdp is None
        if own:
            if not F._port_up():
                return {"ok": False, "why": "9228 未在线，跳过封面复核（不改状态）"}
            cdp = F._CDP(F.PORT)
        try:
            ok, info = F.verify_cover_after_submit(cdp, article_id, timeout=25)
        finally:
            if own:
                try:
                    cdp.close()
                except Exception:                            # noqa: BLE001
                    pass
        if ok:
            CV.record(case, "tencentcloud", "ok",
                      "审核态复核时回读：%s" % str(info)[:240],
                      source="audit_pending_recheck",
                      remote_id=str(article_id))
            return {"ok": True, "evidence": str(info)[:120]}
        return {"ok": False, "why": str(info)[:120]}
    except Exception as e:                                  # noqa: BLE001
        return {"ok": False, "why": "封面复核异常：%s: %s"
                % (type(e).__name__, str(e)[:120])}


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

    bili_pubs = {}
    bili_err = []
    if any(r["platform"] == "bilibili2" for r in rows):
        try:
            bili_pubs["bilibili2"] = bili_published()
        except Exception as e:                                  # noqa: BLE001
            bili_err.append("二号：%s: %s" % (type(e).__name__, str(e)[:160]))
    if any(r["platform"] == "bilibili" for r in rows):
        try:
            bili_pubs["bilibili"] = bili1_published()
        except Exception as e:                                  # noqa: BLE001
            bili_err.append("一号（9223 CDP）：%s: %s"
                            % (type(e).__name__, str(e)[:160]))
    bili_err = "；".join(bili_err)

    cto_snap = None
    cto_err = ""
    if any(r["platform"] in CTO for r in rows):
        try:
            import cto_http_read as C
            cto_snap = C.read()
            if cto_snap.get("err"):
                cto_err = cto_snap["err"]
        except Exception as e:                              # noqa: BLE001
            cto_err = "%s: %s" % (type(e).__name__, str(e)[:160])
            cto_snap = {"ok": False, "manual": True, "err": cto_err}

    actions = plan(rows, pubs=pubs, bili_pubs=bili_pubs, cto_snap=cto_snap)
    done, fail = apply_actions(actions, do_write=apply)
    bad = verify(done)
    # 腾讯云：过审推进 published 的同时补一次封面复核（异步 settle 的收尾）。
    # 只读、绝不阻塞推进；失败只记报告，不改 ledger 状态。
    cover_checked = []
    if apply:
        for a in done:
            if (a.get("applied") and a.get("via") == "cloud"
                    and a.get("platform") == "tencentcloud"):
                cover_checked.append(dict(
                    {"case": a["case"], "article_id": a["remote_id"]},
                    **verify_tencent_cover(a["case"], a["remote_id"])))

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
    if bili_err:
        report["bili_error"] = bili_err
    if cto_err:
        report["cto_error"] = cto_err
    if cover_checked:
        report["tencent_cover"] = cover_checked

    fetch_err = "；".join(x for x in (
        "头条列表拉取失败，相关行归需人工" if tt_err else "",
        "B站列表拉取失败，相关行归需人工" if bili_err else "",
        "51CTO 后台读失败，相关行归需人工" if cto_err else "") if x)
    print("审核态 %d 条：可推进 %d / 仍审核 %d / 需人工 %d%s"
          % (len(rows), len(done), len(report["wait"]), len(report["manual"]),
             "（%s）" % fetch_err if fetch_err else ""))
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
