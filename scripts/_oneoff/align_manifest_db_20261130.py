#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对齐 `publish_manifest.json` 与 SQLite `platform_posts` 的历史漂移（2026-11-30）。

## 为什么需要单独一轮

`Manifest.save()` 在 2026-11-30 改成 **dirty-only** 之后，db 与 JSON 的
历史漂移不再被某次顺手的 `set()` 夹带写回 —— 这是好事，但也意味着**漂移会
长期停在那里**：JSON 快照说「草稿」，db 说「已发」。旧脚本（`publish_one`
的 dedupe、FIFO 入口、`check_dupe`）有读 JSON 的，就有把已发过的稿再发一遍
的风险。所以要对齐一次，而且要**有据可查地对齐**，不能拿一边覆盖另一边。

## 三方证据与方向（每条都按这个判）

| 字段 | 以谁为准 | 依据 |
|---|---|---|
| `state` | db，但**平台独立台账可否决** | db 是状态机真值；但公众号/知乎/小红书/博客园/头条各有自己的台账，能给出「确实已发/仍是草稿」的旁证 |
| `at` | 取较晚者（`_later_at`） | 状态时点单调不减，db 的 `updated_at` 可能是旧行的导入时间 |
| `title` | db 非空优先 | JSON 里存在旧标题，甚至有两条直接存的是 URL |
| `remote_id` | db 非空优先；公众号用台账 `published_appmsgid` | `10000xxx` 是草稿/预览 id，群发后才是 `2247xxx` |
| `url` | db 非空优先 | JSON 里的 `write-new?draftId=` 是建稿页 URL，不是文章页 |
| `draft_id` | db 非空优先 | 但 `sleek-design/tencentcloud=338084` 是已知串号（实为 openra 草稿），必须清掉 |
| `published_at` | **JSON 优先**，db 补空并被回写 | 实测 `aeo-engine/bilibili` JSON=2026-11-30 10:01（今天真发），db=2026-10-15 21:37（批量导入占位）；db 里 `2026-10-10 01:2x` / `2026-10-14 1x:xx` / `2026-10-17 10:10` 都是同一批占位值 |
| `error`/`note` | **不动** | db 的 `note` 是多用途备注（`file=`、对账说明、`status=published`），不是错误；整批灌进 JSON 的 `error` 就是 11-30 那次事故的一部分 |

**独立台账能确认的东西**（脚本里 `ledger_state()`）：

- 公众号 `data/wechat_published.json`：`status` ∈ draft/published/deleted；
  7 条还带 `published_appmsgid`（真实群发 id）。
- 知乎 `data/zhihu_drafts.json`：`status` ∈ draft/published。
- 小红书 `data/xhs_published.json`：在列表里 = 已发表（带 `note_id`）。
- B站 `data/bili_published.json`：在列表里 = 已发表。
- 博客园 `data/cnblogs_drafts.json`：`status`。
- 头条 `data/toutiao_published.json`：在列表里 = 已发表（11-23 对账用它判掉 3 条幻影）。

`deleted` 是**审计动作**（「线上已发列表查无此稿」/「草稿箱无此 id」），
平台台账如果还留着旧行属于台账没跟上，脚本不拿它推翻 db 的 deleted。

## 安全阀

1. 默认 **干跑**，`--apply` 才写；写前把 manifest 与 ledger.db 各备份一份到 `tmp/`。
2. **禁止清空已有字段**，除非命中 `ALLOW_CLEAR` 白名单（每条都带审计理由）。
3. 目标 state 必须落在 `state.STATES` 里（拒绝把 `draft`/`auditing` 写进快照）。
4. db 侧只做**单行 UPDATE**（白名单字段），不碰 `upsert_post`（它会把空值当不更新，且会顺手改 `updated_at`）。
5. 写后自检：格式幂等（`save_manifest_obj(load_manifest_json())` 字节一致）+ 二次计算 0 变更。

用法：

    python scripts/_oneoff/align_manifest_db_20261130.py            # 干跑，看报告
    python scripts/_oneoff/align_manifest_db_20261130.py --apply    # 真写
"""

import argparse
import json
import os
import shutil
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import db                                                    # noqa: E402
from multiplatform import state as S                        # noqa: E402

DATA = os.path.join(ROOT, "data")
MANIFEST = S.MANIFEST
DBFILE = os.path.join(DATA, "ledger.db")
TMP = os.path.join(ROOT, "tmp")

# 只允许清空这些字段（每条都写明为什么）。
#   sleek-design/tencentcloud 的 draft_id=338084 是 11-30 查实的串号：打开是
#   openra 的草稿，平台草稿箱里根本没有 338084 这篇 sleek 的稿。
#   ep-001-super-mario-bros/zhihu 是 11-25 核过草稿箱 11 条里没有该 id 的幻影。
ALLOW_CLEAR = {
    ("sleek-design", "tencentcloud", "draft_id"),
    ("ep-001-super-mario-bros", "zhihu", "remote_id"),
    ("ep-001-super-mario-bros", "zhihu", "url"),
    ("ep-001-super-mario-bros", "zhihu", "draft_id"),
}

# db 侧允许写的字段（白名单，防手滑写错列）。
DB_FIELDS = ("state", "remote_id", "url", "title", "draft_id",
             "published_at", "note", "attempt")

# 公众号：草稿/预览 id 是 10000xxxx，群发后变成 2247xxxx。
WECHAT_DRAFT_PREFIX = "10000"


def _load_json(name, default):
    try:
        with open(os.path.join(DATA, name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def load_ledgers():
    """各平台独立台账（拿不到就当空，不连累对齐）。"""
    wechat = _load_json("wechat_published.json", {}) or {}
    xhs = _load_json("xhs_published.json", []) or []
    bili = _load_json("bili_published.json", []) or []
    toutiao = _load_json("toutiao_published.json", []) or []
    zhihu = _load_json("zhihu_drafts.json", {}) or {}
    cnblogs = _load_json("cnblogs_drafts.json", {}) or {}

    def _ids(rows):
        out = {}
        for e in rows:
            if isinstance(e, dict) and e.get("id"):
                out[e["id"]] = e
        return out

    return {
        "wechat": wechat if isinstance(wechat, dict) else {},
        "xhs": _ids(xhs),
        "bili": _ids(bili),
        "toutiao": _ids(toutiao),
        "zhihu": zhihu if isinstance(zhihu, dict) else {},
        "cnblogs": cnblogs if isinstance(cnblogs, dict) else {},
    }


def load_db():
    conn = db.get_conn()
    try:
        rows = [dict(r) for r in conn.execute("SELECT * FROM platform_posts")]
    finally:
        db.close_conn()
    return {(r["case_id"], r["platform"]): r for r in rows}


def ledger_state(plat, cid, row, led):
    """平台独立台账给出的确定状态；给不出就 None。

    两条边界（都是实测踩出来的）：

    * `deleted` 是审计动作（「线上已发列表查无此稿」/「草稿箱无此 id」），
      台账若还留着旧行属于台账滞后，不推翻 db。
    * 台账说 draft、db 说 published **且 db 有 `published_at`** 时，不否决 ——
      `ext-ep-002-2048/zhihu` 就是这样：db.note 写着「11-25 补账：本人 07:27
      发表（线上 created=1795562856）」，而 `zhihu_drafts.json` 还停在 11-04 的
      draft。`published_at` 是发表证据，台账不能凭一句「我这儿还是 draft」抹掉。
    """
    db_state = S._norm_state(row["state"]) if row else ""
    if db_state == "deleted":
        return None
    claim = _ledger_claim(plat, cid, led)
    if claim == "draft_saved" and db_state == "published" \
            and (row.get("published_at") or "").strip():
        return None
    return claim


def _ledger_claim(plat, cid, led):
    """台账里这条记录到底处于什么状态（能判定时）。"""
    if plat == "wechat":
        e = led["wechat"].get(cid) or {}
        st = (e.get("status") or "").strip()
        if st == "published":
            return "published"
        if st == "draft":
            return "draft_saved"
        return None
    if plat == "zhihu":
        e = led["zhihu"].get(cid) or {}
        st = (e.get("status") or "").strip()
        if st == "published":
            return "published"
        if st == "draft":
            return "draft_saved"
        return None
    if plat == "cnblogs":
        e = led["cnblogs"].get(cid) or {}
        st = (e.get("status") or "").strip()
        return "published" if st == "published" else None
    if plat == "xhs":
        return "published" if cid in led["xhs"] else None
    if plat.startswith("bilibili"):
        return "published" if cid in led["bili"] else None
    if plat == "toutiao":
        return "published" if cid in led["toutiao"] else None
    return None


ALIYUN_URL = "https://developer.aliyun.com/article/%s"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


def check_aliyun(rows):
    """复核 aliyun 里 state=auditing 的行：公开页 200 + 无「内容审核中」横幅 = 已发表。

    阿里云三态（见 PLAYBOOK）：跳 `/article/<aid>` 只算已提交；带登录态页头有
    「内容审核中」才是审核中；只有公开页 200 + 正文命中 + 无横幅才算 published。
    db 里 4 条 11-26~11-30 的 `auditing` 是发布当天落的，之后过审没人回写。
    """
    out = {}
    for (cid, plat), row in rows.items():
        if plat != "aliyun":
            continue
        if (row.get("state") or "").strip() != "auditing":
            continue
        rid = (row.get("remote_id") or "").strip()
        if not rid:
            continue
        url = ALIYUN_URL % rid
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=25) as r:
                code = r.getcode()
                html = r.read().decode("utf-8", "ignore")
        except Exception as e:                                 # noqa: BLE001
            out[(cid, plat)] = ("ERR", url, str(e)[:60])
            continue
        ok = code == 200 and "内容审核中" not in html
        out[(cid, plat)] = ("published" if ok else "auditing", url,
                            "HTTP %d / %dB / 无横幅" % (code, len(html)))
    return out


def tg_article_url(rid, plat):
    """按平台拼公开发表页 URL（只在 JSON 存的是建稿页 URL 时兜底用）。"""
    rid = (rid or "").strip()
    if not rid:
        return ""
    if plat == "tencentcloud":
        return "https://cloud.tencent.com/developer/article/%s" % rid
    if plat.startswith("bilibili"):
        return "https://www.bilibili.com/read/cv%s" % rid
    if plat == "zhihu":
        return "https://zhuanlan.zhihu.com/p/%s" % rid
    if plat == "xhs":
        return "https://www.xiaohongshu.com/explore/%s" % rid
    return ""


def _is_draft_url(u):
    u = (u or "").strip()
    return bool(u) and ("write-new" in u or "draftId" in u)


def plan_db_normalize(rows, disk, led):
    """db 该补/该修的值（返回 {(cid,plat): {field: value}}）。

    原则：**只补空值**，唯一的例外是
      ① 公众号 `remote_id` 存的是草稿 id、台账里有真实 `published_appmsgid`；
      ② `published_at` 以 JSON 为准（db 里是批量导入占位，见模块头注释）。
    """
    up = {}

    def put(cid, plat, field, val):
        if not val:
            return
        up.setdefault((cid, plat), {})[field] = val

    for (cid, plat), row in rows.items():
        jn = (disk.get(cid) or {}).get(plat) or {}
        # ① 公众号 id 归位：草稿 id 进 draft_id，群发 id 进 remote_id
        if plat == "wechat":
            e = led["wechat"].get(cid) or {}
            appid = (e.get("published_appmsgid") or "").strip()
            rid = (row.get("remote_id") or "").strip()
            did = (row.get("draft_id") or "").strip()
            if appid and (not rid or (rid.startswith(WECHAT_DRAFT_PREFIX) and rid != appid)):
                if rid and rid.startswith(WECHAT_DRAFT_PREFIX) and not did:
                    put(cid, plat, "draft_id", rid)
                put(cid, plat, "remote_id", appid)
        # ② 空值补齐（db 空、JSON 有）
        for f in ("remote_id", "url", "title", "draft_id"):
            if not (row.get(f) or "").strip():
                v = (jn.get(f) or "").strip()
                if f == "draft_id" and (cid, plat, "draft_id") in ALLOW_CLEAR:
                    continue
                if f == "url" and _is_draft_url(v):
                    continue
                put(cid, plat, f, v)
        # ③ published_at 以 JSON 为准（只对「已发表」行回写，避免给草稿造发表时点）
        st = ledger_state(plat, cid, row, led) or S._norm_state(row["state"])
        jp = (jn.get("published_at") or "").strip()
        dp = (row.get("published_at") or "").strip()
        if jp and st == "published" and jp[:16] != dp[:16]:
            put(cid, plat, "published_at", jp)
        # ④ URL 是建稿页 → 用 db 的文章 URL 或按 rid 拼
        u = (row.get("url") or "").strip()
        if _is_draft_url(u):
            fix = tg_article_url(row.get("remote_id"), plat)
            if fix:
                put(cid, plat, "url", fix)
    # ⑤ 白名单清空：db 里同名字段也一起清，否则下一轮又从 db 填回 JSON
    for (c, p, f) in ALLOW_CLEAR:
        row = rows.get((c, p))
        if row and (row.get(f) or "").strip():
            up.setdefault((c, p), {})[f] = ""
    return up


def build_target(cid, plat, jnode, row, led, dbfix):
    """算一条目标记录：JSON 底座 + 按方向覆盖。返回 (node, changes)。"""
    node = dict(jnode or {})
    before = dict(node)
    if row is None:
        return node, {}
    # 先叠加 db 补丁（让 JSON 与 db 写后的值一致）
    row = dict(row)
    for k, v in (dbfix.get((cid, plat)) or {}).items():
        row[k] = v

    st = ledger_state(plat, cid, row, led) or S._norm_state(row["state"])
    old_state = S._norm_state(node.get("state"))
    node["state"] = st
    # `at` = **该状态进入的时点**，只在状态真的变了（或原本就没有）时才前移。
    # 无脑取 `_later_at` 会把「今天某次批量 upsert 顺手刷了 updated_at」当成状态
    # 变更：实测 85 条里大半是这种噪音（例如今天公众号那一跑把一批 draft 行的
    # updated_at 刷成 10:11:40），`at` 全变今天，等于把历史抹平。
    if st != old_state or not (node.get("at") or "").strip():
        node["at"] = S._later_at(node.get("at"),
                                 row.get("updated_at") or row.get("published_at"))
    node["title"] = (row.get("title") or "").strip() or node.get("title") or ""
    att = max(int(node.get("attempt") or 0), int(row.get("attempt") or 0))
    if att or "attempt" in node:
        node["attempt"] = att
    for f in ("remote_id", "url", "draft_id"):
        if (cid, plat, f) in ALLOW_CLEAR:
            node.pop(f, None)          # 白名单清空：db 里残留的也一并清（见 plan）
            continue
        v = (row.get(f) or "").strip()
        if v:
            node[f] = v
        # db 为空、又不在白名单 ⇒ 保留 JSON 现值（JSON 是这些字段的原生家）
    # published_at：**只对齐 JSON 已有的值**，不从 db 凭空补。
    #   db 里大量 `2026-10-10 01:2x` / `2026-10-17 10:10` 是批量导入占位，
    #   补进 263 条 JSON 等于把假时点扩散到快照里（口径：宁缺勿假）。
    jp = (node.get("published_at") or "").strip()
    if jp:
        node["published_at"] = jp
    else:
        node.pop("published_at", None)

    changes = {}
    for k in set(before) | set(node):
        if before.get(k) != node.get(k):
            changes[k] = (before.get(k), node.get(k))
    return node, changes


def build_entry_from_db(cid, plat, row, led, dbfix=None):
    """db 独有记录 → 新建 JSON 条目（线上已核过 200，见报告）。"""
    row = dict(row)
    for k, v in ((dbfix or {}).get((cid, plat)) or {}).items():
        row[k] = v
    st = ledger_state(plat, cid, row, led) or S._norm_state(row["state"])
    node = {
        "state": st,
        "at": (row.get("updated_at") or row.get("published_at") or "").strip(),
        "title": (row.get("title") or "").strip(),
        "attempt": int(row.get("attempt") or 0),
    }
    for f in ("remote_id", "url", "draft_id", "published_at"):
        if (cid, plat, f) in ALLOW_CLEAR:
            continue
        v = (row.get(f) or "").strip()
        if v:
            node[f] = v
    note = (row.get("note") or "").strip()
    if note and not note.startswith("file="):
        node["error"] = note
    return node


def write_db(updates):
    conn = db.get_conn()
    try:
        for (cid, plat), fields in sorted(updates.items()):
            bad = [k for k in fields if k not in DB_FIELDS]
            if bad:
                raise SystemExit("非法字段 %s" % bad)
            sets = ", ".join("%s=?" % k for k in fields)
            conn.execute(
                "UPDATE platform_posts SET %s WHERE case_id=? AND platform=?" % sets,
                list(fields.values()) + [cid, plat])
        conn.commit()
    finally:
        db.close_conn()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真写（默认干跑）")
    ap.add_argument("--limit-print", type=int, default=6, help="每类最多打印几条")
    a = ap.parse_args()

    stamp = time.strftime("%Y%m%d-%H%M%S")
    os.makedirs(TMP, exist_ok=True)
    disk = S.load_manifest_json()
    rows = load_db()
    led = load_ledgers()
    dbfix = plan_db_normalize(rows, disk, led)
    ali = check_aliyun(rows)
    for (cid, plat), (verdict, _url, _ev) in ali.items():
        if verdict == "published":
            dbfix.setdefault((cid, plat), {})["state"] = "published"

    new = {}
    added, changed, cleared, state_moves = [], [], [], []
    guard = []
    for cid in sorted(set(disk) | {k[0] for k in rows}):
        plats = set(disk.get(cid) or {}) | {p for (c, p) in rows if c == cid}
        for plat in sorted(plats):
            jn = (disk.get(cid) or {}).get(plat)
            row = rows.get((cid, plat))
            if row is None:
                new.setdefault(cid, {})[plat] = jn
                continue
            if jn is None:
                node = build_entry_from_db(cid, plat, row, led, dbfix)
                new.setdefault(cid, {})[plat] = node
                added.append((cid, plat, node.get("state"), node.get("remote_id")))
                continue
            node, ch = build_target(cid, plat, jn, row, led, dbfix)
            if node.get("state") not in S.STATES:
                guard.append((cid, plat, "非法 state=%r" % node.get("state")))
            for f, (old, now) in ch.items():
                if old and not now and (cid, plat, f) not in ALLOW_CLEAR:
                    guard.append((cid, plat, "试图清空 %s（原值 %r）" % (f, old)))
            if (cid, plat, "draft_id") in ALLOW_CLEAR:
                node.pop("draft_id", None)
            if "state" in ch:
                state_moves.append((cid, plat, ch["state"][0], ch["state"][1]))
            if any(f != "state" for f in ch):
                changed.append((cid, plat, {k: v for k, v in ch.items() if k != "state"}))
            new.setdefault(cid, {})[plat] = node

    # ---- 报告 ----
    print("== 对齐计划（%s）==" % ("APPLY" if a.apply else "DRY-RUN"))
    print("JSON case %d → %d ；db 行 %d ；db 待修 %d 条"
          % (len(disk), len(new), len(rows), len(dbfix)))
    if added:
        print("\n[新增 case（db 有、JSON 无）] %d" % len(added))
        for cid, plat, st, rid in added[:a.limit_print]:
            print("   + %-30s %-12s %-10s rid=%s" % (cid[:30], plat, st, rid))
    if state_moves:
        print("\n[state 变更] %d" % len(state_moves))
        bucket = {}
        for cid, plat, o, n in state_moves:
            bucket.setdefault("%s → %s" % (o, n), []).append((cid, plat))
        for k in sorted(bucket, key=lambda x: -len(bucket[x])):
            rows_k = bucket[k]
            print("   %-26s %3d 条  例: %s" % (k, len(rows_k),
                  ", ".join("%s/%s" % r for r in rows_k[:3])))
            if k in ("published → deleted", "draft_saved → deleted"):
                for cid, plat in rows_k:
                    print("      - %-28s %-11s（审计记录见 db.note）" % (cid[:28], plat))
    if changed:
        print("\n[非 state 字段] %d 条" % len(changed))
        cnt = {}
        for cid, plat, ch in changed:
            for f in ch:
                cnt[f] = cnt.get(f, 0) + 1
        print("   字段计数:", dict(sorted(cnt.items(), key=lambda t: -t[1])))
        shown = 0
        for cid, plat, ch in changed:
            if shown >= a.limit_print:
                break
            print("   %-28s %-11s %s" % (cid[:28], plat,
                  "; ".join("%s: %r → %r" % (f, o, n) for f, (o, n) in sorted(ch.items()))[:150]))
            shown += 1
    if dbfix:
        print("\n[db 回写] %d 条（单行 UPDATE）" % len(dbfix))
        for (cid, plat), f in list(sorted(dbfix.items()))[:a.limit_print]:
            print("   %-28s %-11s %s" % (cid[:28], plat, {k: v[:26] for k, v in f.items()}))
    if ali:
        print("\n[阿里云公开页复核] %d 条" % len(ali))
        for (cid, plat), (verdict, url, ev) in sorted(ali.items()):
            print("   %-28s %-6s → %-10s %s" % (cid[:28], plat, verdict, ev))
            print("      %s" % url)

    if guard:
        print("\n✗ 安全阀拦截 %d 处，未写盘：" % len(guard))
        for g in guard[:10]:
            print("   ", g)
        return 2

    if not a.apply:
        print("\n[干跑] 加 --apply 才写盘")
        return 0

    # ---- 备份 + 写 ----
    mf_bak = os.path.join(TMP, "manifest_pre_align_%s.json" % stamp)
    db_bak = os.path.join(TMP, "ledger_pre_align_%s.db" % stamp)
    shutil.copy2(MANIFEST, mf_bak)
    shutil.copy2(DBFILE, db_bak)
    print("\n备份: %s / %s" % (os.path.basename(mf_bak), os.path.basename(db_bak)))

    write_db(dbfix)
    S.save_manifest_obj(new)
    print("已写 db %d 条、manifest 1 本" % len(dbfix))

    # ---- 写后自检 ----
    after = S.load_manifest_json()
    text1 = S.dump_manifest_text(after)
    with open(MANIFEST, encoding="utf-8", newline="") as f:
        text2 = f.read()
    print("格式幂等:", "✓" if text1 == text2 else "✗")

    rows2 = load_db()
    led2 = load_ledgers()
    dbfix2 = plan_db_normalize(rows2, after, led2)
    left = 0
    for cid in sorted(set(after) | {k[0] for k in rows2}):
        for plat in sorted({p for (c, p) in rows2 if c == cid} | set(after.get(cid) or {})):
            jn = (after.get(cid) or {}).get(plat)
            row = rows2.get((cid, plat))
            if row is None or jn is None:
                continue          # 单边记录（只有 JSON 或只有 db）不算残留
            _, ch = build_target(cid, plat, jn, row, led2, dbfix2)
            if ch:
                left += 1
    print("二次计算残留变更: %d 条 %s" % (left, "✓" if left == 0 else "✗"))
    return 0 if (text1 == text2 and left == 0) else 1


if __name__ == "__main__":
    sys.exit(main())
