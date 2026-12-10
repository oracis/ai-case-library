# -*- coding: utf-8 -*-
"""公众号 VectoSolve 删了重建编排脚本（依 PLATFORM_NOTES 799-808 + CHANGELOG #126/#812）。

背景：线上正文含「数据时点」说明段，就地整体替换被服务端拒（preview ok:false），
只能删旧建新。阶段 1（删旧文）由用户在自己浏览器手工完成（脚本起的窗口扫码会话会丢），
本脚本负责 ① 删除回读探针 ② 建新草稿 ③ 发表 ④ 台账修正。

用法（各段独立，幂等可重入；窗口需 CHROME_HEADED + 9222 有 mp 登录页）：
  python scripts/_oneoff/rebuild_vectosolve_20261210.py --verify-delete   # 阶段1回读：is_deleted（删除不改列表总数）
  python scripts/_oneoff/rebuild_vectosolve_20261210.py --build-draft     # 阶段2：publish --file 建草稿
  python scripts/_oneoff/rebuild_vectosolve_20261210.py --send            # 阶段3：send --appmsgid（扫码）
  python scripts/_oneoff/rebuild_vectosolve_20261210.py --finalize        # 阶段4：台账修正
  python scripts/_oneoff/rebuild_vectosolve_20261210.py --verify-page     # 阶段5：公开页独立回读
  python scripts/_oneoff/rebuild_vectosolve_20261210.py --status          # 只读：全流程状态总览

⛔ 铁律：--build-draft 前必须 --verify-delete 通过（is_deleted=true 且总数 83），
   否则拒绝建草稿（避免新旧两篇并存）。每段的脚本自报都不算数，回读才认。
"""
import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import time

ROOT = "D:/ai-case-library"
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)

import wechat_publish as wp  # noqa: E402
import wechat_sync as ws  # noqa: E402

PY = r"C:/Python315/python.exe"
OLD_APPMSGID = "2247485097"
OLD_TITLE = "VectoSolve：位图一键转可编辑 SVG"
NEW_TITLE = "VectoSolve：把位图转成可编辑矢量图并导出工业格式的工具"
HTML = os.path.join(ROOT, "out", "articles", "vectosolve.html")
DIGEST_FILE = os.path.join(ROOT, "tmp", "vectosolve_digest_cn.txt")
SLUG = "vectosolve"
DB = os.path.join(ROOT, "data", "ledger.db")
PUB_JSON = os.path.join(ROOT, "data", "wechat_published.json")
STANDALONE_JSON = os.path.join(ROOT, "data", "wechat_standalone.json")


def run(cmd, timeout=400):
    """subprocess 跑命令，实时透传输出，返回 rc。"""
    print("\n$ %s" % " ".join(cmd), flush=True)
    env = dict(os.environ)
    env["NO_PROXY"] = "*"
    p = subprocess.run(cmd, cwd=ROOT, env=env, timeout=timeout)
    return p.returncode


def remote_rows():
    cdp = wp.CDP(9222)
    tid, tok = wp._connect_mp(cdp)
    if not tok:
        raise SystemExit("✗ NO_TOKEN：确认 9222 有 mp 登录页")
    rows, ok = ws.fetch_published_remote(cdp, tok)
    if not ok:
        raise SystemExit("✗ 已发表列表没读全，拒绝判断")
    return rows


def find_new_row(rows):
    """定位重建后的新文。平台发表时标题可能沿用旧标题（send 读台账标题），
    所以不能只按 NEW_TITLE 找；改为：标题含 VectoSolve + 非旧 id + 未删除，取最新一条。"""
    cands = [r for r in rows
             if "vectosolve" in str(r.get("title") or "").lower().replace("&nbsp;", " ")
             and str(r.get("appmsg_id")) != OLD_APPMSGID
             and not r.get("is_deleted")]
    return cands[0] if cands else None


def cmd_verify_delete():
    rows = remote_rows()
    total = len(rows)
    old = next((r for r in rows if str(r.get("appmsg_id")) == OLD_APPMSGID), None)
    # ⚠ 公众号删除不改变列表总数：已删除文章仍以「已删除」状态留在列表里
    #   （实测 total 84→84、is_deleted false→true）。判据只看 is_deleted，
    #   不能用 total==83 或「标题消失」（旧标题仍在，只是被标记已删除）。
    print("总数=%d（删除不改总数，仅标记 is_deleted）" % total)
    print("旧文命中=%s is_deleted=%s delete_time=%s"
          % (bool(old), (old or {}).get("is_deleted"), (old or {}).get("delete_time")))
    ok = (old is not None and bool(old.get("is_deleted")))
    print("\n判据：%s" % ("✓ 删除已生效，可进阶段2建草稿" if ok
                        else "✗ 删除未生效，停住不重建"))
    return 0 if ok else 3


def cmd_build_draft():
    # 幂等保护：先确认删除
    if cmd_verify_delete() != 0:
        raise SystemExit("✗ 删除未确认，拒绝建草稿")
    digest = open(DIGEST_FILE, encoding="utf-8").read().strip()
    assert len(digest) <= 120, "摘要超 120"
    cmd = [PY, "-X", "utf8", os.path.join(SCRIPTS, "wechat_publish.py"), "publish",
           "--file", HTML, "--title", NEW_TITLE, "--desc", digest,
           "--slug", SLUG]
    rc = run(cmd, timeout=400)
    if rc != 0:
        raise SystemExit("✗ publish 失败 rc=%d" % rc)
    # 独立回读：standalone 台账登记 + 标题逐字
    sa = json.load(open(STANDALONE_JSON, encoding="utf-8"))
    rec = sa.get(SLUG)
    print("\n[独立回读] standalone 记录=%s" % json.dumps(rec, ensure_ascii=False)[:300])
    if not rec or rec.get("title") != NEW_TITLE:
        raise SystemExit("✗ 草稿台账标题不符，停住")
    print("草稿 appmsgid=%s —— 下一步 --send（需管理员扫码）" % rec.get("appmsgid"))
    return 0


def cmd_send():
    sa = json.load(open(STANDALONE_JSON, encoding="utf-8"))
    rec = sa.get(SLUG) or {}
    aid = rec.get("appmsgid")
    if not aid or rec.get("status") == "published":
        raise SystemExit("✗ 无可用草稿或已发表（rec=%s）" % json.dumps(rec, ensure_ascii=False)[:200])
    cmd = [PY, "-X", "utf8", os.path.join(SCRIPTS, "wechat_publish.py"), "send",
           "--appmsgid", str(aid), "--timeout", "300"]
    rc = run(cmd, timeout=420)
    if rc != 0:
        raise SystemExit("✗ send 失败 rc=%d（先查列表别重发）" % rc)
    # 独立回读：已发表列表定位新文（标题可能沿用旧标题，按 VectoSolve + 非旧 id + 未删除找）
    rows = remote_rows()
    hit = find_new_row(rows)
    print("\n[独立回读] 新文命中=%s appmsgid=%s title=%s"
          % (bool(hit), (hit or {}).get("appmsg_id"), (hit or {}).get("title")))
    if not hit:
        raise SystemExit("✗ 已发表列表没找到新文，停住（可能仍在审/扫码没完成）")
    print("新 appmsgid=%s —— 下一步 --finalize" % hit.get("appmsg_id"))
    return 0


def cmd_finalize():
    """按 #812 范式修台账：db + wechat_published.json + standalone。"""
    import atomicio
    # 找新 appmsgid（远端按 VectoSolve + 非旧 id + 未删除）
    rows = remote_rows()
    hit = find_new_row(rows)
    if not hit:
        raise SystemExit("✗ 远端无新文命中，拒绝改台账")
    new_msgid = str(hit.get("appmsg_id"))
    actual_title = (hit.get("title") or "").replace("&nbsp;", " ")
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    sa = json.load(open(STANDALONE_JSON, encoding="utf-8"))
    draft_id = (sa.get(SLUG) or {}).get("appmsgid") or ""

    # 备份
    import shutil
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for p in (DB, PUB_JSON, STANDALONE_JSON):
        shutil.copy(p, os.path.join(ROOT, "tmp", os.path.basename(p) + ".bak-rebuild-" + stamp))

    # db：旧行标 deleted（若还在），新/复用行写 published
    con = sqlite3.connect(DB)
    old = con.execute("select id from platform_posts where case_id=? and platform='wechat' and remote_id=?",
                      (SLUG, OLD_APPMSGID)).fetchone()
    if old:
        con.execute("update platform_posts set state='deleted', note=? where id=?",
                    ("｜删了重建，旧 appmsgid=" + OLD_APPMSGID + "，新=" + new_msgid, old[0]))
    row = con.execute("select id from platform_posts where case_id=? and platform='wechat' and state='published'",
                      (SLUG,)).fetchone()
    if row:
        con.execute("update platform_posts set remote_id=?,title=?,published_at=?,updated_at=?,note=? where id=?",
                    (draft_id, actual_title, now, now,
                     "｜删了重建，新 appmsgid=" + new_msgid + "（发布模式不推送）", row[0]))
    else:
        con.execute("insert into platform_posts(case_id,platform,state,remote_id,title,draft_id,attempt,published_at,updated_at,note) "
                    "values(?,?,?,?,?,?,?,?,?,?)",
                    (SLUG, "wechat", "published", draft_id, actual_title, draft_id, 1, now, now,
                     "｜删了重建，新 appmsgid=" + new_msgid))
    con.commit()
    print("[db] 已修正")

    # wechat_published.json：单条改（字节级定点，避免整本重排）
    d = json.load(open(PUB_JSON, encoding="utf-8"))
    rec = d.get(SLUG) or {}
    rec.update({"title": actual_title, "published_at": now, "status": "published",
                "appmsgid": draft_id, "published_appmsgid": new_msgid,
                "superseded_appmsgid": OLD_APPMSGID,
                "note": "｜删了重建，新 appmsgid=" + new_msgid, "verified_at": now})
    d[SLUG] = rec
    atomicio.write_json(PUB_JSON, d)
    print("[json] wechat_published 已修正")

    # standalone：标 published
    srec = sa.get(SLUG) or {}
    srec["status"] = "published"
    srec["published_at"] = now
    srec["published_appmsgid"] = new_msgid
    sa[SLUG] = srec
    atomicio.write_json(STANDALONE_JSON, sa)
    print("[json] standalone 已标 published")
    print("\n✓ 台账修正完成。下一步 --verify-page 独立回读公开页。")
    return 0


def cmd_verify_page():
    rows = remote_rows()
    hit = find_new_row(rows)
    if not hit:
        raise SystemExit("✗ 远端无新文")
    url = hit.get("url") or hit.get("content_url") or ""
    actual_title = (hit.get("title") or "").replace("&nbsp;", " ")
    print("公开页 URL=%s 标题=%s" % (url, actual_title))
    # 用 verify_page.py 回读正文关键词（用正文里实际有的词）+ 确认说明段不在
    if url:
        cmd = [PY, "-X", "utf8", os.path.join(SCRIPTS, "verify_page.py"),
               "--url", url, "--title", actual_title,
               "--expect", "格式流水线,加工设备,订阅,付费,矢量图", "--chrome", "tc", "--show", "200"]
        run(cmd, timeout=180)
    print("\n[说明段检查] 公开页不应有「数据时点：以下数字」——见上面 verify_page 输出")
    return 0


def cmd_status():
    rows = remote_rows()
    total = len(rows)
    old = next((r for r in rows if str(r.get("appmsg_id")) == OLD_APPMSGID), None)
    new = find_new_row(rows)
    sa = json.load(open(STANDALONE_JSON, encoding="utf-8"))
    print("已发表总数=%d" % total)
    print("旧文 is_deleted=%s" % ((old or {}).get("is_deleted")))
    print("新文命中=%s appmsgid=%s" % (bool(new), (new or {}).get("appmsg_id")))
    print("standalone 记录=%s" % json.dumps(sa.get(SLUG), ensure_ascii=False)[:250])
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--verify-delete", action="store_true")
    ap.add_argument("--build-draft", action="store_true")
    ap.add_argument("--send", action="store_true")
    ap.add_argument("--finalize", action="store_true")
    ap.add_argument("--verify-page", action="store_true")
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args()
    acts = [k for k in ("verify_delete", "build_draft", "send", "finalize", "verify_page", "status")
            if getattr(a, k)]
    if not acts:
        raise SystemExit("需指定一个阶段参数")
    for act in acts:
        print("\n========== %s ==========" % act, flush=True)
        rc = {"verify_delete": cmd_verify_delete, "build_draft": cmd_build_draft,
              "send": cmd_send, "finalize": cmd_finalize,
              "verify_page": cmd_verify_page, "status": cmd_status}[act]()
        if rc != 0:
            return rc
    return 0


if __name__ == "__main__":
    sys.exit(main())
