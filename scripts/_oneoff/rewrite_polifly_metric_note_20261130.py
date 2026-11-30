#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按 S3 二次复核结论改写 polifly 的 metrics.metric_note（单条、单字段）。

背景见 tmp/s3_deep_audit_20261130.md「polifly 二次复核」：
页面展示的 Current MRR $326,619 与 2,890×$39=$112,710 差 2.9x，
与近 30 天收入 $72,286 差 4.5x，且平台挂牌倍数 2.3x 是按近 30 天
收入年化算的，并未采用该 MRR。展示口径改为近 30 天收入。

⚠ candidate_store.upsert_candidate() 是浅合并（dict.update）：
只传 {"metrics": {"metric_note": ...}} 会把整个 metrics 字典洗成单键。
本脚本先取完整条目深拷贝，只替换一个叶子字段，并在写前/写后断言
除该字段外逐字段全等。

用法：
    python scripts/_oneoff/rewrite_polifly_metric_note_20261130.py            # 干跑
    python scripts/_oneoff/rewrite_polifly_metric_note_20261130.py --apply    # 备份后写盘
    python scripts/_oneoff/rewrite_polifly_metric_note_20261130.py --verify-only <备份目录>
"""

import argparse
import copy
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import candidate_store as C  # noqa: E402

CID = "polifly"
PATH = os.path.join(ROOT, "data", "candidates.json")
BAK_NAME = "candidates_polifly_note_20261130.bak.json"

NEW_NOTE = (
    "展示口径：近 30 天收入 $72,286（2026-11-30 同步，TrustMRR 从 Whop API key 直读，"
    "非截图自报）；付费订阅 2,890 户，定价 $1 首周后 $39/月；累计收入 $244,849。"
    "⚠ 页面另展示 Current MRR $326,619：与 2,890×$39=$112,710 差 2.9x，"
    "与近 30 天收入差 4.5x，与 10 月完整月 $43,224 差 7.6x，"
    "甚至高于成立 7 个月的累计总收入（1.33x）。MRR 偏高的机制原文未说明，不推断成因；"
    "该数只作平台展示快照注记，不作为「当前稳定经常性收入」引用。"
    "⚠ 挂牌 $2,000,000、页面标注倍数 2.3x，精算 $2,000,000÷($72,286×12)=2.31x，"
    "即平台按近 30 天收入年化估值，并未采用该 MRR；要价不等于收入。"
    "⚠ 增长：近 30 天收入增速 +71.5%，MRR 增速 +413.8%，两者背离；"
    "讲增长用收入口径并注明时点。11 月至今 $71,629 为当前单月峰值（此前 10 月 $43,224），"
    "原文无「历史峰值 $43,224、留存 100%」的依据。"
)


def _load_one():
    hit = [c for c in C.load_candidates(PATH) if c.get("id") == CID]
    if len(hit) != 1:
        raise SystemExit("候选池中 %s 命中 %d 条，拒绝写盘" % (CID, len(hit)))
    return hit[0]


def _diff_paths(a, b, prefix=""):
    """列出两个 dict 的所有叶子差异路径。"""
    out = []
    for k in sorted(set(a) | set(b)):
        pa = "%s.%s" % (prefix, k) if prefix else k
        if k not in a or k not in b:
            out.append(pa)
        elif isinstance(a[k], dict) and isinstance(b[k], dict):
            out.extend(_diff_paths(a[k], b[k], pa))
        elif a[k] != b[k]:
            out.append(pa)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="备份后真写盘")
    ap.add_argument("--verify-only", metavar="BACKUP_DIR",
                    help="只读：比对备份与当前，除 metric_note 外须全等")
    args = ap.parse_args()

    if args.verify_only:
        baked = json.load(open(os.path.join(args.verify_only, BAK_NAME), encoding="utf-8"))
        # 备份是整本候选池（list），不是单条 dict；先按 id 取回目标条目
        old = ([c for c in baked if c.get("id") == CID] if isinstance(baked, list)
               else [baked])
        if len(old) != 1:
            raise SystemExit("备份中 %s 命中 %d 条，拒绝验证" % (CID, len(old)))
        old = old[0]
        now = _load_one()
        changed = _diff_paths(old, now)
        want = ["metrics.metric_note"]
        print("changed paths:", changed)
        if changed != want:
            raise SystemExit("FAIL：差异路径不是且仅是 metrics.metric_note")
        print("OK：除 metric_note 外逐字段全等；新 note 长度 %d"
              % len(now["metrics"]["metric_note"]))
        print("format:", C.check(PATH))
        return 0

    old = _load_one()
    new = copy.deepcopy(old)
    new.setdefault("metrics", {})["metric_note"] = NEW_NOTE
    changed = _diff_paths(old, new)
    if changed != ["metrics.metric_note"]:
        raise SystemExit("FAIL：改动超出 metric_note：%s" % changed)

    print("OLD:", old["metrics"]["metric_note"])
    print("NEW:", NEW_NOTE)
    print("changed paths:", changed)

    if not args.apply:
        print("[dry-run] 未写盘")
        return 0

    bak_dir = os.path.join(ROOT, "tmp")
    os.makedirs(bak_dir, exist_ok=True)
    bak = os.path.join(bak_dir, BAK_NAME)
    shutil.copy2(PATH, bak)
    print("backup:", bak)

    C.upsert_candidate(new, path=PATH)   # 深拷贝整条，浅合并安全
    after = _load_one()
    changed2 = _diff_paths(old, after)
    if changed2 != ["metrics.metric_note"]:
        raise SystemExit("FAIL：写盘后差异异常：%s（备份在 %s）" % (changed2, bak))
    if after["metrics"]["metric_note"] != NEW_NOTE:
        raise SystemExit("FAIL：note 未落盘")
    print("OK：写盘完成，仅 metrics.metric_note 变化")
    print("format:", C.check(PATH))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
