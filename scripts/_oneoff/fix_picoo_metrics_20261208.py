# -*- coding: utf-8 -*-
"""2026-12-08 回源订正 picoo 的 metric_note 矛盾字段。

背景
----
`data/cases.json` 的 picoo.metrics.metric_note 里有一句自相矛盾的表述：
「⚠ 历史峰值 $939 → 最近完整月 $939，留存 100%」——峰值与「最近完整月」
同值，留存 100%，逻辑不成立。

回源（https://trustmrr.com/startup/picoo.md，2026-12-07T11:47:51Z 同步）确认：
  · $939 是 2026-09 的**月度已验证流水**（以一次性收入为主），不是 MRR；
  · Current MRR = $111、MRR 增速 -69.1%、活跃订阅 7 户；
  · 近 30 天收入 $139（statistics 表）/ 快照 $169，累计 $4,216；
  · 逐月流水 07 $599 / 08 $538 / 09 $939 / 10 $1,904 / 11 $189 / 12 $47.50。

按红线 #10（收入一律回源、时点是快照日）整组数字更新；按 #22/#24 只改
JSON + 一条 UPDATE（db 是子集，禁止从 db 重建整本）。
"""
import json
import os
import sqlite3
import sys

ROOT = r"D:/ai-case-library"
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import atomicio  # noqa: E402

CASES = os.path.join(ROOT, "data", "cases.json")
DB = os.path.join(ROOT, "data", "ledger.db")
CID = "picoo"

METRICS = {
    "mrr": 111.0,
    "last_30d_revenue": 139.0,
    "all_time": 4216.0,
    "subscriptions": 7,
    "growth_30d": -69.1,
    "mrr_growth_30d": -69.1,
    "revenue_growth_30d": -86.7,
    "headline": "MRR $111，TrustMRR 实时核对",
    "metric_note": (
        "实测口径：MRR $111（TrustMRR 从支付网关 API 直读，Dodo Payments (API key)，"
        "2026-12-07 11:47 UTC 同步）。近 30 天收入 $139（另有同期快照 $169，两者时点不同，"
        "不可混用）、累计 $4,216、活跃订阅 7 户。近 30 天 MRR 增速 -69.1%、收入增速 -86.7%。"
        "逐月已验证流水：2026-07 $599、08 $538、09 $939、10 $1,904、11 $189、12 $47.50。"
        "⚠ $939 是 2026-09 的月度流水（以一次性收入为主），不是 MRR，"
        "不可当「MRR 峰值」或「留存 100%」引用；MRR 是订阅口径，与月度流水不可互换。"
        "⚠ 讲增长只认 MRR 口径；总收入增速与 MRR 增速方向可能背离，混用会得出相反结论。"
        "⚠ 2026-12-08 回源订正：上一条曾写「历史峰值 $939 → 最近完整月 $939，留存 100%」，"
        "峰值与最近完整月同值本身自相矛盾、且把流水当 MRR，已删除。"
        "⚠ 队列缓存值（2026-10-22 采集）为 MRR $486、近 30 天 $2,177、累计 $3,731、27 户，"
        "属更早快照，与本条不同是正常的时序变化。"
    ),
    "caliber": "mrr",
    "active_subscriptions": 7,
}
VERIFIED_AT = "2026-12-07"
UPDATED_AT = "2026-12-08"


def transform(cases):
    if not isinstance(cases, list):
        raise SystemExit("cases.json 顶层不是 list，停止")
    hit = [c for c in cases if isinstance(c, dict) and c.get("id") == CID]
    if len(hit) != 1:
        raise SystemExit("picoo 命中 %d 条，预期 1 条，停止" % len(hit))
    c = hit[0]
    old_mrr = (c.get("metrics") or {}).get("mrr")
    c["metrics"] = METRICS
    c["verified_at"] = VERIFIED_AT
    c["updated_at"] = UPDATED_AT
    srcs = c.get("sources") or []
    for s in srcs:
        if isinstance(s, dict) and "trustmrr.com/startup/picoo" in (s.get("url") or ""):
            s["label"] = "TrustMRR Picoo 公开收入页（Dodo Payments API 直读，2026-12-07 同步）"
    print("[json] picoo mrr %r -> 111.0；verified_at -> %s" % (old_mrr, VERIFIED_AT))
    return cases


def main():
    atomicio.update_json(CASES, transform, indent=2)

    con = sqlite3.connect(DB)
    cur = con.cursor()
    cur.execute(
        "UPDATE cases SET metrics=?, verified_at=?, updated_at=? WHERE id=?",
        (json.dumps(METRICS, ensure_ascii=False), VERIFIED_AT, UPDATED_AT, CID),
    )
    n = cur.rowcount
    con.commit()
    print("[db] UPDATE cases rowcount=%d" % n)

    row = cur.execute(
        "SELECT metrics, verified_at, updated_at FROM cases WHERE id=?", (CID,)
    ).fetchone()
    m = json.loads(row[0])
    print("[db 回读] mrr=%s subs=%s verified_at=%s updated_at=%s"
          % (m.get("mrr"), m.get("active_subscriptions"), row[1], row[2]))
    con.close()


if __name__ == "__main__":
    main()
