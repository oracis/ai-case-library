#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用自签 cookie 跑 ai_verify 的核验流水线（免明文密码）。

为什么需要这个文件
------------------
`ai_verify.py --password` 只认明文密码。而唯一能拿明文密码的办法是
`auth.py --reset`，那会换掉 secret ⇒ 浏览器里已登录的后台会话当场失效
（记忆里的铁律：别擅自改后台口令）。

`auth.py` 的 secret 就在 data/admin.json 里，`make_token()` 是纯函数，
所以可以自己铸一个合法 token 传给 `Admin(base, cookie=...)` ——
身份合法、别人的登录态一条都不受影响。

用法
----
    python scripts/verify_cookie.py --id draftly
    python scripts/verify_cookie.py --id draftly --id harperai --publish
    python scripts/verify_cookie.py --all

⚠ 代理：连 127.0.0.1 必须绕开系统代理，否则 502（见 no_proxy 处理）。
   外网检索仍走代理，所以只把本地地址加进 no_proxy，不要整体清空。
"""

import argparse
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import auth  # noqa: E402
import ai_verify as AV  # noqa: E402

ADMIN_BASE = os.environ.get("CASE_LIB_ADMIN_BASE", "http://127.0.0.1:5053")


def _no_proxy_env():
    """只把本地地址排除出代理，其他（外网检索）照旧走代理。"""
    local = "127.0.0.1,localhost,::1"
    os.environ["no_proxy"] = local
    os.environ["NO_PROXY"] = local


def make_admin():
    """铸一个合法 cookie，不碰明文密码。"""
    cfg = auth.load_admin()
    if not cfg or not cfg.get("secret"):
        raise SystemExit("[!] data/admin.json 没有 secret，先跑 scripts/auth.py --reset")
    token = auth.make_token(cfg["secret"])
    return AV.Admin(ADMIN_BASE, cookie=auth.cookie_header(token))


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="用自签 cookie 跑 AI 核验（不动后台口令）")
    ap.add_argument("--id", action="append", default=[])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--include-small", action="store_true")
    ap.add_argument("--publish", action="store_true")
    ap.add_argument("--min-score", type=int, default=0)
    ap.add_argument("--ai-base", default=None,
                    help="覆盖 LLM 端点（默认走 ai_verify 的配置链）")
    ap.add_argument("--ai-model", default=None, help="覆盖模型名")
    ap.add_argument("--ai-key", default=None,
                    help="覆盖 API key（显式传空串 = 清空）")
    ap.add_argument("--workers", type=int, default=None,
                    help="并发条数（默认 CASE_LIB_INGEST_WORKERS 或 5；1=串行旧行为）")
    args = ap.parse_args()

    _no_proxy_env()
    # 不传就用 ai_verify import 时解析好的配置（环境变量 > secrets.json > GLM 默认）。
    # ⚠ 用 `is not None` 判「传过没有」：`--ai-key ""` 是显式清空（免 key 端点需要），
    #   真值判据会把它跳过 ⇒ 沿用旧 key ⇒ 打免 key 端点必 401。
    if any(v is not None for v in (args.ai_key, args.ai_base, args.ai_model)):
        AV.configure(api_key=args.ai_key, base=args.ai_base, model=args.ai_model)
    if not AV.ai_ready():
        raise SystemExit("[!] LLM 不可用：检查 CASE_LIB_AI_KEY / data/secrets.json 的 ai_key")

    cands = AV.load_json("candidates")
    index = AV.triage_index()
    selected = AV.pick_candidates(
        cands, limit=args.limit, ids=args.id or None,
        include_small=args.include_small, index=index)
    if args.all:
        selected = AV.pick_candidates(
            cands, limit=None, ids=None,
            include_small=args.include_small, index=index)
    if not selected:
        print("没有可处理的候选。")
        return 0

    admin = make_admin()
    workers = args.workers if args.workers is not None else AV._ingest_workers()
    workers = max(1, min(int(workers), 12))
    print("LLM：%s @ %s｜后台：%s（自签 cookie，未改口令）｜%s%s\n" % (
        AV.AI_MODEL, AV.AI_BASE, ADMIN_BASE,
        "核完直接发布" if args.publish else "只存草稿",
        ("｜并发 %d 条" % workers) if workers > 1 else ""))

    # 2026-12-19 提速（#351）：条级并发（workers=1 原串行）；逐条输出由 verify_many
    # 在每条完成后整段写出，不交错。异常/计数口径与原循环一致。
    results = AV.verify_many(selected, admin, publish=args.publish,
                             min_score=args.min_score, workers=workers)
    done = published = failed = 0
    for item in results:
        if item.get("error") is not None:
            failed += 1
            continue
        r = item.get("result") or {}
        done += 1
        if r.get("published"):
            published += 1
        elif not r.get("ok", True):
            failed += 1

    print("=" * 56)
    print("处理 %d 条｜已发布 %d 条｜未成 %d 条" % (done, published, failed))
    return 0


if __name__ == "__main__":
    sys.exit(main())