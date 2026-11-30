#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 polifly 的 caliber/headline 与新版 metric_note 对齐（承接 #272）。

只改两条记录的目标叶子字段：
  data/candidates.json   polifly.metrics.caliber / .headline
  data/verifications.json polifly.caliber / .caliber_reason /
                          .corrections[0].truth / .note / .updated_at

🚨 两份文件换行不同：候选池 LF + 无尾换行（走 candidate_store）；
草稿 CRLF + 无尾换行（json.dumps(indent=2).replace('\\n','\\r\\n')，
写前先验证 round-trip 字节全等，不等就拒绝写盘）。

`caliber_consistent_ai=false` 刻意保留：它是「AI 判定 ≠ 人工裁定」的留痕，
人工改口径后仍必须是 false，不能改成 true。

用法：
    python scripts/_oneoff/align_polifly_caliber_headline_20261130.py
    python scripts/_oneoff/align_polifly_caliber_headline_20261130.py --apply
    python scripts/_oneoff/align_polifly_caliber_headline_20261130.py --verify-only BACKUP_DIR
"""

import argparse
import copy
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import atomicio  # noqa: E402
import candidate_store as C  # noqa: E402

CID = "polifly"
CAND_PATH = os.path.join(ROOT, "data", "candidates.json")
VER_PATH = os.path.join(ROOT, "data", "verifications.json")
CAND_BAK = "candidates_polifly_caliber_20261130.bak.json"
VER_BAK = "verifications_polifly_caliber_20261130.bak.json"

NEW_CALIBER = "last_30d"
NEW_HEADLINE = "近 30 天收入 $72,286，TrustMRR 核对（MRR 快照背离，见口径注记）"
NEW_REASON = (
    "TrustMRR 档案的近 30 天收入 $72,286 由 Whop API key 直读"
    "（2026-11-30T12:00:57Z 同步），故以 last_30d 为展示口径。"
    "页面另展示 Current MRR $326,619：与 2,890 订阅 × $39/月 = $112,710 差 2.9x，"
    "与近 30 天收入差 4.5x；挂牌 $2,000,000 / 2.3x 实为 "
    "$2,000,000÷($72,286×12)=2.31x，平台估值并未采用该 MRR。"
    "MRR 偏高的机制原文未说明，不推断成因，只作展示快照注记。"
)
NEW_TRUTH = (
    "该 MRR 为 2026-11-30 快照，与近 30 天收入 $72,286 差 4.5x、"
    "与 2,890×$39=$112,710 差 2.9x；平台挂牌 2.3x 按近 30 天收入年化计算，"
    "未采用该 MRR。展示口径用近 30 天收入，讲增长用收入口径 +71.5% 并带时点；"
    "MRR 成因不推断。"
)
NEW_NOTE = (
    "人工口径裁定（2026-11-30，承接 S3 二次回源）。Polifly 面向预测市场交易者，"
    "定价 $1 首周后 $39/月，2,890 付费订阅。展示口径为近 30 天收入 $72,286"
    "（Whop API key 直读，2026-11-30 同步），累计 $244,849。"
    "页面 Current MRR $326,619 仅供注记：与订阅数×定价差 2.9x、与近 30 天收入差 4.5x，"
    "且平台挂牌 2.3x 按近 30 天收入年化计算并未采用；成因未说明，不推断。"
    "挂牌 $2,000,000 是要价不是收入。"
)
NEW_AT = "2026-11-30 22:30"

CAND_PATHS = ["metrics.caliber", "metrics.headline"]
VER_PATHS = [
    "caliber", "caliber_reason", "corrections.0.truth", "note", "updated_at",
]


def _diff_paths(a, b, prefix=""):
    """列出 a/b 所有叶子差异路径（dict 与 list 都递归）。"""
    out = []
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            pa = "%s.%s" % (prefix, k) if prefix else k
            if k not in a or k not in b:
                out.append(pa)
            else:
                out.extend(_diff_paths(a[k], b[k], pa))
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return [prefix or "<root>"]
        for i, (x, y) in enumerate(zip(a, b)):
            out.extend(_diff_paths(x, y, "%s.%d" % (prefix, i) if prefix else str(i)))
    elif a != b:
        out.append(prefix or "<root>")
    return out


def _load_ver():
    raw = open(VER_PATH, "rb").read()
    obj = json.loads(raw.decode("utf-8"))
    rebuilt = json.dumps(obj, ensure_ascii=False, indent=2).replace("\n", "\r\n").encode("utf-8")
    if rebuilt != raw:
        raise SystemExit("草稿文件回写不能逐字节复现（%d vs %d），拒绝写盘" % (len(raw), len(rebuilt)))
    return obj, len(raw)


def _save_ver(obj):
    text = json.dumps(obj, ensure_ascii=False, indent=2).replace("\n", "\r\n")
    atomicio.write_text(VER_PATH, text)


def _cand_one():
    hit = [c for c in C.load_candidates(CAND_PATH) if c.get("id") == CID]
    if len(hit) != 1:
        raise SystemExit("候选池中 %s 命中 %d 条" % (CID, len(hit)))
    return hit[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--verify-only", metavar="BACKUP_DIR")
    args = ap.parse_args()

    if args.verify_only:
        cb = json.load(open(os.path.join(args.verify_only, CAND_BAK), encoding="utf-8"))
        vb = json.load(open(os.path.join(args.verify_only, VER_BAK), encoding="utf-8"))
        c_old = next(c for c in cb if c.get("id") == CID)
        c_now = _cand_one()
        v_now, _ = _load_ver()
        cdiff = _diff_paths(c_old, c_now)
        vdiff = _diff_paths(vb[CID], v_now[CID])
        print("candidate changed:", cdiff)
        print("verification changed:", vdiff)
        if cdiff != CAND_PATHS or vdiff != VER_PATHS:
            raise SystemExit("FAIL：差异路径不符预期")
        print("format: candidate", C.check(CAND_PATH))
        _, nbytes = _load_ver()
        print("format: verification CRLF bytes", nbytes)
        return 0

    c_old = _cand_one()
    c_new = copy.deepcopy(c_old)
    c_new["metrics"]["caliber"] = NEW_CALIBER
    c_new["metrics"]["headline"] = NEW_HEADLINE
    cdiff = _diff_paths(c_old, c_new)
    if cdiff != CAND_PATHS:
        raise SystemExit("FAIL：候选池改动超范围：%s" % cdiff)

    v_old, vbytes = _load_ver()
    v_new = copy.deepcopy(v_old)
    d = v_new[CID]
    d["caliber"] = NEW_CALIBER
    d["caliber_reason"] = NEW_REASON
    d["corrections"][0]["truth"] = NEW_TRUTH
    d["note"] = NEW_NOTE
    d["updated_at"] = NEW_AT
    vdiff = _diff_paths(v_old[CID], v_new[CID])
    if vdiff != VER_PATHS:
        raise SystemExit("FAIL：草稿改动超范围：%s" % vdiff)
    if d.get("caliber_consistent_ai") is not False:
        raise SystemExit("FAIL：caliber_consistent_ai 必须保留 false 作人工覆盖留痕")

    print("CAND:", c_old["metrics"]["caliber"], "->", NEW_CALIBER, "|",
          c_old["metrics"]["headline"], "->", NEW_HEADLINE)
    print("VERIFY paths:", vdiff, "| caliber_consistent_ai stays False")
    if not args.apply:
        print("[dry-run] 未写盘")
        return 0

    bak = os.path.join(ROOT, "tmp")
    os.makedirs(bak, exist_ok=True)
    shutil.copy2(CAND_PATH, os.path.join(bak, CAND_BAK))
    shutil.copy2(VER_PATH, os.path.join(bak, VER_BAK))
    print("backup:", os.path.join(bak, CAND_BAK), os.path.join(bak, VER_BAK))

    C.upsert_candidate(c_new, path=CAND_PATH)
    _save_ver(v_new)

    if _diff_paths(c_old, _cand_one()) != CAND_PATHS:
        raise SystemExit("FAIL：候选池写后差异异常")
    v_after, vbytes2 = _load_ver()
    if _diff_paths(v_old[CID], v_after[CID]) != VER_PATHS:
        raise SystemExit("FAIL：草稿写后差异异常")
    if vbytes2 != vbytes:
        print("note: verification bytes %d -> %d (text changed, CRLF preserved)" % (vbytes, vbytes2))
    print("OK：两份台账写盘完成，仅目标叶子字段变化")
    print("format: candidate", C.check(CAND_PATH))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
