#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""定时体检：每日一次**只读**聚合巡检（本地账本 + 线上对账）。

## 为什么有它（2026-12-14）

`ledger_health.py` 是「触发式」单点体检：各平台探针分散在
`ledger_health` / `pub_reconcile` / `wechat_sync` 里，退出码语义还不统一
（`ledger_health` 把 SKIP 当绿、`pub_reconcile` 只在 unclaimed/dups 时 rc=1）。
结果就是：**标题漂移、下架、假绿只能等哪天想起来才清**（用户原话
「标题漂移/下架/假绿当天就能发现，不用攒到某天才清」）。

本脚本把四类检查收口成一次只读巡检，给每日定时任务吃：

| 阶段 | 查什么 | 读不到算什么 |
|---|---|---|
| 本地账本 | 四平台 JSON 镜像离线检查（`ledger_health.check_offline`）＋ db 全平台：状态非法 / 重复行 / 同 id 串号 / 已发缺 ID / **标题被注释或 URL 污染** / JSON 镜像落后 | 台账文件损坏=ERROR（坏文件会被静默读成空账） |
| 浏览器平台 | 公众号 `wechat_sync`（已发表列表 `is_deleted`≈下架、`PUB_NOT_IN_LIST`、`REMOTE_MISSING`、标题漂移）；头条 / B站 / 小红书 `ledger_health` 探针 + 标题漂移 | CDP 端口未起 / 探针抛错 ⇒ **未知跳过**（不判绿不判红） |
| 列表平台 | csdn / cnblogs / zhihu：`pub_reconcile.run_list_platform`（只读） | 拉不到列表 ⇒ 未知；线上列表条数 < 本地已发 ⇒ 判定「列表窗口被截断」，缺的条目记未知**不判下架**（知乎 2026-12-14 实测服务端每页硬限 20 条、旧分页只读回 20/37 条，当日已修 `zhihu_ledger_sync.fetch_published` 按实际返回条数推进；本判定保留作防御） |
| 两朵云 | aliyun / tencentcloud：`pub_reconcile.run_cloud_platform` 匿名公开页六桶（只读） | 风控插页/网络失败 ⇒ 未知（`PROBE_FAIL` 桶不算证据） |

## 三条铁律

1. **只读**：本脚本没有 `--apply`，不写台账、不改状态、不删稿、不补发、不碰 JSON 镜像。
   唯一会写盘的是显式 `--json <path>` 指定的**报告文件**。
2. **读不到 ≠ 线上没有**：端口未起、接口没读到、列表被截断一律进「未知 / 跳过」，
   既不算红也不算绿（退出码 2 明确表达「这次体检不完整」）。
3. **存量不天天假红**：历史已知噪声（JSON 双文件重叠导致的 DUP/NO_ID 等）登记在
   `data/health_baseline.json`，命中的报「存量已知」不重复报警；不在基线的才算
   「新增问题」。基线里已不再出现的条目会提示可清理（基线也会腐烂）。
   复核基线是否藏东西：`--no-baseline`（所有问题按新增报）。

## 退出码

- `0` 干净：本地 + 线上全部跑完且没有任何问题
- `1` 有**新增问题**（WARN/ERROR；优先于 2）
- `2` 没有新增问题，但体检**不完整**（有未知/跳过，不能算绿）

用法：
    python scripts/scheduled_health.py                     # 全量只读体检（约 3-4 分钟，两朵云占大头）
    python scripts/scheduled_health.py --offline           # 只查本地账本（毫秒）
    python scripts/scheduled_health.py --skip-cloud        # 跳过两朵云公开页核验（约 20 秒）
    python scripts/scheduled_health.py --json tmp/health.json
"""
import argparse
import contextlib
import datetime
import difflib
import io
import json
import os
import re
import socket
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import db            # noqa: E402
import ledger as L   # noqa: E402
import ledger_health as H  # noqa: E402

BASELINE_PATH = os.path.join(ROOT, "data", "health_baseline.json")

JSON_PLATFORMS = ("wechat", "toutiao", "bilibili", "xiaohongshu")
DB_ONLY_PLATFORMS = ("csdn", "cnblogs", "zhihu", "aliyun", "tencentcloud",
                     "juejin", "bilibili2")
LIST_PLATFORMS = ("csdn", "cnblogs", "zhihu")
CLOUD_PLATFORMS = ("aliyun", "tencentcloud")
BROWSER_PORTS = {"wechat": 9222, "toutiao": 9223,
                 "bilibili": 9223, "xiaohongshu": 9223}
# 4 平台 JSON 镜像 ↔ db 里的 platform 名（小红书两处叫法不同）
MIRROR_DB_NAME = {"wechat": "wechat", "toutiao": "toutiao",
                  "bilibili": "bilibili", "xiaohongshu": "xhs"}

PLAT_CN = {
    "wechat": "公众号", "toutiao": "头条", "bilibili": "B站",
    "xiaohongshu": "小红书", "csdn": "CSDN", "cnblogs": "博客园",
    "zhihu": "知乎", "aliyun": "阿里云", "tencentcloud": "腾讯云",
    "juejin": "掘金", "bilibili2": "B站二号",
}

# 合法状态 = db 状态序 ∪ 公众号合法终态 ∪ rejected（掘金误记修正后的真实终态）
VALID_STATES = set(db._STATE_RANK) | set(L._WECHAT_STATES) | {"rejected"}

# 标题污染：HTML 注释 / 内部标记 / 裸 URL / 换行 / 标签残片。
# 12-14 实测 zhihu ext-ep-013-0-a-d 的 title 被写成
# `<!-- 调性体检：通过（zhihu，硬禁忌 0 项） -->`（写稿注释串进了标题字段）。
_POLLUTE_RE = re.compile(r"<!--|-->|调性体检|<[a-zA-Z/][^>]{0,60}>|https?://|\r|\n")


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def issue(level, platform, cid, code, detail, fix=None):
    return {"level": level, "platform": platform, "id": cid or "",
            "code": code, "detail": detail, "fix": fix}


def unknown_item(platform, code, count, reason):
    return {"platform": platform, "code": code,
            "count": count, "reason": reason}


# ---------------------------------------------------------------- 纯判据

def title_polluted(title):
    """台账标题是否被注释/内部标记/裸 URL 污染（不是「空标题」）。"""
    return bool(title) and bool(_POLLUTE_RE.search(title))


def _norm_title(s):
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", (s or "").lower())


def title_drift(local_title, remote_title):
    """标题漂移判定。返回 True=漂移 / False=一致 / None=信息不足不下结论。

    不裸比字符串：同一篇历来有「月收$X：…」与「产品名：…」两种口径，
    平台也可能截断/补后缀。归一化后 **相等、或短的是长的子串（长≥8 字）、
    或相似度 ≥ 0.55** 都算同一篇；只有差得很远才算漂移 —— 宁可少报，
    也不拿口径差造一堆假漂移。任一侧为空 ⇒ None（没信息，不判）。
    """
    a, b = _norm_title(local_title), _norm_title(remote_title)
    if not a or not b:
        return None
    if a == b:
        return False
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    if len(short) >= 8 and short in long_:
        return False
    return difflib.SequenceMatcher(None, a, b).ratio() < 0.55


_ID_IN_DETAIL = re.compile(r"[（(]id=([^)）]+)[)）]")


def stabilize(i):
    """给没有 id 的 issue 从 detail 里抠出稳定 id（ORPHAN 的远端 id 在文案里）。

    ⚠ 基线按 `platform|code|id` 匹配：id 空着会让同平台同 code 的所有新问题
      共用一把钥匙（一条基线把后来所有 ORPHAN 都藏掉）。
    """
    if not (i.get("id") or "").strip():
        m = _ID_IN_DETAIL.search(i.get("detail") or "")
        if m:
            j = dict(i)
            j["id"] = m.group(1)
            return j
    return i


def issue_key(i):
    return "%s|%s|%s" % (i.get("platform") or "", i.get("code") or "",
                         (i.get("id") or "").strip() or "*")


# ---------------------------------------------------------------- 基线

def load_baseline(path=BASELINE_PATH):
    """读基线 → {key: entry}。文件缺失/损坏返回 {}（不崩，只是全按新增报）。"""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    entries = d.get("entries") if isinstance(d, dict) else d
    out = {}
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        p, c = e.get("platform"), e.get("code")
        if p and c:
            out["%s|%s|%s" % (p, c, e.get("id") or "*")] = e
    return out


def dedupe_issues(issues):
    """同一 (platform, code, id) 合并成一条（本地检查与线上对账会各报一次）。"""
    out, idx = [], {}
    order = {"ERROR": 2, "WARN": 1}
    for raw in issues:
        i = stabilize(raw)
        k = issue_key(i)
        if k in idx:
            j = out[idx[k]]
            if order.get(i.get("level"), 0) > order.get(j.get("level"), 0):
                j["level"] = i.get("level")
            if len(i.get("detail") or "") > len(j.get("detail") or ""):
                j["detail"] = i.get("detail")
                j["fix"] = i.get("fix") or j.get("fix")
            elif not j.get("fix") and i.get("fix"):
                j["fix"] = i.get("fix")
            continue
        idx[k] = len(out)
        out.append(dict(i))
    return out


def baseline_lookup(issues, baseline, use_baseline=True):
    """把 issues 分成 (new, known, hit_keys)。纯函数。

    匹配顺序：精确 `platform|code|id` → 通配 `platform|code|*`。
    """
    new, known, hit = [], [], set()
    for raw in issues:
        i = stabilize(raw)
        k = issue_key(i)
        w = "%s|%s|*" % (i.get("platform") or "", i.get("code") or "")
        e = (baseline.get(k) or baseline.get(w)) if use_baseline else None
        if e:
            hit.add(k if k in baseline else w)
            j = dict(i)
            j["baseline_reason"] = e.get("reason") or ""
            known.append(j)
        else:
            new.append(i)
    return new, known, hit


# ---------------------------------------------------------------- 本地账本

def check_db_rows(rows, mirror_ids=None):
    """db 全平台离线检查（纯函数）。返回 (issues, stats)。"""
    issues = []
    stats = {"auditing": {}, "empty_title": {}, "mirror_lag": {},
             "mirror_only_json": {}}
    pair_count, seen_rid = {}, {}
    for r in rows:
        plat = r.get("platform") or ""
        cid = r.get("case_id") or ""
        st = r.get("state") or ""
        rid = str(r.get("remote_id") or "").strip()
        title = r.get("title") or ""
        pair_count[(plat, cid)] = pair_count.get((plat, cid), 0) + 1
        if st not in VALID_STATES:
            issues.append(issue("ERROR", plat, cid, "BAD_STATE",
                                "状态非法：%r" % (st,)))
        if st == "published" and plat in DB_ONLY_PLATFORMS:
            if not rid:
                issues.append(issue(
                    "WARN", plat, cid, "NO_ID",
                    "已发布却没存远端 ID ⇒ 对账只能靠标题猜",
                    fix="回读线上标题唯一命中后回填（只报告，不自动改）"))
        if st == "published" and rid:
            k = (plat, rid)
            if k in seen_rid and seen_rid[k] != cid:
                issues.append(issue(
                    "ERROR", plat, cid, "DUP_REMOTE_ID",
                    "与 %s 记了同一个远端 id=%s（疑似串号）"
                    % (seen_rid[k], rid),
                    fix="人工确认哪条错（只报告，不自动改）"))
            else:
                seen_rid.setdefault(k, cid)
        if title_polluted(title):
            issues.append(issue(
                "WARN", plat, cid, "TITLE_POLLUTED",
                "台账标题被注释/标记污染：%r" % title[:60],
                fix="按线上标题或案例标题人工回写（只报告，不自动改）"))
        if st == "auditing":
            stats["auditing"][plat] = stats["auditing"].get(plat, 0) + 1
        if st in ("published", "auditing", "draft") and not title:
            stats["empty_title"][plat] = stats["empty_title"].get(plat, 0) + 1
    for (plat, cid), n in sorted(pair_count.items()):
        if n > 1:
            issues.append(issue("ERROR", plat, cid, "DUP_ROW",
                                "db 里同一 case+platform 有 %d 行" % n))
    if mirror_ids is not None:
        db_ids = {}
        for r in rows:
            db_ids.setdefault(r.get("platform") or "", set()).add(
                r.get("case_id") or "")
        for plat, dname in MIRROR_DB_NAME.items():
            if plat not in mirror_ids:
                continue
            js = set(mirror_ids[plat])
            dbs = db_ids.get(dname, set())
            only_db = sorted(x for x in dbs - js if x)
            only_js = sorted(x for x in js - dbs if x)
            if only_db:
                stats["mirror_lag"][plat] = only_db
            if only_js:
                stats["mirror_only_json"][plat] = only_js
                issues.append(issue(
                    "WARN", plat, "*", "MIRROR_JSON_ONLY",
                    "JSON 镜像有、db 没有：%s（db 是真值；疑似写了镜像没落库）"
                    % ", ".join(only_js[:5]),
                    fix="人工核对 JSON 镜像里的多出项"))
    return issues, stats


def load_db_rows():
    conn = db.get_conn()
    try:
        return [dict(r) for r in
                conn.execute("SELECT * FROM platform_posts").fetchall()]
    finally:
        db.close_conn()


def collect_local():
    """本地检查：四平台 JSON 镜像离线巡检 + db 全平台。不联网、不写盘。"""
    issues = []
    stats = {"auditing": {}, "empty_title": {}, "mirror_lag": {},
             "mirror_only_json": {}}
    mirror_ids = {}
    for plat in JSON_PLATFORMS:
        try:
            recs = L.load(plat)
        except Exception as e:                          # noqa: BLE001
            issues.append(issue(
                "ERROR", plat, "*", "LEDGER_UNREADABLE",
                "台账 JSON 读不出来：%s: %s" % (type(e).__name__, str(e)[:100]),
                fix="人工看 data/*.json 是否半截/乱码"))
            continue
        mirror_ids[plat] = set(recs)
        for i in H.check_offline(plat, recs):
            if i.get("level") in ("WARN", "ERROR"):
                issues.append(stabilize(i))
    try:
        rows = load_db_rows()
    except Exception as e:                              # noqa: BLE001
        issues.append(issue("ERROR", "db", "*", "DB_UNREADABLE",
                            "读不了 ledger.db：%s: %s"
                            % (type(e).__name__, str(e)[:100])))
        rows = []
    db_issues, db_stats = check_db_rows(rows, mirror_ids)
    issues.extend(db_issues)
    for k in stats:
        if k in db_stats:
            stats[k] = db_stats[k]
    return issues, stats


# ---------------------------------------------------------------- 远端翻译（纯函数）

def translate_list_report(plat, rep, local_pub_with_id=0):
    """把 pub_reconcile.run_list_platform 的 report 翻成 (issues, unknowns)。"""
    issues, unknowns = [], []
    rep = rep or {}
    if not rep.get("pub_ok"):
        unknowns.append(unknown_item(
            plat, "LIST_UNREADABLE", 1,
            "拉不到线上已发列表：%s ⇒ 本平台跳过（不判绿不判红）"
            % (rep.get("error") or "未知原因")))
        return issues, unknowns
    plan = rep.get("plan") or {}
    remote_n = int(rep.get("remote") or 0)
    # 列表条数 < 本地已发条数 ⇒ 列表只是窗口（知乎曾实测 20/37，分页已修），缺的不能判下架
    truncated = local_pub_with_id > 0 and remote_n < local_pub_with_id
    truncated_stale = 0
    for it in plan.get("stale") or []:
        cid, rid, aid = (list(it) + ["", "", ""])[:3]
        if truncated:
            truncated_stale += 1
            continue
        issues.append(issue(
            "ERROR", plat, cid, "STALE",
            "本地记已发布 id=%s，线上列表里没有（疑似下架/换 id）；"
            "线上同标题 → %s" % (rid, aid),
            fix="人工确认线上是否被删；别自动重发"))
    for u in rep.get("unclaimed") or []:
        kind, cid, _title, why = (list(u) + ["", "", "", ""])[:4]
        if kind == "STALE":
            if truncated:
                truncated_stale += 1
                continue
            issues.append(issue(
                "ERROR", plat, cid, "STALE_UNCLAIMED",
                "本地 id 线上没有、且无法按标题认回：%s" % why,
                fix="人工核对线上是否被删"))
        elif kind == "DUP_PUB":
            issues.append(issue(
                "ERROR", plat, cid, "DUP_PUB", "疑似重复稿：%s" % why,
                fix="人工裁定（只报告，不自动删）"))
        elif kind == "NO_ID":
            issues.append(issue(
                "WARN", plat, cid, "NO_ID_UNCLAIMED",
                "台账记已发但没 id、线上候选不唯一：%s" % why,
                fix="人工核对后回填（只报告，不自动改）"))
        else:
            issues.append(issue(
                "WARN", plat, cid or "*", "ORPHAN_UNCLAIMED",
                "线上有、本地没登（%s）：%s" % (kind, why),
                fix="确认归属后补登（别用标题猜）"))
    for it in plan.get("noid") or []:
        cid, aid = (list(it) + ["", ""])[:2]
        issues.append(issue(
            "WARN", plat, cid, "NO_ID",
            "台账记已发布但没 id；线上同标题唯一命中=%s" % aid,
            fix="回填 id（只报告，不自动改）"))
    for it in plan.get("title_fix") or []:
        cid, _rid, atitle = (list(it) + ["", "", ""])[:3]
        issues.append(issue(
            "WARN", plat, cid, "TITLE_MISSING",
            "台账 title 为空、线上有「%s」" % str(atitle)[:40],
            fix="回填标题（只报告，不自动改）"))
    for it in plan.get("promote") or []:
        cid, old, aid = (list(it) + ["", "", "", ""])[:3]
        issues.append(issue(
            "ERROR", plat, cid, "PROMOTE",
            "台账记 %s，线上其实已发表 id=%s ⇒ publish_slot 只认 published，"
            "会重复发" % (old, aid),
            fix="人工确认后改 published（只报告，不自动改）"))
    for it in plan.get("orphan") or []:
        cid, aid, atitle = (list(it) + ["", "", ""])[:3]
        issues.append(issue(
            "WARN", plat, cid, "ORPHAN",
            "线上有「%s」(id=%s)，本地没登记" % (str(atitle)[:26], aid),
            fix="确认归属后补登（别用标题猜）"))
    for it in rep.get("dups") or []:
        field, v, a, b = (list(it) + ["", "", "", ""])[:4]
        issues.append(issue(
            "ERROR", plat, "%s:%s:%s" % (field, v, a), "DUP_ID",
            "两条 case 记着同一个 %s=%s：%s ⇄ %s" % (field, v, a, b),
            fix="人工确认哪条串号（只报告，不自动改）"))
    if truncated and truncated_stale:
        unknowns.append(unknown_item(
            plat, "LIST_TRUNCATED", truncated_stale,
            "线上已发列表只返回 %d 条 < 本地已发 %d 条 ⇒ 有 %d 条老稿不在"
            "列表窗口内，无法核验（不判下架）"
            % (remote_n, local_pub_with_id, truncated_stale)))
    return issues, unknowns


def translate_cloud_report(plat, rep):
    """把 pub_reconcile.run_cloud_platform 的 report 翻成 (issues, unknowns)。"""
    issues, unknowns = [], []
    rep = rep or {}
    if not rep.get("pub_ok"):
        unknowns.append(unknown_item(
            plat, "CLOUD_UNREADABLE", 1,
            "公开页核验没跑成：%s ⇒ 本平台跳过" % (rep.get("error") or "未知原因")))
        return issues, unknowns
    for it in rep.get("gone") or []:
        cid, rid, why = (list(it) + ["", "", ""])[:3]
        issues.append(issue(
            "ERROR", plat, cid, "GONE",
            "公开页打不开（%s）⇒ 可能已被平台删除/下架" % why,
            fix="人工核对；别自动重发"))
    for it in rep.get("title_drift") or []:
        cid, rid, pt = (list(it) + ["", "", ""])[:3]
        issues.append(issue(
            "WARN", plat, cid, "TITLE_DRIFT",
            "线上标题与台账不一致：线上「%s」" % str(pt)[:40],
            fix="确认后回写台账 title（只报告，不自动改）"))
    for it in rep.get("auditing") or []:
        cid, rid, why = (list(it) + ["", "", ""])[:3]
        issues.append(issue(
            "WARN", plat, cid, "AUDITING_BANNER",
            "公开页出现审核横幅：%s" % str(why)[:50],
            fix="状态可能应为 auditing（人工确认，只报告）"))
    for it in rep.get("title_missing") or []:
        cid, rid, pt = (list(it) + ["", "", ""])[:3]
        issues.append(issue(
            "WARN", plat, cid, "TITLE_MISSING",
            "台账标题为空、公开页有「%s」" % str(pt)[:40],
            fix="回填标题（只报告，不自动改）"))
    for it in rep.get("dups") or []:
        field, v, a, b = (list(it) + ["", "", "", ""])[:4]
        issues.append(issue(
            "ERROR", plat, "%s:%s:%s" % (field, v, a), "DUP_ID",
            "两条 case 记着同一个 %s=%s：%s ⇄ %s" % (field, v, a, b),
            fix="人工确认哪条串号（只报告，不自动改）"))
    fails = rep.get("probe_fail") or []
    if fails:
        sample = "；".join(
            "%s:%s" % ((list(x) + ["", "", ""])[0],
                       str((list(x) + ["", "", ""])[2])[:30])
            for x in fails[:3])
        unknowns.append(unknown_item(
            plat, "PROBE_FAIL", len(fails),
            "有 %d 条没取到证据（网络失败/风控插页，不算线上没有）例：%s"
            % (len(fails), sample)))
    return issues, unknowns


_UNKNOWN_WECHAT = {
    "PUB_LIST_UNREADABLE": "已发表列表没读到 ⇒ %d 条无法核验（不判下架）",
    "DRAFT_LIST_UNREADABLE": "草稿箱没读到 ⇒ %d 条无法核验",
    "TITLE_COLLISION": "%d 条本地标题撞车 ⇒ 按标题认亲不可靠，不下结论",
}


def translate_wechat(diffs, local, meta, cases_by_id=None):
    """把 wechat_sync.run_sync 的 (diffs, local, meta) 翻成 (issues, unknowns)。

    除了 classify 的 diffs，还补两件 classify 不管的「下架/漂移」证据：
      · 已发表记录 `is_deleted` 为真 ⇒ 线上下架/被删（ERROR PUB_DELETED）
      · 已发表记录标题与台账不一致 ⇒ TITLE_DRIFT
    """
    import wechat_sync as ws
    issues, unknowns = [], []
    unk = {}
    for row in diffs or []:
        lvl, code, cid, detail = (list(row) + ["", "", "", ""])[:4]
        if code in _UNKNOWN_WECHAT:
            unk[code] = unk.get(code, 0) + 1
            continue
        if code == "PUB_NOT_IN_LIST":
            issues.append(issue(
                "WARN", "wechat", cid, "PUB_NOT_IN_LIST", str(detail)[:120],
                fix="人工核对：线上是否已删/台账是否记错（不自动改）"))
        elif code == "DRAFT_GONE_BUT_PUBLISHED":
            issues.append(issue(
                "WARN", "wechat", cid, "DRAFT_GONE_BUT_PUBLISHED",
                str(detail)[:120],
                fix="确认后把本地 status 改 published（只报告，不自动改）"))
        elif code == "REMOTE_MISSING":
            issues.append(issue(
                "ERROR", "wechat", cid, "REMOTE_MISSING", str(detail)[:120],
                fix="远端草稿与已发表都没了（被删/下架），人工核对"))
        elif lvl in ("WARN", "ERROR", "FIX"):
            issues.append(issue("WARN", "wechat", cid, str(code),
                                str(detail)[:120]))
    for code, n in sorted(unk.items()):
        unknowns.append(unknown_item("wechat", code, n,
                                _UNKNOWN_WECHAT[code] % n))
    meta = meta or {}
    if meta.get("pub_ok"):
        try:
            m = ws.match_remote(meta.get("remote_draft") or {},
                                meta.get("remote_pub") or [],
                                local or {}, cases_by_id or {})
        except Exception:                               # noqa: BLE001
            m = None
        if m:
            for cid, rec in (m.get("pub_by_cid") or {}).items():
                loc = (local or {}).get(cid) or {}
                if rec.get("is_deleted"):
                    issues.append(issue(
                        "ERROR", "wechat", cid, "PUB_DELETED",
                        "已发表记录标记 is_deleted ⇒ 线上已删除/下架",
                        fix="人工确认；别自动重发"))
                if title_drift(loc.get("title"), rec.get("title")):
                    issues.append(issue(
                        "WARN", "wechat", cid, "TITLE_DRIFT",
                        "线上标题与台账不一致：线上「%s」"
                        % str(rec.get("title") or "")[:40],
                        fix="确认后回写台账 title（只报告，不自动改）"))
    return issues, unknowns


def translate_probe(plat, recs, remote):
    """把 ledger_health 探针结果 + 标题漂移翻成 (issues, unknowns)。纯函数。"""
    issues, unknowns = [], []
    for i in H.check_online(plat, recs, remote or {}):
        if i.get("level") in ("WARN", "ERROR"):
            issues.append(stabilize(i))
    remote = remote or {}
    if remote.get("pub_ok"):
        pub = remote.get("pub") or {}
        for cid, r in recs.items():
            if r.get("state") != L.PUBLISHED:
                continue
            rid = str(r.get("remote_id") or "")
            if rid and rid in pub and title_drift(r.get("title"), pub.get(rid)):
                issues.append(issue(
                    "WARN", plat, cid, "TITLE_DRIFT",
                    "线上标题与台账不一致：线上「%s」"
                    % str(pub.get(rid))[:40],
                    fix="确认后回写台账 title（只报告，不自动改）"))
    if not remote.get("pub_ok"):
        unknowns.append(unknown_item(
            plat, "PUB_UNREADABLE", 1,
            "已发布列表没读到：%s" % (remote.get("why") or "接口未通")))
    if not remote.get("draft_ok") and plat != "xiaohongshu":
        unknowns.append(unknown_item(
            plat, "DRAFT_UNREADABLE", 1,
            "草稿列表没读到：%s" % (remote.get("why") or "接口未通")))
    return issues, unknowns


# ---------------------------------------------------------------- 远端采集

def port_open(port, timeout=1.5):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(("127.0.0.1", int(port)))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _probe_xhs():
    """小红书已发布侧探针：比 ledger_health 的 6 页取到更多（10 页 ≈ 100 条）。

    ⚠ 接口固定 10 条/页：6 页只够 60 条，台账 67 条已发就会截断出假 STALE。
    草稿侧平台没有服务端 API（浏览器 IndexedDB）⇒ draft_ok=False 是诚实未知。
    """
    import xhs_webapi as xw
    notes, _ = xw.posted_notes(pages=10, page_size=50)
    return {"draft": {},
            "pub": {n["note_id"]: n.get("title") or ""
                    for n in notes if n.get("note_id")},
            "draft_ok": False, "pub_ok": True,
            "why": "小红书草稿只存在于浏览器本地 IndexedDB，无法读"}


def _remote_probe(plat):
    return _probe_xhs if plat == "xiaohongshu" else H.REMOTE_PROBES[plat]


def probe_wechat_live():
    """公众号探针：读两侧 + run_sync（不落盘）。返回 (diffs, local, meta, cases)。"""
    import wechat_publish as wp
    import wechat_sync as ws
    cdp = wp.CDP(BROWSER_PORTS["wechat"])
    tok = wp._get_token(cdp)
    local = wp.load_published()
    cases = {c["id"]: c for c in wp.load_cases() if c.get("id")}
    diffs, local, meta = ws.run_sync(
        cdp, tok, local=local, cases_by_id=cases,
        title_matcher=lambda cid: wp.make_wechat_title(
            cases.get(cid, {"id": cid})))
    return diffs, local, meta, cases


def collect_browser(ports=None, probes=None):
    """浏览器四平台探针：端口没起就记未知跳过（不硬连、不判绿不判红）。

    ports: {plat: bool} 可用性注入（测试用）；probes: {plat: callable} 注入。
    """
    issues, unknowns, done = [], [], []
    for plat in JSON_PLATFORMS:
        port = BROWSER_PORTS[plat]
        alive = bool(ports.get(plat)) if ports is not None else port_open(port)
        if not alive:
            unknowns.append(unknown_item(
                plat, "CDP_DOWN", 1,
                "CDP %d 未启动（浏览器未开）⇒ 跳过，不判绿不判红" % port))
            continue
        try:
            if plat == "wechat":
                fn = (probes or {}).get("wechat") or probe_wechat_live
                diffs, local, meta, cases = fn()
                iss, unk = translate_wechat(diffs, local, meta, cases)
            else:
                recs = L.load(plat)
                fn = (probes or {}).get(plat) or (lambda p=plat: _remote_probe(p)())
                remote = fn()
                iss, unk = translate_probe(plat, recs, remote)
            issues.extend(iss)
            unknowns.extend(unk)
            done.append(plat)
        except (Exception, SystemExit) as e:            # noqa: BLE001
            unknowns.append(unknown_item(
                plat, "PROBE_FAIL", 1,
                "探针失败：%s: %s" % (type(e).__name__, str(e)[:120])))
    return issues, unknowns, done


def collect_list(platforms=LIST_PLATFORMS):
    """csdn / cnblogs / zhihu 只读对账（转发 pub_reconcile，显式 apply=False）。"""
    import types
    import pub_reconcile as P
    issues, unknowns, done = [], [], []
    for plat in platforms:
        try:
            recs = P.load_rows(plat)
            pub_with_id = sum(
                1 for r in recs.values()
                if r.get("state") == "published" and str(r.get("remote_id") or ""))
            rep = {}
            ns = types.SimpleNamespace(apply=False, apply_cloud=False,
                                       pages=4, timeout=20.0, delay=1.5, json="")
            with contextlib.redirect_stdout(io.StringIO()):
                P.run_list_platform(plat, ns, rep)
            iss, unk = translate_list_report(plat, rep.get(plat), pub_with_id)
            issues.extend(iss)
            unknowns.extend(unk)
            done.append(plat)
        except (Exception, SystemExit) as e:            # noqa: BLE001
            unknowns.append(unknown_item(
                plat, "LIST_FAIL", 1,
                "对账脚本异常：%s: %s" % (type(e).__name__, str(e)[:120])))
    return issues, unknowns, done


def collect_cloud(platforms=CLOUD_PLATFORMS, timeout=20.0, delay=1.5):
    """阿里云 / 腾讯云匿名公开页只读核验（转发 pub_reconcile，apply=False）。"""
    import types
    import pub_reconcile as P
    issues, unknowns, done = [], [], []
    for plat in platforms:
        try:
            rep = {}
            ns = types.SimpleNamespace(apply=False, apply_cloud=False,
                                       pages=4, timeout=timeout, delay=delay,
                                       json="")
            with contextlib.redirect_stdout(io.StringIO()):
                P.run_cloud_platform(plat, ns, rep)
            iss, unk = translate_cloud_report(plat, rep.get(plat))
            issues.extend(iss)
            unknowns.extend(unk)
            done.append(plat)
        except (Exception, SystemExit) as e:            # noqa: BLE001
            unknowns.append(unknown_item(
                plat, "CLOUD_FAIL", 1,
                "公开页核验异常：%s: %s" % (type(e).__name__, str(e)[:120])))
    return issues, unknowns, done


# ---------------------------------------------------------------- 汇总

def verdict_of(new, unknown):
    """退出码语义：1=有新增问题；2=没有新增但体检不完整；0=干净完整。"""
    if new:
        return "problems", 1
    if unknown:
        return "incomplete", 2
    return "clean", 0


def gather(online=True, skip_cloud=False, use_baseline=True,
           cloud_timeout=20.0, cloud_delay=1.5):
    """跑完整轮体检（只读），返回 summary dict。"""
    issues, stats = collect_local()
    unknown, done_remote = [], []
    if online:
        for fn, kw in ((collect_browser, {}), (collect_list, {})):
            iss, unk, done = fn(**kw)
            issues.extend(iss)
            unknown.extend(unk)
            done_remote.extend(done)
        if skip_cloud:
            for plat in CLOUD_PLATFORMS:
                unknown.append(unknown_item(
                    plat, "CLOUD_SKIPPED", 1,
                    "按 --skip-cloud 跳过公开页核验"))
        else:
            iss, unk, done = collect_cloud(timeout=cloud_timeout,
                                           delay=cloud_delay)
            issues.extend(iss)
            unknown.extend(unk)
            done_remote.extend(done)
    else:
        unknown.append(unknown_item(
            "online", "OFFLINE_MODE", 1,
            "按 --offline 只查本地账本，线上对账全部未跑"))
    baseline = load_baseline()
    issues = dedupe_issues(issues)
    new, known, hit = baseline_lookup(issues, baseline, use_baseline)
    checked_local = set(JSON_PLATFORMS) | set(DB_ONLY_PLATFORMS)
    checked = checked_local | set(done_remote)
    skipped_plats = {u["platform"] for u in unknown}
    stale_baseline = []
    if online and use_baseline:
        stale_baseline = sorted(
            k for k in baseline
            if k not in hit and k.split("|", 1)[0] not in skipped_plats)
    problem_plats = ({i["platform"] for i in issues}
                     | {u["platform"] for u in unknown})
    clean = sorted(p for p in checked if p not in problem_plats)
    verdict, rc = verdict_of(new, unknown)
    return {
        "at": _now(),
        "readonly": True,
        "mode": "offline" if not online else ("online(no-cloud)" if skip_cloud
                                              else "online"),
        "verdict": verdict,
        "exit_code": rc,
        "new": new,
        "known": known,
        "unknown": unknown,
        "clean": clean,
        "stale_baseline": stale_baseline,
        "stats": stats,
        "baseline": {"path": os.path.relpath(BASELINE_PATH, ROOT).replace("\\", "/"),
                     "enabled": bool(use_baseline),
                     "entries": len(baseline)},
    }


def _fmt_counts(m):
    return " · ".join("%s %d" % (PLAT_CN.get(k, k), v)
                      for k, v in sorted(m.items(), key=lambda kv: (-kv[1], kv[0])))


def render(summary, verbose=False):
    """把 summary 渲染成人能直接读的报告。"""
    out = []
    out.append("== 定时体检 %s（%s，只读：不改台账 / 不删稿 / 不补发）=="
               % (summary["at"], summary["mode"]))
    new, known, unknown = summary["new"], summary["known"], summary["unknown"]
    out.append("")
    if new:
        out.append("✗ 新增问题 %d 项" % len(new))
        for i in new:
            out.append("  [%s] %-11s %-22s %s"
                       % (i["level"], i["platform"],
                          i["code"], i["id"] or "-"))
            out.append("        %s" % i["detail"])
            if i.get("fix"):
                out.append("        → %s" % i["fix"])
    else:
        out.append("✓ 新增问题 0 项")
    out.append("")
    if known:
        if verbose:
            out.append("· 存量已知 %d 项（基线已登记，不重复报警）" % len(known))
            for i in known:
                out.append("  [%s] %-11s %-18s %-22s %s"
                           % (i["level"], i["platform"], i["code"],
                              i["id"] or "-", i.get("baseline_reason") or ""))
        else:
            grp = {}
            for i in known:
                k = (i["platform"], i["code"])
                grp[k] = grp.get(k, 0) + 1
            parts = {}
            for (p, c), n in grp.items():
                parts.setdefault(p, []).append("%s %d" % (c, n))
            out.append("· 存量已知 %d 项（基线已登记，不重复报警；--verbose 展开）"
                       % len(known))
            out.append("  " + "；".join(
                "%s：%s" % (PLAT_CN.get(p, p), " / ".join(v))
                for p, v in sorted(parts.items())))
    else:
        out.append("· 存量已知 0 项")
    out.append("")
    if unknown:
        out.append("? 未知 / 跳过 %d 组（不代表线上没问题，只是这次没读到）"
                   % len(unknown))
        for u in unknown:
            out.append("  - %s「%s」%s"
                       % (PLAT_CN.get(u["platform"], u["platform"]),
                          u["code"], u["reason"]))
    else:
        out.append("? 未知 / 跳过 0 组（本地 + 线上全部读到了）")
    out.append("")
    if summary["clean"]:
        out.append("✓ 本次无问题：%s"
                   % "、".join(PLAT_CN.get(p, p) for p in summary["clean"]))
    st = summary["stats"]
    notes = []
    if st.get("auditing"):
        notes.append("auditing 在途 %d 条（正常发布中，不算故障）"
                     % sum(st["auditing"].values()))
    if st.get("empty_title"):
        notes.append("空标题存量 %d 条（历史遗留，不算故障）"
                     % sum(st["empty_title"].values()))
    if st.get("mirror_lag"):
        notes.append("JSON 镜像滞后（db 真值多出）："
                     + "、".join("%s +%d" % (PLAT_CN.get(k, k), len(v))
                                for k, v in sorted(st["mirror_lag"].items())))
    if summary.get("stale_baseline"):
        notes.append("基线有 %d 条已不再出现（可以清理）：%s"
                     % (len(summary["stale_baseline"]),
                        "、".join(summary["stale_baseline"][:6])))
    if notes:
        out.append("备注：" + "；".join(notes))
        out.append("")
    verdict = summary["verdict"]
    if verdict == "problems":
        out.append("结论：✗ 有 %d 项新增问题待处理（退出码 1）" % len(new))
    elif verdict == "incomplete":
        out.append("结论：? 无新增问题，但有 %d 组未知/跳过 ⇒ 体检不完整"
                   "（退出码 2，不能当绿）" % len(unknown))
    else:
        out.append("结论：✓ 干净（退出码 0）")
    return "\n".join(out)


def write_report(path, summary, text):
    d = os.path.dirname(os.path.abspath(path))
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(json.dumps(summary, ensure_ascii=False, indent=1))
        f.write("\n")


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="定时体检（只读聚合巡检；不加 --apply，不改任何台账）")
    ap.add_argument("--offline", action="store_true",
                    help="只查本地账本，不联网（线上项记未知，不算绿）")
    ap.add_argument("--skip-cloud", action="store_true",
                    help="跳过两朵云公开页核验（省 ~3 分钟；算未知不算绿）")
    ap.add_argument("--cloud-timeout", type=float, default=20.0)
    ap.add_argument("--cloud-delay", type=float, default=1.5,
                    help="两朵云每条间隔秒数（防风控，默认 1.5）")
    ap.add_argument("--no-baseline", action="store_true",
                    help="忽略基线文件，所有问题都按新增报（复核基线）")
    ap.add_argument("--json", default="",
                    help="把机器可读汇总写到这个报告文件（只写报告，不动台账）")
    ap.add_argument("--verbose", action="store_true", help="展开存量已知项")
    a = ap.parse_args(argv)
    summary = gather(online=not a.offline, skip_cloud=a.skip_cloud,
                     use_baseline=not a.no_baseline,
                     cloud_timeout=a.cloud_timeout, cloud_delay=a.cloud_delay)
    text = render(summary, verbose=a.verbose)
    print(text)
    if a.json:
        write_report(a.json, summary, text)
        print("\nJSON → %s" % a.json)
    return summary["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
