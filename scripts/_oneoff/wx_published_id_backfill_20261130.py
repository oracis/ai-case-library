#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""公众号已发台账：把「远程 id 还挂在草稿镜像上」的 12 条按线上真值回填。

## 为什么需要这一步

公众号的 id 会**在群发那一刻变脸**：建稿时拿到的是草稿镜像 id
（`100000466` / `100001035` 这种六位数），群发成功后线上是 `2247485xxx`。
`wechat_publish.save_published()` 只把 `appmsgid` 写进 db 的 `remote_id`，
所以凡是「建稿 id 被当发表 id 记下来」的记录，db 里就留着草稿镜像：

    macwall        remote_id=100000478  (真 id 2247485063)
    nutria-9e3eaa  remote_id=100000466  (真 id 2247485062)
    ...

后果不是「少个字段」那么轻：`ledger_health` 的 STALE/NO_ID 判据、`check_dupe`
按 id 比对、`verify_page` 按 id 回读，全都会指着一条草稿。2026-11-30
用户点名要处理 macwall 这一条，查下来是同一根因的 12 条。

## 判据（两条独立通道都得对上）

1. **线上已发表列表**按标题唯一命中（`title_match`，候选必须唯一，
   且该 appmsg_id 没被别的 case 占用）；
2. **公开页渲染回读**：用 CDP 真开一次 `content_url`，`document.title`
   必须与线上列表里的标题归一化相等 —— 列表接口是平台自己说的，
   公开页是读者看到的，两者对上才算数。

不满足就进 `refuse`，宁可留旧值也不猜。放宽的那一路（本地标题是远端标题
的超集，典型是后台把标题改短了）只在「唯一候选 + 前缀」时启用，并且要求
`--allow-prefix` 显式打开。

## 落盘口径（照 11-30 已修的那批，别自创第三种）

| 位置 | 字段 | 值 |
|---|---|---|
| `wechat_published.json` | `appmsgid` | **不动**（草稿镜像，是建稿证据） |
| | `published_appmsgid` | 线上真 id |
| | `url` | 公开页 `content_url` |
| `platform_posts`(db) | `remote_id` | 线上真 id |
| | `draft_id` | 草稿镜像（为空才补） |
| | `published_at` / `updated_at` | **不动**（不是新发表，别把时点刷成今天） |
| `publish_manifest.json` | `remote_id` / `draft_id` / `url` | 同上 |

顺手清掉 manifest 里 `"error": "file="` 的垃圾值 —— 那是 11-30 已修的
「空 file 拼出字面量 file=」事故残留在 JSON 快照里的最后一批（db 侧已清空，
所以不会再生）。

用法：

    python scripts/_oneoff/wx_published_id_backfill_20261130.py            # 干跑
    python scripts/_oneoff/wx_published_id_backfill_20261130.py --apply
    python scripts/_oneoff/wx_published_id_backfill_20261130.py --apply --allow-prefix
"""
from __future__ import print_function

import argparse
import json
import os
import shutil
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

for _k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
           "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)
os.environ["no_proxy"] = "127.0.0.1,localhost"

import atomicio                                                     # noqa: E402
import ledger as L                                                  # noqa: E402
from title_match import norm, title_match                           # noqa: E402

DATA = os.path.join(ROOT, "data")
TMP = os.path.join(ROOT, "tmp")
DB = os.path.join(DATA, "ledger.db")
PUB = os.path.join(DATA, "wechat_published.json")
MANIFEST = os.path.join(DATA, "publish_manifest.json")
PLAT = "wechat"
TAG = "｜11-30 补账：群发后 appmsgid=%s（原草稿 id=%s）"


# ------------------------------------------------------------------ 读
def load_rows():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(
            "select case_id,state,remote_id,draft_id,url,published_at,"
            "updated_at,title,note from platform_posts where platform=?",
            (PLAT,))]
    finally:
        conn.close()


def is_draft_mirror(rid):
    """`1000xxxxx` = 草稿/预览 id；`2247485xxx` = 群发后的真 id。"""
    rid = str(rid or "")
    return rid.startswith("1000")


def fetch_remote():
    """线上已发表列表（只读 XHR）。返回 (list, err)。"""
    import wechat_publish as wp
    import wechat_sync as ws
    cdp = wp.CDP(wp.CDP_PORT)
    _tid, tok = wp._connect_mp(cdp)
    if not tok:
        return [], "拿不到 token：9222 的 mp.weixin.qq.com 没登录"
    items, ok = ws.fetch_published_remote(cdp, tok)
    if not ok:
        return [], "已发表列表读不到（登录态/接口），不猜"
    return items, ""


def page_title(url, wait=3.0):
    """真开一次公开页，返回 document.title（读者视角的独立回读）。"""
    from cdp_core import CDP
    c = CDP(9222)
    tid = c.new_target(url)["targetId"]
    try:
        if not c.connect_target(tid):
            return ""
        time.sleep(wait)
        return str(c.eval("document.title") or "")
    finally:
        try:
            c.close_target(tid)
        except Exception:                                            # noqa: BLE001
            pass


# ------------------------------------------------------------------ 判据
def plan(rows, remote, allow_prefix=False):
    """把需要回填的行和线上条目对上。纯函数，便于单测。"""
    taken = {}
    for r in rows:
        rid = str(r.get("remote_id") or "")
        if str(r.get("state")) == "published" and rid and not is_draft_mirror(rid):
            taken[rid] = r["case_id"]

    todo, hit, refuse = [], [], []
    for r in rows:
        if str(r.get("state")) != "published":
            continue
        rid = str(r.get("remote_id") or "")
        if rid and not is_draft_mirror(rid):
            continue                       # 已经是真 id，不在本次范围
        todo.append(r)
        title = r.get("title") or ""
        cand = [x for x in remote if title_match(x.get("title"), title)]
        how = "exact"
        if not cand and allow_prefix:
            cand = [x for x in remote
                    if norm(x.get("title")) and norm(title).startswith(norm(x.get("title")))]
            how = "prefix"
        # 同一 appmsg_id 只留一条（多图文头条/次条会重复展开）
        seen, uniq = set(), []
        for x in cand:
            k = str(x.get("appmsg_id") or "")
            if k and k not in seen:
                seen.add(k)
                uniq.append(x)
        cand = uniq
        if len(cand) != 1:
            refuse.append((r["case_id"], "候选 %d 个" % len(cand), title))
            continue
        x = cand[0]
        aid = str(x.get("appmsg_id") or "")
        if not aid:
            refuse.append((r["case_id"], "线上条目没 appmsg_id", title))
            continue
        if aid in taken:
            refuse.append((r["case_id"], "id %s 已被 %s 占用" % (aid, taken[aid]), title))
            continue
        if x.get("is_deleted"):
            refuse.append((r["case_id"], "线上标记已删除", title))
            continue
        taken[aid] = r["case_id"]
        hit.append({"row": r, "appmsg_id": aid, "how": how,
                    "remote_title": x.get("title") or "",
                    "url": x.get("content_url") or ""})
    return todo, hit, refuse


# ------------------------------------------------------------------ 写
def backup(paths):
    os.makedirs(TMP, exist_ok=True)
    out = []
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for p in paths:
        if not os.path.isfile(p):
            continue
        dst = os.path.join(TMP, "wxid_%s_%s" % (stamp, os.path.basename(p)))
        shutil.copy2(p, dst)
        out.append((dst, p))
    return out


def write_json_like(path, obj):
    """按磁盘现状（CRLF / indent=2 / 无尾换行）原子写，避免整本重排。"""
    _raw, _e, nl, indent = L._read_file(path)
    text = json.dumps(obj, ensure_ascii=False, indent=indent).replace("\n", nl)
    atomicio.write_text(path, text, newline="")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真写盘（默认干跑）")
    ap.add_argument("--allow-prefix", action="store_true",
                    help="允许「本地标题=远端标题+后缀」的唯一候选（后台改短标题情形）")
    ap.add_argument("--skip-browser", action="store_true",
                    help="跳过公开页渲染回读（只允许干跑用）")
    a = ap.parse_args()

    rows = load_rows()
    remote, err = fetch_remote()
    if err:
        print("✗ %s" % err)
        return 2
    print("db 公众号 %d 条 / 线上已发表 %d 条" % (len(rows), len(remote)))

    todo, hit, refuse = plan(rows, remote, a.allow_prefix)
    print("\n待回填 %d 条 → 命中 %d / 不敢认 %d"
          % (len(todo), len(hit), len(refuse)))
    for h in hit:
        r = h["row"]
        print("  %-22s %s → %-12s [%s] %s"
              % (r["case_id"][:22], r["remote_id"], h["appmsg_id"], h["how"],
                 (h["remote_title"] or "")[:30]))
    for cid, why, t in refuse:
        print("  %-22s 跳过：%s | %s" % (cid[:22], why, (t or "")[:30]))
    if not hit:
        print("\n没有可回填的条目")
        return 0

    # ---- 第二条独立通道：公开页渲染回读 ----
    if not a.skip_browser:
        print("\n公开页回读（CDP 真开页面）：")
        bad = []
        for h in hit:
            if not h["url"]:
                bad.append((h["row"]["case_id"], "线上没 content_url"))
                continue
            t = page_title(h["url"])
            ok = bool(t) and norm(t) == norm(h["remote_title"])
            print("  %-22s %s  %s" % (h["row"]["case_id"][:22],
                                     "OK " if ok else "MISMATCH", (t or "(空)")[:34]))
            if not ok:
                bad.append((h["row"]["case_id"], "公开页标题=%r" % t))
        if bad:
            for cid, why in bad:
                print("  ⛔ %s %s" % (cid, why))
            print("\n✗ 公开页回读未全过 ⇒ 不写盘")
            return 2

    if not a.apply:
        print("\n[干跑] 加 --apply 才写盘")
        return 0

    backups = backup([PUB, DB, MANIFEST])
    print("\n备份：%s" % ", ".join(os.path.basename(b[0]) for b in backups))

    now = time.strftime("%Y-%m-%d %H:%M")
    pub = json.loads(open(PUB, encoding="utf-8").read())
    conn = sqlite3.connect(DB)
    try:
        # 1) 公众号 JSON 台账
        for h in hit:
            cid = h["row"]["case_id"]
            rec = dict(pub.get(cid) or {})
            if not rec:
                print("⛔ %s 在 wechat_published.json 里没有记录，停止" % cid)
                return 2
            old = str(h["row"]["remote_id"] or "")
            rec["status"] = "published"
            rec["appmsgid"] = rec.get("appmsgid") or old
            rec["published_appmsgid"] = h["appmsg_id"]
            if h["url"]:
                rec["url"] = h["url"]
            rec["verified_at"] = now
            rec["note"] = (rec.get("note") or "") + (TAG % (h["appmsg_id"], old))
            pub[cid] = rec
        write_json_like(PUB, pub)

        # 2) db：单行 UPDATE，published_at / updated_at 一律不动
        for h in hit:
            cid, r = h["row"]["case_id"], h["row"]
            old = str(r["remote_id"] or "")
            draft_id = str(r["draft_id"] or "") or old
            note = (r.get("note") or "")
            note = note + ("｜11-30 补账：remote_id 由草稿镜像 %s 改为线上 %s"
                           % (old, h["appmsg_id"]))
            conn.execute(
                "update platform_posts set remote_id=?, draft_id=?, url=?, note=? "
                "where case_id=? and platform=?",
                (h["appmsg_id"], draft_id, h["url"] or (r.get("url") or ""),
                 note, cid, PLAT))
        conn.commit()

        # 3) manifest：单次 load → 批量改 → 单次 save（格式口径统一）
        from multiplatform.state import load_manifest_json, save_manifest_obj
        mf = load_manifest_json(MANIFEST)
        n_err, n_id = 0, 0
        for cid, plats in mf.items():
            w = (plats or {}).get(PLAT)
            if not isinstance(w, dict):
                continue
            if str(w.get("error") or "").strip() == "file=":
                w.pop("error", None)
                n_err += 1
        for h in hit:
            cid, r = h["row"]["case_id"], h["row"]
            node = (mf.get(cid) or {}).get(PLAT)
            if not isinstance(node, dict):
                print("⚠ %s 在 manifest 里没有 wechat 条目，跳过" % cid)
                continue
            old = str(r["remote_id"] or "")
            node["remote_id"] = h["appmsg_id"]
            node["draft_id"] = str(node.get("draft_id") or "") or old
            if h["url"]:
                node["url"] = h["url"]
            if str(node.get("error") or "").strip() == "file=":
                node.pop("error", None)
            n_id += 1
        save_manifest_obj(mf, MANIFEST)
        print("manifest：改 %d 条 remote_id / 清 %d 处 file= 垃圾" % (n_id, n_err))
    finally:
        conn.close()

    # ---- 写后回读（三条通道各自独立查）----
    print("\n写后回读：")
    fail = 0
    pub2 = json.loads(open(PUB, encoding="utf-8").read())
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    mf2 = json.loads(open(MANIFEST, encoding="utf-8").read())
    try:
        for h in hit:
            cid = h["row"]["case_id"]
            j = (pub2.get(cid) or {})
            d = dict(conn.execute(
                "select remote_id,draft_id,url,published_at,updated_at "
                "from platform_posts where case_id=? and platform=?",
                (cid, PLAT)).fetchone() or {})
            m = ((mf2.get(cid) or {}).get(PLAT) or {})
            ok = (str(j.get("published_appmsgid")) == h["appmsg_id"]
                  and str(d.get("remote_id")) == h["appmsg_id"]
                  and str(m.get("remote_id")) == h["appmsg_id"]
                  and (d.get("published_at") or "") == (h["row"]["published_at"] or "")
                  and (d.get("updated_at") or "") == (h["row"]["updated_at"] or ""))
            if not ok:
                fail += 1
                print("  ✗ %-22s json=%s db=%s mf=%s pub_at=%s/%s"
                      % (cid[:22], j.get("published_appmsgid"), d.get("remote_id"),
                         m.get("remote_id"), d.get("published_at"),
                         h["row"]["published_at"]))
    finally:
        conn.close()
    print("  %s" % ("全部对上 %d 条" % len(hit) if not fail else "失败 %d 条" % fail))
    return 0 if not fail else 1


if __name__ == "__main__":
    sys.exit(main())
