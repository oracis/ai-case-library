#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FIFO 共用：按 `(case_id, platform)` 剔「已发表案例的旧稿」。

🚨 架构级根因（2026-11-07 两起重复稿 + 历史两起，见 PRD #90）
------------------------------------------------------------------
项目里幂等键是 `(case_id, platform)`，唯一实现是
`publish_guard.check_dupe()`。但 `publish_one.run()` 的 FIFO 分支是
**直接 subprocess 调各平台脚本**，整条绕过 11 闸 ⇒ 四个 FIFO 入口只能
各自认亲，而且用的都是**可变的键**：

  * `wechat_fifo.pick_oldest`      只按标题剔同名（注释自己写了「更早的
                                   同名旧稿剔不掉」）
  * `bilibili_publish.send_draft`  只按 manifest 的 remote_id / title，
                                   而 manifest 的 title 是建稿时的镜像
                                   （#83 口径），二号箱内 8 条 11-06 全换过
  * `xhs_publish.pick_draft`       11-07 已改成 case 级（本模块是它的共用版）
  * `bilibili2`                    同 bilibili，账簿还在游戏仓

标题会改（`divine-widgets` 11-02 改过）、id 有两套（`ep-*` / `ext-ep-*`）、
台账会滞后 ⇒ 只要认不出，FIFO 就会把「旧标题的已发稿」再发一遍。
历史：10-18 prosp 12:09/22:14 两篇、11-04 重复建稿、11-07 Freedoom
（公众号）、11-07 Divine（小红书，发后删除）。

本模块只做三件事，**不碰平台侧、不改标题、不写盘**：

  1. `published_case_ids()`：已发案例集合 = SQLite 真值 ∪ 各平台 JSON 快照。
     db 在迁移期常不全（实测 xhs 8 条 vs JSON 32 条、wechat 40 vs JSON 47），
     只认 db 就会漏；只认 JSON 又会漏 db-only 的新记录 ⇒ 必须取并集。
     归一走 `publish_guard.norm_id`（`ext-ep-001-x → ep-001-x`），堵两套 id。
  2. `filter_rows()`：认到 case_id 且已发 ⇒ 跳过；**认不出的孤儿保留**
     （否则箱里那批孤儿永远发不出去，见 #88）。
  3. 只拦 `published`，不拦 `draft` —— FIFO 发的本来就是箱里的草稿。
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import publish_guard as PG  # noqa: E402  复用 norm_id / _ro_conn，不另造口径

# 与 publish_guard.PUBLISHED_STATES 同口径（含审核通过即公开的写法）
PUBLISHED_STATES = frozenset({
    "published", "publish", "sent", "success", "audited", "auditing_passed",
})

# 「已占用」= 发过、且没有被撤回。"deleted" 也要算进来（2026-11-10）：
# 平台侧删一篇是**人工决定**（公众号 `wx-100000514` 就是删了带破折号的重复稿，
# 另建一篇替代），FIFO **不该**替人决定「删了就该自动重发」。
# 只把它写进 PUBLISHED_STATES 会污染那个集合的语义（deleted ≠ published），
# 所以单独一个集合，只在「算不算已占用」的两处用它。
OCCUPIED_STATES = PUBLISHED_STATES | frozenset({"deleted"})

DATA = os.path.join(ROOT, "data")


def norm(cid):
    """`ext-ep-001-x → ep-001-x`；空值返回空串。"""
    return PG.norm_id(cid)


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _ids_from_rows(data):
    """快照既可能是 list[{id}]，也可能是 dict[cid]=记录。"""
    out = set()
    if isinstance(data, list):
        for r in data:
            if isinstance(r, dict) and r.get("id"):
                out.add(norm(r["id"]))
    elif isinstance(data, dict):
        for k, v in data.items():
            if str(k).startswith("_"):
                continue
            # dict 值带状态字段时只收「已占用」的；纯 dict 快照视为全已发
            if isinstance(v, dict) and v.get("status"):
                if str(v["status"]).strip().lower() in OCCUPIED_STATES:
                    out.add(norm(k))
            else:
                out.add(norm(k))
    return {x for x in out if x}


def _db_ids(platform, db_path=None):
    """SQLite 真值。**只读**连接：不许为了「读」去建表（#82 红线）。"""
    conn = PG._ro_conn(db_path)
    if conn is None:
        return set()
    try:
        rows = conn.execute(
            "SELECT case_id, state, remote_id FROM platform_posts "
            "WHERE platform=?", (platform,)).fetchall()
    except Exception:                                       # noqa: BLE001
        return set()
    finally:
        conn.close()
    out = set()
    for r in rows:
        state = str(r["state"] or "").strip().lower()
        # 🚨 不许用 `or remote_id` 判已发！`publish_guard.check_dupe()` 那套
        #    是给**新写**路径防重复建稿用的；FIFO 发的就是箱里的草稿，
        #    草稿记录同样带 remote_id（公众号存的是草稿 appmsgid）。
        #    2026-11-07 实跑：加了 `or remote_id` 会把公众号草稿箱里
        #    36 条 status=draft、远端已发表列表无同名的**待发稿**全误杀
        #    （可发候选 49→12）。逐条核三证才抓出来 ⇒ 这里只认状态。
        # ⚠ 用 OCCUPIED_STATES 而不是 PUBLISHED_STATES：`deleted` 也要占位，
        #   否则「发过又被删」的稿会被当成没发过，FIFO 自动再发一次。
        if state in OCCUPIED_STATES:
            out.add(norm(r["case_id"]))
    return {x for x in out if x}


def _manifest_ids(platform, data_dir):
    """`publish_manifest.json`：cid → {plat: {state}}。状态滞后时以 db 为准。"""
    d = _load(os.path.join(data_dir, "publish_manifest.json")) or {}
    out = set()
    for cid, per in (d.items() if isinstance(d, dict) else []):
        rec = (per or {}).get(platform) or {}
        if str(rec.get("state") or "").strip().lower() in PUBLISHED_STATES:
            out.add(norm(cid))
    return out


def _snapshot_ids(platform, data_dir):
    """各平台 JSON 快照（迁移期 db 不全时的兜底）。"""
    out = set(_manifest_ids(platform, data_dir))
    files = {
        "xhs": ("xhs_published.json",),
        "wechat": ("wechat_published.json", "wechat_standalone.json"),
        "bilibili": ("bili_published.json",),
        # ⚠ 别把 longtail_sync.json / yun_finalize.json 塞进来：前者是
        #   `<case>-<日期>-<序号>` 批次键、后者键虽是 case 但值里存的是
        #   tc_state/al_state 且含未发表草稿 ⇒ 会把没发过的稿全误杀。
        #   这两个平台也不在 FIFO_PLATFORMS，用 manifest 一路就够。
    }.get(platform, ())
    for name in files:
        out |= _ids_from_rows(_load(os.path.join(data_dir, name)))
    return {x for x in out if x}


def published_case_ids(platform, extra=(), db_path=None, data_dir=None):
    """已发表案例 id 的**并集**（实际语义：「这个 case 在该平台别再自动发了」）。

    ⚠ 集合里也包含 `deleted`（发过又被平台删掉）—— 删是人工决定，FIFO 不该
      自动把它再发一遍（见 `OCCUPIED_STATES` 的注释）。
    extra 供调用方补自己平台的旁证。
    db_path / data_dir 可注入，单测不必碰真库真台账。
    """
    data_dir = data_dir or DATA
    ids = _db_ids(platform, db_path) | _snapshot_ids(platform, data_dir)
    ids |= {norm(x) for x in (extra or ()) if x}
    return {x for x in ids if x}


def case_is_published(platform, cid, **kw):
    """单个 case 是否已在该平台发表。认不出 case 返回 False（不拦孤儿）。"""
    cid = norm(cid)
    return bool(cid) and cid in published_case_ids(platform, **kw)


def filter_rows(rows, platform, case_of, case_ids=None, extra=(),
                label="FIFO", verbose=True, title_of=None, index=None):
    """剔掉「已发表案例的旧稿」。返回 (kept, skipped)。

    rows:     任意可迭代对象（草稿 dict / (ts, aid, item) 元组都行）
    case_of:  callable(row) -> case_id 或 ""；由各入口用**自己的稳定键**认亲
              （公众号用 appmsgid→台账、B站用产物 h1 / 游戏仓期次、
                小红书用 out/xhs/<id>/note.json）
    case_ids: 已算好的集合，避免同一轮重复读盘；None 时现算
    title_of / index: 可选，case_of 认不出时按标题**精确**补认亲（唯一命中才转正）
    """
    pub = case_ids if case_ids is not None else published_case_ids(
        platform, extra=extra)
    kept, skipped, resolved = [], [], []
    for r in rows:
        cid = norm(case_of(r))
        if not cid and title_of:
            t = title_of(r)
            cid, _src = resolve_orphan(t, index)
            if cid:
                resolved.append((cid, t))
        if cid and cid in pub:
            skipped.append((cid, r))
        else:
            kept.append(r)
    if verbose:
        if resolved:
            print("[%s] 补认亲 %d 条（标题精确唯一命中）：%s"
                  % (label, len(resolved),
                     "、".join("%s《%s》" % (c, str(t)[:30]) for c, t in resolved[:4])))
        if skipped:
            print("[%s] 跳过 %d 条已发表案例的旧稿：%s"
                  % (label, len(skipped), "、".join(c for c, _ in skipped[:4])))
    return kept, skipped


# ---------------------------------------------------------------- 孤儿稿策略（③④）

ORPHAN_REPORT_NAME = "orphan_drafts.json"
MAX_ORPHANS_PER_RUN = 1
_DERIVED_SUFFIXES = frozenset({
    "b2", "tc", "aliyun", "tencentcloud", "csdn", "cnblogs", "zhihu",
    "xhs", "toutiao", "wechat", "cover", "free", "anti",
})
_H1_RE = re.compile(r"<h1[^>]*>(.*?)</h1>", re.S | re.I)
_TAG_RE = re.compile(r"<[^>]+>")


def norm_title(t):
    """标题精确匹配用归一：只去空白，不做模糊/相似度匹配。"""
    return re.sub(r"\s+", "", str(t or "")).strip()


def _stem_cid(stem):
    """产物文件名 → case_id；先剥派生后缀，再由 norm 剥 `ext-` 前缀。"""
    parts = stem.split("-")
    while len(parts) > 1 and parts[-1].lower() in _DERIVED_SUFFIXES:
        parts.pop()
    return norm("-".join(parts))


def _first_h1(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    if path.endswith(".html"):
        m = _H1_RE.search(text)
        return _TAG_RE.sub("", m.group(1)).strip() if m else ""
    for line in text.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return ""


def build_title_index(data_dir=None, out_dir=None):
    """只读建「归一标题 → {case_id: 来源}」精确索引，供孤儿补认亲。

    证据源（只收精确命中；同一标题对应多个 case 时保留集合，由
    `resolve_orphan` 判多义并拒绝自动认亲）：
      1. `out/articles/*.html|*.md` 首个 h1（case_id 取文件名，剥派生后缀）
      2. `data/toutiao_titles.json`（标题单一源）
      3. `data/cases.json`（name / name_en / title）
    """
    data_dir = data_dir or DATA
    out_dir = out_dir or os.path.join(ROOT, "out", "articles")
    index = {}

    def _add(title, cid, src):
        nt = norm_title(title)
        cid = norm(cid)
        if nt and cid:
            index.setdefault(nt, {})[cid] = src

    if os.path.isdir(out_dir):
        for fn in sorted(os.listdir(out_dir)):
            if not fn.endswith((".html", ".md")):
                continue
            cid = _stem_cid(fn.rsplit(".", 1)[0])
            if not cid:
                continue
            try:
                t = _first_h1(os.path.join(out_dir, fn))
            except OSError:
                continue
            if t:
                _add(t, cid, "out/articles")
    try:
        with open(os.path.join(data_dir, "toutiao_titles.json"),
                  encoding="utf-8") as f:
            titles = json.load(f) or {}
        for cid, rec in titles.items():
            t = (rec or {}).get("title") if isinstance(rec, dict) else rec
            if t:
                _add(t, cid, "toutiao_titles.json")
    except (OSError, ValueError):
        pass
    try:
        with open(os.path.join(data_dir, "cases.json"), encoding="utf-8") as f:
            cases = json.load(f) or {}
        rows = cases.values() if isinstance(cases, dict) else cases
        for rec in rows:
            if not isinstance(rec, dict):
                continue
            for key in ("name", "name_en", "title"):
                if rec.get(key):
                    _add(rec[key], rec.get("id"), "cases.json")
    except (OSError, ValueError):
        pass
    return index


def resolve_orphan(title, index=None, data_dir=None, out_dir=None):
    """按标题精确补认亲。返回 `(cid, source)`；0 命中或多义返回 `("", "")`。

    ⛔ 绝不按相似度投票：标题改过、认不出的稿保持孤儿，由限额策略处理。
    """
    if index is None:
        index = build_title_index(data_dir, out_dir)
    cids = index.get(norm_title(title)) or {}
    if len(cids) == 1:
        cid, src = next(iter(cids.items()))
        return cid, src
    return "", ""


def partition_orphans(rows, case_of, title_of, id_of=None, index=None,
                      max_orphans=MAX_ORPHANS_PER_RUN, verbose=True):
    """在**已排序**的候选上做「补认亲 + 孤儿限额」。返回 `(kept, deferred, report)`。

    · `case_of(r)` 空时按 `title_of(r)` 精确补认亲，唯一命中即转正（非孤儿）；
    · 真孤儿按最久排序最多放行 `max_orphans` 条，其余进 `deferred` 待人工裁定；
    · `report` 用于打印与 `write_orphan_report` 落盘，不是台账真值。
    """
    kept, deferred, resolved, orphans = [], [], [], []
    seen = 0
    for r in rows:
        try:
            cid = norm(case_of(r))
        except Exception:                                   # noqa: BLE001
            cid = ""
        title = title_of(r) if title_of else ""
        if not cid and title:
            cid, src = resolve_orphan(title, index)
            if cid:
                resolved.append({"cid": cid, "title": title, "source": src})
        if cid:
            kept.append(r)
            continue
        item = {"id": str(id_of(r)) if id_of else "", "title": title}
        orphans.append(item)
        if seen < max_orphans:
            seen += 1
            kept.append(r)
        else:
            deferred.append(item)
    report = {
        "total": len(rows), "resolved": resolved,
        "orphans": orphans, "deferred": deferred,
        "max_orphans": max_orphans,
    }
    if verbose and (resolved or orphans):
        if resolved:
            print("[孤儿策略] 补认亲 %d 条（标题精确唯一命中）：%s"
                  % (len(resolved), "、".join(
                      "%s《%s》" % (x["cid"], str(x["title"])[:30])
                      for x in resolved[:4])))
        if orphans:
            print("[孤儿策略] 真孤儿 %d 条，本轮最多自动放行 %d 条；"
                  "暂缓 %d 条待人工裁定：%s"
                  % (len(orphans), max_orphans, len(deferred),
                     "、".join(str(x["title"])[:30] for x in deferred[:4]) or "无"))
    return kept, deferred, report


def write_orphan_report(report, path=None):
    """原子写可观测孤儿清单（仅入口在真发路径显式调用；不碰台账真值）。"""
    import atomicio
    p = path or os.path.join(DATA, ORPHAN_REPORT_NAME)
    atomicio.write_json(p, report, indent=2, newline="", trailing_newline=False)
    return p
