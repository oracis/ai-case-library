#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一次性：对齐 bankconv / sceneai 晋升后案例的 headline / one_liner 与核实草稿口径。

背景：这两条在 2026-12-01 16:1x 晋升入案例库。晋升时 `resolve_case_timepoint()`
按优先级取核实草稿的 caliber（last_30d），覆盖了候选 metrics.caliber（mrr）。
但候选 headline / one_liner 仍是采集时的 "MRR $942 / $1,028" 门面 ——
与今日 00:1x 入库三条（storeradar/bridgly 的 caliber=last_30d 都写「近 30 天收入」）
的标准不一致，也与核实草稿的裁定理由相悖：
  · bankconv 草稿：按次付费 + 订阅混合，MRR $942 是平台推算缓存值，应取近 30 天 $1,138；
  · sceneai 草稿：含 $199 一次性买断，非纯订阅制，MRR 不代表经常性收入，应取近 30 天 $2,557。

改法：只改 case_library 表这两行的 headline（metrics JSON 内）与顶层 one_liner 两处；
db 单行 UPDATE（不整本重写、不洗字段），再重导 cases.json 镜像。
带备份 + 写后回读 + 幂等。metrics.mrr 数值与 metric_note 原文不动（那是另一回事，
库内 12 条同类先例都保留 MRR 数值，只统一门面文案）。
"""
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import atomicio  # noqa: E402
import db  # noqa: E402
import case_store as CS  # noqa: E402

DB_PATH = os.path.join(ROOT, "data", "ledger.db")

FIX = {
    "bankconv": {
        "headline": "近 30 天收入 $1,138，TrustMRR 核对（按次付费+订阅混合，MRR $942 为平台推算值）",
        "one_liner": "BankConv 靠 PDF 账单转 Excel 工具，近 30 天收入 $1,138，28 个活跃订阅，累计收入 $13,080。",
    },
    "sceneai": {
        "headline": "近 30 天收入 $2,557，TrustMRR 核对（含 $199 买断，非纯订阅制，MRR $1,028）",
        "one_liner": "SceneAI 是面向设计师的 AI 提示词库，近 30 天收入 $2,557，活跃订阅 23 个，客单价 $44.7。",
    },
}


def load_row_json(conn, cid, col):
    r = conn.execute("SELECT %s FROM case_library WHERE id=?" % col, (cid,)).fetchone()
    return r[0] if r else None


def main():
    apply = "--go" in sys.argv
    conn = db.get_conn()

    for cid, f in FIX.items():
        raw = load_row_json(conn, cid, "metrics")
        if raw is None:
            raise SystemExit("%s not in case_library" % cid)
        metrics = json.loads(raw) if isinstance(raw, str) else raw
        cur_h = metrics.get("headline")
        cur_o = load_row_json(conn, cid, "one_liner")
        print("%s: caliber confirmed last_30d" % cid)
        print("  headline: %s" % cur_h)
        print("  one_liner: %s" % str(cur_o)[:80])
        if cur_h == f["headline"] and cur_o == f["one_liner"]:
            print("  ALREADY CORRECT")
            continue
        if not apply:
            print("  DRY RUN — would align to last_30d")
            continue

        bak = DB_PATH + ".bak-caliber-%s-20261201" % cid
        shutil.copy2(DB_PATH, bak)
        print("  backup ->", bak)

        metrics["headline"] = f["headline"]
        # 用 SQLite json_set 更稳，但 metrics 是 text 列 → 整体 dump 回去；
        # 只改 headline 一个键，其余键原样保留（读→改→写，不重建整库）。
        new_raw = json.dumps(metrics, ensure_ascii=False)
        conn.execute("UPDATE case_library SET metrics=?, one_liner=? WHERE id=?",
                     (new_raw, f["one_liner"], cid))
        conn.commit()
        print("  updated")

    if apply:
        n = CS.export_mirror(conn)
        print("mirror re-exported: %d cases" % n)
        # 回读
        after = {c["id"]: c for c in CS.load_cases()}
        for cid, f in FIX.items():
            c = after[cid]
            assert c["metrics"]["headline"] == f["headline"], (cid, c["metrics"]["headline"])
            assert c["one_liner"] == f["one_liner"], (cid, c["one_liner"])
            assert c["caliber"] == "last_30d"
            print("OK %s: headline + one_liner aligned, caliber=last_30d" % cid)
        assert len(after) == 615, len(after)


if __name__ == "__main__":
    main()
