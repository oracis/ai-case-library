#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公众号孤儿补账统一入口：默认编排两个 one-off，另加只读发现模式。

背景
----
#252 补 4 条公众号线上孤儿时拆成两步：
  1. `_oneoff/backfill_wx_orphans_20261130.py`  补登主台账/db/manifest/standalone；
  2. `_oneoff/fix_wx_orphan_published_at_20261130.py`  把 published_at 校正为公开页真时点。
两步都默认干跑、`--apply` 才写盘、写前备份且幂等。本脚本只做编排，
避免以后「到底先跑哪个、要不要带 --apply」再想一遍。

发现模式（#254）
----------------
`--discover` 现场拉已发表列表，用 `wechat_sync.match_remote` 找 pub_orphan，
并按 `wechat_standalone.json` 的 id/标题旁证 + case 期望标题推测台账 key。
**只读：不写任何台账、不跑两个 one-off、不自动补账。** 候选经人工核对后，
再扩两个 one-off 的 ROWS / TIMES，然后跑 `--apply`。

⚠ 候选里的 `published_at` 故意不输出：standalone 记的是建稿/草稿流转时点，
不是公开页发表时间（#252 实测 Quake 差 2h34m）。补账时要逐条公开页回读。

用法::
    python scripts/wx_orphan_backfill.py            # 两步都干跑
    python scripts/wx_orphan_backfill.py --apply    # 两步依次写盘，再干跑复验
    python scripts/wx_orphan_backfill.py --apply --no-verify   # 不复验
    python scripts/wx_orphan_backfill.py --discover  # 只读发现新孤儿
    python scripts/wx_orphan_backfill.py --discover --json     # 机器可读候选

退出码：
  · 编排模式：任一步非 0 即原样透传并停下；全部成功 0。
  · 发现模式：0 无孤儿 / 1 发现新孤儿（需人工裁定后补账）/ 2 现场拉取或证据失败。
"""
import argparse
import importlib.util
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.join(ROOT, "scripts")
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import atomicio  # noqa: E402
import wechat_publish as wp  # noqa: E402
import wechat_sync as ws  # noqa: E402

STEPS = (
    os.path.join(HERE, "_oneoff", "backfill_wx_orphans_20261130.py"),
    os.path.join(HERE, "_oneoff", "fix_wx_orphan_published_at_20261130.py"),
)
STANDALONE = os.path.join(ROOT, "data", "wechat_standalone.json")

# standalone 里可能同时存草稿镜像和群发后的真 id；查旁证时都算，写补账行时
# 只取草稿镜像（见 draft_mirror）。
ID_FIELDS = ("published_appmsgid", "draft_appmsgid", "appmsgid", "remote_id")


def run_step(path, apply):
    """跑一个子步骤，输出直接透传；返回子进程退出码。"""
    cmd = [sys.executable, path]
    if apply:
        cmd.append("--apply")
    print("\n" + "=" * 72)
    print("[step] %s%s" % (os.path.relpath(path, ROOT), " --apply" if apply else ""))
    print("=" * 72)
    return subprocess.call(cmd, cwd=ROOT)


def live_published():
    """复用 #252 one-off 的现场拉取（去代理 + 9222 登录态），口径一致。只读。"""
    spec = importlib.util.spec_from_file_location("_wx_bf_oneoff", STEPS[0])
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.live_published()


def draft_mirror(rec):
    """从 standalone 记录里取草稿镜像 id，排除群发后的真 id。"""
    real = str(rec.get("published_appmsgid") or "")
    for f in ("appmsgid", "draft_appmsgid"):
        v = str(rec.get(f) or "")
        if v and v != real:
            return v
    return ""


def suggest_key(pid, title, standalone, cases_by_id, local, title_matcher=None):
    """推测孤儿对应的台账 key。返回 (key, evidence, draft_id, file)。

    key=None 表示旁证不足或歧义，必须人工裁定，绝不猜一个写进台账。
    优先级：standalone 真/草稿 id 唯一命中 > standalone 标题唯一命中 >
    case 期望标题唯一命中；任何一步多条命中都判歧义，不再往下退。
    """
    norm = ws.norm_title(title)

    by_id = []
    for key, rec in standalone.items():
        if not isinstance(rec, dict):
            continue
        for field in ID_FIELDS:
            if str(rec.get(field) or "") == pid:
                by_id.append((key, field, rec))
                break
    if len(by_id) == 1:
        key, field, rec = by_id[0]
        return (key, "standalone %s=%s" % (field, pid),
                draft_mirror(rec), rec.get("file"))
    if len(by_id) > 1:
        return (None, "歧义：standalone 多条挂同一 id（%s）"
                % "、".join(k for k, _f, _r in by_id), None, None)

    by_title = [k for k, r in standalone.items()
                if isinstance(r, dict) and ws.norm_title(r.get("title")) == norm]
    if len(by_title) == 1:
        key = by_title[0]
        rec = standalone[key]
        return (key, "standalone 标题唯一命中", draft_mirror(rec), rec.get("file"))
    if len(by_title) > 1:
        return (None, "歧义：standalone 多条同标题（%s）" % "、".join(by_title),
                None, None)

    by_case = []
    for cid, case in cases_by_id.items():
        try:
            want = title_matcher(cid, case) if title_matcher else None
        except Exception:
            want = None
        want = want or (local.get(cid) or {}).get("title")
        if ws.norm_title(want) == norm:
            by_case.append(cid)
    if len(by_case) == 1:
        cid = by_case[0]
        return (cid, "case 期望标题唯一命中",
                str((local.get(cid) or {}).get("appmsgid") or ""),
                (local.get(cid) or {}).get("file"))
    if len(by_case) > 1:
        return (None, "歧义：多个 case 期望标题相同（%s）" % "、".join(by_case),
                None, None)
    return (None, "无旁证，需人工裁定 key", None, None)


def discover_candidates(remote, local, standalone, cases_by_id, title_matcher=None):
    """纯函数：返回 (候选 list, title_dup set)。不联网、不写盘。"""
    matched = ws.match_remote({}, remote, local, cases_by_id,
                              title_matcher=title_matcher)
    by_id = {str(r.get("appmsg_id") or ""): r for r in (remote or [])}
    out = []
    for pid, title in matched["pub_orphan"]:
        rec = by_id.get(pid) or {}
        key, evidence, draft_id, file_ = suggest_key(
            pid, title, standalone, cases_by_id, local, title_matcher)
        out.append({
            "appmsg_id": pid,
            "title": title,
            "url": rec.get("content_url") or "",
            "publish_type": rec.get("publish_type"),
            "is_deleted": rec.get("is_deleted"),
            "batch_msgid": rec.get("batch_msgid"),
            "suggested_key": key,
            "status": "suggested" if key else "unresolved",
            "evidence": evidence,
            "draft_id": draft_id or "",
            "file": file_ or "",
        })
    return out, matched["title_dup"]


def title_matcher_for(local):
    """与日常对账同一套标题口径：优先 case 生成标题，异常退台账标题。"""
    def _match(cid, case):
        try:
            return wp.make_wechat_title(case)
        except Exception:
            return (local.get(cid) or {}).get("title")
    return _match


def run_discover(as_json=False, live=None, out=None):
    """只读发现。返回 0 无孤儿 / 1 有新孤儿 / 2 拉列表或证据失败。"""
    out = out or sys.stdout
    live = live or live_published
    try:
        remote = live()
    except Exception as exc:
        print("✗ 现场拉取失败：%s" % exc, file=out)
        return 2

    local = ws.load_local()
    standalone = atomicio.read_json(STANDALONE, {})
    cases = wp.load_cases()
    cases_by_id = {c["id"]: c for c in cases
                   if isinstance(c, dict) and c.get("id")}
    cands, dup = discover_candidates(
        remote, local, standalone, cases_by_id,
        title_matcher=title_matcher_for(local))

    if as_json:
        json.dump({"remote": len(remote), "local": len(local),
                   "title_dup": sorted(str(x) for x in dup),
                   "candidates": cands},
                  out, ensure_ascii=False, indent=2)
        out.write("\n")
    else:
        print("[discover] 现场已发表 %d 条，主台账 %d 条，孤儿 %d 条"
              % (len(remote), len(local), len(cands)), file=out)
        if dup:
            print("  ⚠ 本地标题撞车 %d 个：%s（认亲可能不可靠）"
                  % (len(dup), "、".join(sorted(str(x) for x in dup))), file=out)
        if cands:
            for i, c in enumerate(cands, 1):
                print("\n[%d] appmsg_id=%s  publish_type=%s  is_deleted=%s"
                      % (i, c["appmsg_id"], c["publish_type"], c["is_deleted"]),
                      file=out)
                print("    标题：%s" % c["title"], file=out)
                print("    URL：%s" % c["url"], file=out)
                print("    建议 key：%s（%s）"
                      % (c["suggested_key"] or "？", c["evidence"]), file=out)
                if c["draft_id"] or c["file"]:
                    print("    草稿镜像：%s  file：%s"
                          % (c["draft_id"] or "-", c["file"] or "-"), file=out)
                print("    ⚠ published_at 不要抄 standalone，须公开页回读", file=out)
            print("\n下一步：人工核对建议 key → 扩两个 one-off 的 ROWS / TIMES "
                  "→ python scripts/wx_orphan_backfill.py --apply", file=out)
            print("本入口只读，未写任何台账。", file=out)
        elif not dup:
            print("✓ 未发现新孤儿，无需扩 ROWS / TIMES。", file=out)

    if cands:
        return 1
    return 2 if dup else 0


def main():
    ap = argparse.ArgumentParser()
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--discover", action="store_true",
                       help="只读发现新孤儿（不写台账、不跑补账）")
    group.add_argument("--apply", action="store_true", help="两步都真写盘（缺省干跑）")
    ap.add_argument("--no-verify", action="store_true",
                    help="--apply 后不再干跑复验（默认复验一次，确认幂等）")
    ap.add_argument("--json", action="store_true",
                    help="配合 --discover 输出机器可读候选")
    args = ap.parse_args()

    if args.discover:
        return run_discover(as_json=args.json)

    for path in STEPS:
        if not os.path.isfile(path):
            print("✗ 子步骤不存在：%s" % path)
            return 2

    for path in STEPS:
        rc = run_step(path, args.apply)
        if rc:
            print("\n✗ 步骤失败（rc=%d），已停下，后续步骤未执行：%s"
                  % (rc, os.path.relpath(path, ROOT)))
            return rc

    if args.apply and not args.no_verify:
        print("\n" + "=" * 72)
        print("[verify] 再干跑两步，确认已补登且 0 变更")
        print("=" * 72)
        for path in STEPS:
            rc = run_step(path, False)
            if rc:
                print("\n✗ 复验失败（rc=%d）：%s"
                      % (rc, os.path.relpath(path, ROOT)))
                return rc

    print("\n✓ 公众号孤儿补账流程完成（%s）"
          % ("已写盘并复验" if args.apply and not args.no_verify
             else "已写盘" if args.apply else "干跑，未写盘"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
