#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sync_longtail.py — 长尾平台草稿同步（CSDN 同步助手 MCP 封装）
================================================================

把 drafts/<src>/<case>.md 一键同步到腾讯云/阿里云等长尾平台草稿箱，
自动带上 MCP `sync_article` 支持的全部字段：

  · title / markdown   —— 草稿正文（剥「> 平台：」水印行）
  · cover              —— 自动找封面：out/toutiao/<case>/cover.png →
                          out/agnes/<case>.png → --cover 指定，转 data URI
  · category / tags    —— --category / --tags（默认 人工智能）
  · idempotencyKey     —— 自动生成 <case>-<date>-<序号>，写入台账防重发

⚠ MCP 覆盖不了的（要人工在编辑器补）：
  · 阿里云「摘要」——sync_article 无此字段；编辑器有「AI 生成摘要」按钮可一键
  · 「发布至社区」若 category 未被平台映射成功，发表前手动核对
  · upload_image_file 图床上传需要目标平台页面上下文（CSRF），故走 data URI 直嵌

依赖：`scripts/_probe_csdn_sync.py` 的 MCP 客户端类（stdio JSON-RPC）。
前置：浏览器开着、装了 CSDN 同步助手扩展且 MCP 开关打开、当前标签页是普通网页。

用法：
    python -X utf8 scripts/sync_longtail.py --case upvoty
    python -X utf8 scripts/sync_longtail.py --case upvoty --platforms aliyun tencentcloud
    python -X utf8 scripts/sync_longtail.py --case upvoty --cover out/agnes/x.png --category 人工智能
    python -X utf8 scripts/sync_longtail.py --task upvoty-2026-10-28-1   # 只查任务
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from cdp_core import close_tab  # noqa: E402  先关 tab 再关 WS 单一源
# _probe_csdn_sync 已被 check_tmp_leaks.py --archive 搬进 scripts/_oneoff/，
# 但本文件仍按顶层模块名导入 ⇒ 必须把该目录补进 sys.path，否则 ModuleNotFoundError。
sys.path.insert(0, os.path.join(ROOT, "scripts", "_oneoff"))

from _probe_csdn_sync import MCP          # noqa: E402
from csdn_publish import split_md         # noqa: E402
import platform_style as PS              # noqa: E402

LEDGER = os.path.join(ROOT, "data", "longtail_sync.json")
# 长尾池默认平台：两朵云（有 finalize 收尾）。思否 2026-12-28 起用户明确
# 永久停发（见 publish_slot.RETIRED_PLATFORMS），从默认池移除且显式指定也拒绝。
DEFAULT_PLATFORMS = ["aliyun", "tencentcloud"]
DEFAULT_TAGS = ["人工智能", "AI产品", "独立开发"]


def find_cover(case, explicit=None):
    """按优先级找封面文件，返回 (path, bytes) 或 (None, None)。"""
    cands = []
    if explicit:
        cands.append(explicit)
    cands += [
        os.path.join(ROOT, "out", "toutiao", case, "cover.png"),
        os.path.join(ROOT, "out", "agnes", "%s.png" % case),
    ]
    for p in cands:
        if p and os.path.exists(p):
            return p, open(p, "rb").read()
    return None, None


def oss_put_cover(case, cover_path, cover_bytes):
    """封面传 OSS（复用 deploy_oss 的零依赖客户端），返回公网 URL。

    cover 参数已被实测证明会被腾讯云适配器丢弃（2026-10-28，337075 弹窗空），
    所以改走「正文首图」注入——需要 http(s) 外链，data URI 可能被清洗。
    """
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import deploy_oss

    # 凭据：env → .env 文件 → HKCU 注册表（本机 Git Bash 不继承用户级 env 的坑）
    envs = {}
    env_file = os.path.join(ROOT, ".env")
    if os.path.exists(env_file):
        envs = deploy_oss.load_env_file(env_file)
    if not os.environ.get("OSS_BUCKET") and envs.get("OSS_BUCKET"):
        os.environ["OSS_BUCKET"] = envs["OSS_BUCKET"]
    if not os.environ.get("OSS_REGION") and envs.get("OSS_REGION"):
        os.environ["OSS_REGION"] = envs["OSS_REGION"]
    if not os.environ.get("ALIBABA_CLOUD_ACCESS_KEY_ID"):
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment")
            for name in ("ALIBABA_CLOUD_ACCESS_KEY_ID", "ALIBABA_CLOUD_ACCESS_KEY_SECRET"):
                try:
                    val, _ = winreg.QueryValueEx(k, name)
                    os.environ.setdefault(name, val)
                except OSError:
                    pass
        except OSError:
            pass
    ak, sk = deploy_oss.resolve_credentials()

    bucket = os.environ.get("OSS_BUCKET") or envs.get("OSS_BUCKET", "")
    region = os.environ.get("OSS_REGION") or envs.get("OSS_REGION", "")
    if not (ak and sk and bucket and region):
        raise SystemExit("OSS 凭据不全（ak=%s bucket=%s region=%s），无法托管封面"
                         % (bool(ak), bucket, region))

    ext = os.path.splitext(cover_path)[1] or ".png"
    key = "covers/%s%s" % (case, ext)
    oss = deploy_oss.OSS(ak, sk, region)
    st, _, _ = oss.request("PUT", bucket=bucket, key=key, body=cover_bytes,
                           headers={"Content-Type": "image/png" if ext == ".png" else "image/jpeg"})
    if st not in (200, 201):
        raise SystemExit("OSS 上传失败 HTTP %s" % st)
    base = ""
    try:
        with open(os.path.join(ROOT, "data", "site.json"), encoding="utf-8") as f:
            base = (json.load(f).get("url") or "").rstrip("/")
    except Exception:                                       # noqa: BLE001
        pass
    if base:
        url = "%s/%s" % (base, key)
    else:
        url = "https://%s.oss-%s.aliyuncs.com/%s" % (bucket, region, key)
    return url


def load_ledger():
    if os.path.exists(LEDGER):
        with open(LEDGER, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def remember(key, entry):
    ledger = load_ledger()
    ledger[key] = entry
    tmp = LEDGER + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        json.dump(ledger, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(tmp, LEDGER)


def next_key(case):
    """<case>-<date>-<序号>：台账里同日已有的序号 +1，保证幂等键全新。"""
    ledger = load_ledger()
    day = time.strftime("%Y-%m-%d")
    n = 1
    while "%s-%s-%d" % (case, day, n) in ledger:
        n += 1
    return "%s-%s-%d" % (case, day, n)


def read_draft(path):
    with open(path, "r", encoding="utf-8") as f:
        md = f.read()
    # 剥草稿管线元信息水印（平台名在长尾平台上是错的）
    md = "\n".join(ln for ln in md.split("\n") if not ln.startswith("> 平台："))
    return split_md(md)


def wait_ext(m, timeout_s=90):
    """扩展是 WS client，server 每次新起进程它要重连；轮询直到能用。

    list_platforms 的返回形状不稳定（有时是数组，有时包一层 dict / 双重编码），
    逐层解包直到拿到 list[dict]。"""
    deadline = time.time() + timeout_s
    last = ""
    while time.time() < deadline:
        try:
            r = m.tools_call("list_platforms", {"forceRefresh": True})
            data = r["content"][0]["text"]
            for _ in range(3):
                if isinstance(data, str):
                    data = json.loads(data)
            if isinstance(data, dict):
                for v in ("platforms", "data", "list", "result", "items"):
                    if isinstance(data.get(v), list):
                        data = data[v]
                        break
            if isinstance(data, list) and data and isinstance(data[0], dict):
                return data
            last = "形状异常: %s" % str(data)[:120]
        except Exception as e:
            last = str(e)[:120]
        time.sleep(8)
    raise SystemExit("扩展一直没连上（%s）。检查：扩展 MCP 开关开着、浏览器开着、"
                     "当前标签页是普通网页。" % last)


def poll_task(m, key, tries=10, gap=8):
    for i in range(tries):
        try:
            r = m.tools_call("get_sync_task", {"idempotencyKey": key})
            t = json.loads(r["content"][0]["text"])
        except Exception as e:
            print("  [poll %d] 异常: %s" % (i, str(e)[:100]))
            time.sleep(gap)
            continue
        st = t.get("status")
        print("  [poll %d] status=%s" % (i, st), flush=True)
        if st not in ("preparing", "running", "pending"):
            return t
        time.sleep(gap)
    return None


def _run_via_cdp(args, case, title, body, cover_url):
    """CDP 通道建稿（2026-10-30 新增，**不依赖 CSDN 同步助手扩展**）。

    为什么要有这条路：扩展 WS 会瞬时断开（整篇同步静默失败），且扩展里的
    阿里云登录态是易失的（要重扫码）。改走 9228 常驻 Chrome 后，登录态磁盘
    持久，两朵云实测都在线。详见 scripts/yun_draft_cdp.py 模块 docstring。

    台账格式与 MCP 通道一致（data/longtail_sync.json，indent=1 + 原行尾），
    两条路互相读得懂，收尾/发表命令（--finalize / --publish）完全通用。

    ⚠ CDP 通道只支持两朵云（aliyun / tencentcloud）；思否等长尾平台仍走扩展。
    """
    import yun_draft_cdp as C
    plats = [p for p in args.platforms
             if p in ("aliyun", "tencentcloud", "tencent")]
    skipped = [p for p in args.platforms if p not in plats]
    if skipped:
        print("⚠ CDP 通道不支持 %s（仍需扩展通道），本批只跑 %s"
              % (skipped, plats))
    if not plats:
        raise SystemExit("CDP 通道没有可用平台（支持 aliyun / tencentcloud）")
    abstract = args.abstract
    if not abstract:
        import yun_finalize as F
        abstract = F.first_paragraph(body)
    proc, cdp = C._connect()
    print("9228 CDP: %s" % ("已连上（复用常驻实例）" if proc is None else "新起"))
    results = {}
    try:
        for plat in plats:
            print("\n=== %s ===" % plat, flush=True)
            if plat == "aliyun":
                aid, err = C.create_aliyun(cdp, title, body, abstract)
                if aid:
                    url = "https://developer.aliyun.com/article/new?edit=%s#/" % aid
                    results[plat] = {"ok": True, "draftId": aid, "url": url}
                else:
                    results[plat] = {"ok": False, "err": err or "未知失败"}
            else:
                did, err = C.create_tencent(cdp, title, body, abstract)
                if did:
                    url = ("https://cloud.tencent.com/developer/article/"
                           "write-new?draftId=%s" % did)
                    results[plat] = {"ok": True, "draftId": did, "url": url}
                else:
                    results[plat] = {"ok": False, "err": err or "未知失败"}
    finally:
        try:
            try:
                close_tab(cdp)
            except Exception:                                  # noqa: BLE001  先关 tab 再关 WS；关 tab 失败不阻断 WS 关闭
                pass
            cdp.bws.close()
        except Exception:                                       # noqa: BLE001  关 WS 失败不阻断清理
            pass
    print("\n--- 结果 ---")
    for plat, info in results.items():
        print("  %-14s %s %s" % (plat, "✓" if info.get("ok") else "✗",
                                  info.get("draftId") or info.get("err")))
    key = next_key(case)
    remember(key, {"case": case, "title": title, "platforms": results,
                   "category": args.category, "cover": cover_url or "",
                   "via": "cdp-9228", "ts": time.strftime("%Y-%m-%d %H:%M:%S")})
    # 🚨 建完稿必须登记 tc_draft/al_draft（2026-11-04 补）：publish_one 的 remote 闸
    #   读的是 **SQLite platform_posts.draft_id**（不是 longtail_sync.json）。
    #   此前只写 longtail_sync.json ⇒ 草稿明明建好了，闸还报「台账没有远端草稿 id」，
    #   每次都得手工补一条 ledger_set 才能发。`ledger_set` 会顺带 `_db_sync`。
    import yun_finalize as F
    for plat, info in results.items():
        if not info.get("ok"):
            continue
        kv = {"title": title}
        if plat == "tencentcloud":
            kv.update(tc_draft=str(info["draftId"]), tc_state="draft",
                      tc_state_at=time.strftime("%Y-%m-%d %H:%M"))
        else:
            kv.update(al_draft=str(info["draftId"]), al_state="draft",
                      al_state_at=time.strftime("%Y-%m-%d %H:%M"))
        try:
            F.ledger_set(case, **kv)
            print("  ✓ 台账登记 %s 草稿 id=%s（db 已同步）" % (plat, info["draftId"]))
        except Exception as _e:                            # noqa: BLE001
            print("  ⚠ 台账登记失败（不影响草稿）：%s: %s" % (type(_e).__name__, _e))
    print("✓ 台账: %s ← %s" % (os.path.relpath(LEDGER, ROOT), key))
    print("  收尾/发表沿用: python scripts/sync_longtail.py --finalize --case %s "
          "--al-draft <aid> --tc-draft <did>" % case)


def remember_mcp_drafts(case, title, ok):
    """MCP 通道成功后同步登记 platform_posts（与 _run_via_cdp 同口径）。

    🚨 publish_one 的 remote 闸只读 SQLite，只写 longtail_sync.json 会被判
    「没建过」⇒ 重复建稿。state='draft' 时 upsert_post 自动不带 published_at，
    且状态只许前进、不会盖掉已 published 的行。
    """
    import db as DB
    hits = [(pid, info) for pid, info in (ok or {}).items() if info.get("ok")]
    if not hits:
        return 0
    conn = DB.get_conn()
    try:
        for pid, info in hits:
            DB.upsert_post(conn, case, pid, {
                "state": "draft", "draft_id": str(info.get("draftId") or ""),
                "title": title, "url": info.get("url") or "",
                "note": "via csdn-sync-mcp",
            })
            print("  ✓ 台账登记 %s 草稿 id=%s（db 已同步）" % (pid, info.get("draftId")))
    finally:
        DB.close_conn()
    return len(hits)


def main():
    ap = argparse.ArgumentParser(description="长尾平台草稿同步（自动带封面/分类/标签）")
    ap.add_argument("--case", help="案例 id（对应 drafts/wechat/<case>.md）")
    ap.add_argument("--file", help="或直接指定 markdown 文件")
    ap.add_argument("--platforms", nargs="+", default=DEFAULT_PLATFORMS)
    ap.add_argument("--via", choices=["mcp", "cdp"], default="mcp",
                    help="建稿通道：mcp=CSDN 同步助手扩展（旧，默认，依赖扩展"
                         "在线且各平台登录态没掉）；cdp=9228 常驻 Chrome"
                         "（不依赖扩展，登录态磁盘持久，推荐）")
    ap.add_argument("--tags", nargs="+", default=DEFAULT_TAGS)
    ap.add_argument("--category", default="人工智能")
    ap.add_argument("--cover", default="", help="封面文件路径（缺省自动找）")
    ap.add_argument("--cover-mode", default="body", choices=["body", "param", "both", "none"],
                    help="封面策略：body=OSS托管+正文首图注入（默认）；param=cover参数（腾讯云会丢弃）；both；none")
    ap.add_argument("--task", help="只查任务结果（传幂等键）")
    ap.add_argument("--finalize", action="store_true",
                    help="收尾模式：不同步新稿，对已同步草稿补摘要/封面"
                         "（腾讯云 UI 一键提取+正文图选封面；阿里云 putDraft 直写）")
    ap.add_argument("--tc-draft", default="", help="腾讯云 draftId")
    ap.add_argument("--al-draft", default="", help="阿里云 draftId(aid)")
    ap.add_argument("--abstract", default="", help="阿里云摘要（缺省取正文首段）")
    ap.add_argument("--cover-url", default="",
                    help="阿里云封面外链（缺省用 OSS 托管的 covers/<case>.png）")
    ap.add_argument("--community", default="",
                    help="阿里云发布子社区（finalize 阶段 UI 选中+台账留档）")
    ap.add_argument("--publish", action="store_true",
                    help="发表阿里云草稿。必须同时给 --i-said-publish i-said-publish")
    ap.add_argument("--i-said-publish", dest="i_said_publish", default="")
    ap.add_argument("--headed", action="store_true",
                    help="finalize/publish 用有头 Chrome（默认无头）")
    ap.add_argument("--captcha-wait", type=int, default=300,
                    help="publish 时弹滑块原地等人工拖的秒数（默认 300）")
    args = ap.parse_args()

    # ⛔ 永久停发平台（单一源 publish_slot.RETIRED_PLATFORMS）：显式传也拒绝建草稿
    import publish_slot as SLOT
    retired = [p for p in (args.platforms or []) if SLOT.retired_reason(p)]
    if retired:
        raise SystemExit("⛔ 已永久停发，拒绝同步建稿：%s（%s）" % (
            ", ".join(retired),
            "; ".join(SLOT.retired_reason(p) for p in retired)))

    if args.finalize:
        import yun_finalize as F
        cover_url = args.cover_url
        if al_draft := args.al_draft:
            if not cover_url:
                cp, cb = find_cover(args.case, "")
                if cb:
                    cover_url = oss_put_cover(args.case, cp, cb)
        F.run(case=args.case, file=args.file, tc_draft=args.tc_draft or None,
              al_draft=al_draft or None, abstract=args.abstract or None,
              cover_url=cover_url, community=args.community or None,
              headed=args.headed)
        return

    if args.publish:
        if args.i_said_publish != "i-said-publish":
            raise SystemExit("🚫 拒绝发表：--publish 必须与 --i-said-publish "
                             "i-said-publish 成对（用户明确说「发布」才允许）")
        if not args.al_draft:
            raise SystemExit("🚫 拒绝发表：--publish 需要 --al-draft")
        import yun_finalize as F
        proc, cdp = F._connect(args.headed)
        try:
            F.publish_aliyun(cdp, int(args.al_draft), args.community or None,
                         args.cover or "",
                         captcha_wait=getattr(args, "captcha_wait", 300))
        finally:
            try:
                try:
                    close_tab(cdp)
                except Exception:                                  # noqa: BLE001  先关 tab 再关 WS；关 tab 失败不阻断 WS 关闭
                    pass
                cdp.bws.close()
            except Exception:                                  # noqa: BLE001  关 WS 失败不阻断清理
                pass
        return

    if args.task:
        m = MCP()
        try:
            m.initialize()
            time.sleep(15)
            t = poll_task(m, args.task, tries=6)
            print(json.dumps(t, ensure_ascii=False, indent=1) if t else "任务仍在跑或查询失败")
        finally:
            m.close()
        return

    src = args.file or os.path.join(ROOT, "drafts", "wechat", "%s.md" % args.case)
    if not os.path.exists(src):
        raise SystemExit("草稿不存在: %s" % src)
    case = args.case or os.path.splitext(os.path.basename(src))[0]
    title, body = read_draft(src)
    # ext-ep-* 一律以标题表为准并去期号（2026-12-22 头条/阿里云事故）
    from ext_ep_title import title_for
    title = title_for(case, title)
    import re
    if re.search(r"[$¥€£]\s*\d|\d[\d,.]*\s*(?:美元|美金|美刀|元|万|亿|RMB|USD|MRR|ARR)",
                 title, re.I):
        print("⚠ 标题疑似含金额（「标题禁金额」铁律），请先核：%s" % title)

    cover_path, cover_bytes = find_cover(case, args.cover)
    cover_url = ""
    inject_body = args.cover_mode in ("body", "both")
    if cover_bytes and args.via == "cdp" and inject_body:
        # 🚨 2026-12-19 事故（阿里云 1802095 正文裂图）：CDP 通道（两朵云）下
        #   body 注入的是 OSS 外链 `https://case.ydtgo.top/covers/<case>.png`，
        #   阿里云服务端抓不到该外链，把它落成 `ucc.alicdn.com/notfound.png`
        #   占位 ⇒ 公开页第一屏「图片无法显示」。CDP 通道发表阶段本来就用
        #   `yun_finalize --cover` 单独传封面，不需要正文首图。
        print("⚠ CDP 通道不往正文注入外链封面（平台抓不到会落成 notfound.png 裂图），"
              "仅扩展同步注入；封面在发表阶段单独传")
        inject_body = False
    if cover_bytes:
        if args.cover_mode in ("body", "both", "param"):
            if args.cover_mode == "param":
                cover_url = "data:image/png;base64," + base64.b64encode(cover_bytes).decode()
            else:
                cover_url = oss_put_cover(case, cover_path, cover_bytes)
                print("封面已托管: %s" % cover_url)
        if inject_body:
            # 正文首图注入：腾讯云发布弹窗「正文图」区会自动抓正文内图片，
            # 添加封面可直接选它（2026-10-28 实测 cover 参数会被腾讯云适配器丢弃）
            body = "![](%s)\n\n%s" % (cover_url, body)
            print("已注入正文首图（cover-mode=%s）" % args.cover_mode)
    else:
        print("⚠ 没找到封面（out/toutiao/%s/cover.png 或 out/agnes/%s.png），"
              "不带封面同步（发表前可在编辑器补）" % (case, case))

    # ── CDP 通道（2026-10-30 新增）：不依赖 CSDN 扩展 ────────────────
    if args.via == "cdp":
        return _run_via_cdp(args, case, title, body, cover_url)

    key = next_key(case)
    print("幂等键: %s" % key)

    m = MCP()
    try:
        m.initialize()
        platforms = wait_ext(m)
        authed = {p["id"] for p in platforms if p.get("authenticated")}
        missing = [x for x in args.platforms if x not in authed]
        if missing:
            # 软降级：缺登录的平台踢出本批并记进台账 note（思否等长尾平台
            # 登录时效各不相同，不该拖死整批）。全都没登录才硬退。
            if len(missing) == len(args.platforms):
                raise SystemExit("请求的平台全部未登录: %s（先登录再跑）" % missing)
            print("⚠ 平台未登录，本批跳过: %s（补登录后下批自动带上）" % missing)
        args.platforms = [x for x in args.platforms if x in authed]
        print("平台登录态 OK:", args.platforms)

        # 技术社区走 Markdown 原生渲染（实测开源中国/思否无裸反引号与可见注释）；
        # 落盘前过 platform_style 单一源做确定性式样规范化（剥 h1/体检注释/围栏补语言）。
        if args.platforms and all(PS.profile(p)["mode"] == "markdown"
                                  for p in args.platforms):
            body = PS.normalize_markdown(args.platforms[0], body)
        payload = {
            "idempotencyKey": key,
            "platforms": args.platforms,
            "title": title,
            "markdown": body,
            "tags": args.tags,
        }
        if args.category:
            payload["category"] = args.category
        if cover_url and args.cover_mode in ("param", "both"):
            # 实测腾讯云会丢弃 cover 参数；阿里云未验证——默认不传，走正文首图
            payload["cover"] = cover_url

        m.tools_call("sync_article", payload)
        print("已提交，轮询任务…", flush=True)
        time.sleep(12)
        t = poll_task(m, key)
    finally:
        try:
            m.close()
        except Exception:
            pass

    ok = {}
    if t:
        for r in t.get("results") or []:
            ok[r["platform"]] = {"ok": r.get("success"), "draftId": r.get("draftId"),
                                 "url": r.get("articleUrl")}
        remember(key, {
            "case": case, "title": title, "platforms": ok,
            "category": args.category, "cover": cover_path or "",
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        })
        print("✓ 台账: %s ← %s" % (os.path.relpath(LEDGER, ROOT), key))
    else:
        # 任务没结束也先落账（响应丢失可 --task 复查，禁止换键重发）
        remember(key, {"case": case, "title": title, "platforms": "(未完成,用--task复查)",
                       "category": args.category, "cover": cover_path or "",
                       "ts": time.strftime("%Y-%m-%d %H:%M:%S")})
        print("任务未在超时内完成：稍后 python scripts/sync_longtail.py --task %s 复查"
              % key)

    for pid, info in ok.items():
        mark = "✓" if info.get("ok") else "✗"
        print("%s %s draftId=%s %s" % (mark, pid, info.get("draftId"), info.get("url", "")))
    remember_mcp_drafts(case, title, ok)
    print("\n⚠ 人工收尾（MCP 不支持的字段）→ 用 --finalize 自动补：")
    print("  python scripts/sync_longtail.py --finalize --case %s "
          "--tc-draft <id> --al-draft <aid> [--community 云原生]" % case)
    print("  · 腾讯云：封面（正文图选）+ 摘要（一键提取）全自动")
    print("  · 阿里云：摘要 + coverUrl 直写；社区 UI 选中 + 台账留档")
    print("  · 发表（用户明确说「发布」才执行）：--publish --al-draft <aid> "
          "--i-said-publish i-said-publish")


if __name__ == "__main__":
    main()
