#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公众号孤儿补账统一入口：按顺序跑两个 one-off，默认干跑。

背景
----
#252 补 4 条公众号线上孤儿时拆成两步：
  1. `_oneoff/backfill_wx_orphans_20261130.py`  补登主台账/db/manifest/standalone；
  2. `_oneoff/fix_wx_orphan_published_at_20261130.py`  把 published_at 校正为公开页真时点。
两步都默认干跑、`--apply` 才写盘、写前备份且幂等。本脚本只做编排，
避免以后「到底先跑哪个、要不要带 --apply」再想一遍。

⚠ 名单仍写死在两个 one-off 里（ROWS / TIMES）。出现新的孤儿时先扩充那两张表，
再跑本入口；本脚本不负责自动发现新孤儿（发现由 `wechat_sync.match_remote` 做）。

用法::
    python scripts/wx_orphan_backfill.py            # 两步都干跑
    python scripts/wx_orphan_backfill.py --apply    # 两步依次写盘，再干跑复验
    python scripts/wx_orphan_backfill.py --apply --no-verify   # 不复查（省两次拉取）

退出码：任一步非 0 即原样透传并停下；全部成功 0。
"""
import argparse
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.join(ROOT, "scripts")

STEPS = (
    os.path.join(HERE, "_oneoff", "backfill_wx_orphans_20261130.py"),
    os.path.join(HERE, "_oneoff", "fix_wx_orphan_published_at_20261130.py"),
)


def run_step(path, apply):
    """跑一个子步骤，输出直接透传；返回子进程退出码。"""
    cmd = [sys.executable, path]
    if apply:
        cmd.append("--apply")
    print("\n" + "=" * 72)
    print("[step] %s%s" % (os.path.relpath(path, ROOT), " --apply" if apply else ""))
    print("=" * 72)
    return subprocess.call(cmd, cwd=ROOT)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="两步都真写盘（缺省干跑）")
    ap.add_argument("--no-verify", action="store_true",
                    help="--apply 后不再干跑复验（默认复验一次，确认幂等）")
    args = ap.parse_args()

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
