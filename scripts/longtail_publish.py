#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长尾三平台统一发布薄封装（阶段 B，2026-12-25）。

依据 `docs/LONGTAIL_EXPANSION_PLAN.md` §3：`publish_one.build_cmd()` 对
`oschina` / `segmentfault` / `51cto` 统一指向本脚本，完成
「发前闸 → 9333 已验证 CDP 流程 → 双回读 → 台账落账」。

纪律（缺一不可）：
  * 9333 登录态（chrome-oschina-profile）三家共用，由 `publish_parallel`
    的同一条 lane 串行调度，本脚本不另起浏览器。
  * 发前闸锁死厚度/来源元叙述/标题/平台规范，薄稿与来源行不得落地。
  * 红线 #14：真发必须显式 `--yes`；缺省只打印计划（或 `--dry`）。
  * 红线 #18：发布成功 = 已发表列表按标题命中 + 匿名公开页正文回读，缺一不可；
    没过双回读一律记 `auditing`，**绝不写 `published_at`**。
  * 红线 #36：稳定语义名，不留日期文件。
"""
import argparse
import gzip
import json
import os
import re
import subprocess
import sys
import urllib.request

from _bootstrap import DATA, ROOT, SCRIPTS  # noqa: E402

import db                    # noqa: E402
import gen_platform_md as GM # noqa: E402
import meta_scrub as MS      # noqa: E402
import platform_style as PS  # noqa: E402
import publish_guard as G    # noqa: E402
import publish_slot as SLOT  # noqa: E402

PLATFORMS = ("oschina", "segmentfault", "51cto")
PORT = 9333
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

# 对应阶段 A 已实测的 CDP 发布脚本（稳定语义名）；三家共用 9333 profile。
PUBLISHER = {
    "oschina": os.path.join(SCRIPTS, "_oneoff", "oschina_apply_rules.py"),
    "segmentfault": os.path.join(SCRIPTS, "_oneoff", "segmentfault_cdp_publish.py"),
    "51cto": os.path.join(SCRIPTS, "_oneoff", "cto_cdp_draft.py"),
}


def split_pack(path):
    """读本地 md → (title, body)。body 剥前导标题行与体检注释，不改写文件。"""
    with open(path, encoding="utf-8") as f:
        raw = f.read()
    title = ""
    lines = raw.splitlines()
    while lines and (not lines[0].strip() or lines[0].lstrip().startswith("<!--")):
        lines.pop(0)
    if lines and lines[0].startswith("# "):
        title = lines[0][2:].strip()
        lines = lines[1:]
    return title, "\n".join(lines).strip()


def preflight(platform, title, body, raw=""):
    """发前硬闸：返回 (ok, detail)。只读，不写盘。"""
    if platform not in PLATFORMS:
        return False, "未知长尾平台：%s" % platform
    if not title:
        return False, "稿件缺 `# 标题`"
    text = raw or ("# %s\n\n%s\n" % (title, body))
    if GM.body_char_count(text) < 2000:
        return False, "正文净字 %d < 2000（红线 #34：薄稿不直接发）" % GM.body_char_count(text)
    hits = MS.scan(text)
    if hits:
        return False, "命中来源元叙述 %d 处（红线 #35：碰见就改掉）" % len(hits)
    block = [f for f in G.scan_title(platform, title) if f["level"] == "block"]
    if block:
        return False, "标题闸拦：%s" % "；".join(f["rule"] for f in block)
    block = [f for f in G.scan_content(platform, text) if f["level"] == "block"]
    if block:
        return False, "正文闸拦：%s" % "；".join(f["rule"] for f in block)
    norm = PS.normalize_markdown(platform, text)
    if platform == "oschina":
        issues = PS.oschina_rules_issues(title, norm)
        if issues:
            return False, "开源中国发稿规范：%s" % "；".join(issues)
    return True, "净字 %d / 无元叙述 / 标题与正文闸干净" % GM.body_char_count(text)


def port_alive(port=PORT):
    try:
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with op.open("http://127.0.0.1:%d/json/version" % port, timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def _post_row(case, platform):
    conn = db.get_conn()
    try:
        row = conn.execute(
            "SELECT draft_id, remote_id, url, state, note FROM platform_posts "
            "WHERE case_id=? AND platform=?", (case, platform)).fetchone()
        return dict(row) if row else {}
    finally:
        db.close_conn()


def _fetch_public(url):
    """匿名 GET 公开页（绕开本机代理，返回 html；失败返回空串）。"""
    if not url or not url.startswith("http"):
        return ""
    try:
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with op.open(req, timeout=20) as r:
            raw = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return raw.decode("utf-8", "replace")
    except Exception:
        return ""


def body_probe(body):
    """取正文首段前 24 个实字作「公开页正文命中」探针，防 SPA 壳页假绿。"""
    for line in (body or "").splitlines():
        s = line.strip()
        if not s or s.startswith(("#", ">", "!", "---", "```", "<!--")):
            continue
        s = re.sub(r"[*`\[\]()]", "", re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s))
        s = re.sub(r"\s+", "", s)
        return s[:24]
    return ""


def readback(platform, case, title, url="", probe=""):
    """红线 #18 双回读：匿名公开页标题命中 + 正文探针命中 + 无驳回/审核横幅。

    **51CTO 例外（2027-01-02）**：匿名公开页被 EdgeOne JS 挑战挡住，改用
    `cto_http_read` 的创作中心纯 HTTP 读（标题唯一命中 + 待审核=0/未通过=0
    + type/is_hide 辅助判态），不占 9333 tab、不进串行 lane。未过一律
    `auditing`（async_settle=True），不写 published_at，由下一轮
    `audit_pending_recheck` 批量补回读推进。

    返回 {ok, state, detail, url, remote_id}。未过一律 `auditing`，不写 published。
    """
    row = _post_row(case, platform)
    if platform == "51cto":
        import cto_http_read as C
        j = C.judge(title)
        return {"ok": j["ok"], "state": j["state"],
                "url": j.get("url") or row.get("url") or url or "",
                "remote_id": j.get("remote_id") or row.get("remote_id") or "",
                "detail": j["detail"],
                "async_settle": j["state"] == "auditing",
                "manual": bool(j.get("manual"))}
    url = url or row.get("url") or ""
    html = _fetch_public(url)
    rid = row.get("remote_id") or ""
    m = re.search(r"/(\d{6,})(?:\?|$)", url or "")
    if m:
        rid = rid or m.group(1)
    if not html:
        return {"ok": False, "state": "auditing", "url": url, "remote_id": rid,
                "detail": "匿名公开页拿不到正文（可能是 SPA 壳/WAF/审核态）⇒ 不记 published"}
    bad = [k for k in ("未通过", "审核中", "人工复审", "违规或敏感信息")
           if k in html]
    if bad:
        return {"ok": False, "state": "auditing", "url": url, "remote_id": rid,
                "detail": "匿名页命中驳回/审核标记 %s ⇒ 不记 published" % bad}
    plain = re.sub(r"\s+", "", re.sub(r"<[^>]+>", "", html))
    t12 = re.sub(r"\s+", "", title)[:12]
    if t12 not in plain:
        return {"ok": False, "state": "auditing", "url": url, "remote_id": rid,
                "detail": "匿名页标题未命中 ⇒ 不记 published"}
    if len(plain) < 300 or (probe and probe[:12] not in plain):
        return {"ok": False, "state": "auditing", "url": url, "remote_id": rid,
                "detail": "匿名页正文探针未命中或仅 %d 字（疑似壳页）⇒ 不记 published"
                          % len(plain)}
    return {"ok": True, "state": "published", "url": url, "remote_id": rid,
            "detail": "匿名公开页标题命中、可读正文 %d 字、无驳回横幅" % len(plain)}


def _publisher_cmd(platform, pack, aid=""):
    rs = SLOT.retired_reason(platform)
    if rs:
        raise SystemExit("⛔ %s 已永久停发（%s）⇒ 不调用发布脚本" % (platform, rs))
    script = PUBLISHER[platform]
    if not os.path.isfile(script):
        raise SystemExit("缺 %s 的已验证 CDP 发布脚本：%s" % (platform, script))
    cmd = [sys.executable, "-X", "utf8", script, "--file", pack]
    if platform == "oschina":
        if not aid:
            raise SystemExit("开源中国需要已有草稿/文章 id（--aid）："
                             "先在 9333 建草稿并回读草稿 id，再原地重发，别盲建第二篇")
        cmd += ["--aid", str(aid)]
    cmd.append("--publish")
    return cmd


def main(argv=None):
    ap = argparse.ArgumentParser(description="长尾三平台统一发布薄封装（9333）")
    ap.add_argument("--case", required=True)
    ap.add_argument("--platform", required=True, choices=PLATFORMS)
    ap.add_argument("--file", required=True, help="本地 md 稿路径")
    ap.add_argument("--yes", action="store_true", help="红线 #14：真发必须显式给")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--url", default="", help="发布后的公开页 URL（用于双回读）")
    args = ap.parse_args(argv)

    rs = SLOT.retired_reason(args.platform)
    if rs:
        raise SystemExit("⛔ %s 已永久停发（%s）⇒ 不建稿、不发布" % (args.platform, rs))
    if not os.path.isfile(args.file):
        raise SystemExit("缺稿件：%s" % args.file)
    title, body = split_pack(args.file)
    with open(args.file, encoding="utf-8") as f:
        raw = f.read()
    ok, detail = preflight(args.platform, title, body, raw)
    print("[%s/%s] %s" % ("PASS" if ok else "BLOCK", args.platform, detail))
    if not ok:
        return 1
    print("标题：%s" % title)
    if args.dry:
        return 0
    if not args.yes:
        raise SystemExit("红线 #14：真发必须显式 --yes（未点发布，只做了发前闸）")
    if not port_alive():
        raise SystemExit("9333 调试浏览器未启动（登录态在 chrome-oschina-profile）："
                         "先起 9333 有头窗口并登录三家")
    row = _post_row(args.case, args.platform)
    aid = row.get("draft_id") or row.get("remote_id") or ""
    cmd = _publisher_cmd(args.platform, args.file, aid)
    print("执行：%s" % " ".join(cmd), flush=True)
    rc = subprocess.call(cmd)
    if rc != 0:
        print("发布脚本返回 %d ⇒ 不记 published" % rc)
        return rc
    v = readback(args.platform, args.case, title, args.url,
                 probe=body_probe(body))
    conn = db.get_conn()
    try:
        note = "longtail_publish: %s" % v["detail"]
        if v["ok"]:
            db.upsert_post(conn, args.case, args.platform, {
                "state": "published", "title": title,
                "remote_id": v["remote_id"], "url": v["url"],
                "published_at": db._now(), "note": note,
            })
        else:
            # 红线 #19：`published_at` 只属 published 行。upsert_post 会补
            # `published_at or now`，所以 auditing 分支必须显式写 NULL 清掉
            # （同样不能靠 upsert 的缺省行为，见红线 #23）。
            db.upsert_post(conn, args.case, args.platform, {
                "state": "auditing", "title": title,
                "remote_id": v["remote_id"], "url": v["url"],
                "published_at": None, "note": note,
            })
            conn.execute(
                "UPDATE platform_posts SET published_at=NULL "
                "WHERE case_id=? AND platform=? AND state='auditing'",
                (args.case, args.platform))
    finally:
        db.close_conn()
    print("回读：%s（%s）" % (v["state"], v["detail"]))
    if v.get("async_settle"):
        # 与 bilibili_publish / yun_finalize 同一退出码口径（publish_one.EXIT_AUDITING=8）：
        # 已提交待审，非失败、不阻塞、别重发；下一轮审核态复核补回读。
        print("⏳ 已提交待审核：不阻塞、别重发；下一轮 "
              "`audit_pending_recheck.py --apply` 自动补回读推进")
        return 8
    return 0 if v["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
