#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 storeradar / studizy / bridgly 的采集快照刷新为页面现值（用户裁定 #275）。

三条重拉原文后确认的页面现值（2026-11-30，带 Revenue last synced）：
  storeradar — d30 $4,037 / MRR $475 / 16 subs / 累计 $12,980 /
               收入增速 +81.2% / MRR 增速 +156.4% / last synced 11-29T23:36:07.445Z
               ⚠ 同一页 snapshot 行写 $4,056，与表格 $4,037 不一致，取表格值并注记。
  studizy    — MRR $10,144 / d30 $18,978 / 1,984 subs / 累计 $186,521 /
               MRR 增速 +20.5% / 收入增速 +8.4% / last synced 11-30T07:00:13.608Z
  bridgly    — d30 $815 / 累计 $835 / MRR $0 / 0 subs / 收入增速 +8050.0% /
               last synced 11-30T11:45:27.061Z
bankconv 本次重拉与候选完全一致（$1,138 / $942），不在改动名单。

🚨 `data_freshness` 原是采集时间，用户裁定「带 last synced 时点」⇒ 三条统一改为
页面 Revenue last synced，并在 metric_note 写明；不要混淆两种时间。
候选池 LF / 无尾换行（candidate_store），草稿 CRLF / 无尾换行（写前验 round-trip）。

用法：
    python scripts/_oneoff/refresh_snapshot_drift_20261130.py
    python scripts/_oneoff/refresh_snapshot_drift_20261130.py --apply
    python scripts/_oneoff/refresh_snapshot_drift_20261130.py --verify-only BACKUP_DIR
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

CAND_PATH = os.path.join(ROOT, "data", "candidates.json")
VER_PATH = os.path.join(ROOT, "data", "verifications.json")
CAND_BAK = "candidates_snapshot_drift_20261130.bak.json"
VER_BAK = "verifications_snapshot_drift_20261130.bak.json"
AT = "2026-11-30 22:39"

# 候选池：仅列发生变化的叶子（trade 里 multiple 随 d30 重算）
CAND_PATCH = {
    "storeradar": {
        "trade.revenue": "$4,037",
        "trade.multiple": "2.5x",
        "metrics.mrr": 475.0,
        "metrics.last_30d_revenue": 4037.0,
        "metrics.all_time": 12980.0,
        "metrics.subscriptions": 16,
        "metrics.revenue_growth_30d": 81.2,
        "metrics.headline": "近 30 天收入 $4,037，TrustMRR 核对（非订阅制，MRR $475）",
        "metrics.caliber": "last_30d",
        "metrics.metric_note": (
            "展示口径：近 30 天已验证收入 $4,037（页面 last synced 2026-11-29T23:36:07.445Z，"
            "Stripe API key 直读；定价 `149$ once or 399$ for a year`，一次性/年费制，非订阅）。"
            "⚠ 同一页面 `Last 30 days revenue snapshot: $4,056` 与表格 `Last 30 days | $4,037` "
            "不一致，本条取表格值，引用须注明。MRR 快照 $475、16 subs 只作辅助，"
            "不能当经常性收入。累计 $12,980；MRR 增速 +156.4%、收入增速 +81.2%，"
            "两者背离，讲增长须带口径与时点。挂牌 $120,000 / 2.5x = "
            "$120,000÷($4,037×12)=2.48x 按近 30 天收入年化算，要价不等于收入。"
            "本条已从采集快照（d30 $4,454 / MRR $542 / 18 subs）改为页面现值，"
            "data_freshness 同步为页面 last synced。"
        ),
        "data_freshness": "2026-11-29T23:36:07.445Z",
    },
    "studizy": {
        "metrics.mrr": 10144.0,
        "metrics.last_30d_revenue": 18978.0,
        "metrics.all_time": 186521.0,
        "metrics.subscriptions": 1984,
        "metrics.growth_30d": 20.5,
        "metrics.mrr_growth_30d": 20.5,
        "metrics.revenue_growth_30d": 8.4,
        "metrics.headline": "MRR $10,144，TrustMRR 核对",
        "metrics.metric_note": (
            "展示口径：Current MRR $10,144（页面 last synced 2026-11-30T07:00:13.608Z，"
            "RevenueCat API key 直读），1,984 活跃订阅，定价 34.99/year 9.99/month，订阅制。"
            "近 30 天收入 $18,978、累计 $186,521 只作辅助；MRR 增速 +20.5%、收入增速 +8.4%，"
            "讲增长用 MRR 并带时点。挂牌 $500,000 / 2.2x = $500,000÷($18,978×12)=2.20x "
            "按近 30 天收入年化算，要价不等于收入。"
            "本条已从采集快照（MRR $10,117 / d30 $19,469 / 1,983 subs）改为页面现值，"
            "data_freshness 同步为页面 last synced。"
        ),
        "data_freshness": "2026-11-30T07:00:13.608Z",
    },
    "bridgly": {
        "metrics.last_30d_revenue": 815.0,
        "metrics.all_time": 835.0,
        "metrics.revenue_growth_30d": 8050.0,
        "metrics.headline": "近 30 天收入 $815，TrustMRR 核对（非订阅制，MRR 恒 0）",
        "metrics.metric_note": (
            "展示口径：近 30 天已验证收入 $815（页面 last synced 2026-11-30T11:45:27.061Z，"
            "Stripe API key 直读；按量付费 `Pay as you go: $2.00/1,000 credits`，"
            "非订阅制，MRR $0.00、0 subs）。累计 $835；收入增速 +8050.0% 来自一次性入账，"
            "不能当增长讲。近 30 天 $815 含用量与一次性收入，别当经常性收入引用。"
            "本条已从采集快照（d30 $790 / 累计 $810）改为页面现值，"
            "data_freshness 同步为页面 last synced。"
        ),
        "data_freshness": "2026-11-30T11:45:27.061Z",
    },
}

VER_PATCH = {
    "storeradar": {
        "caliber_reason": (
            "该生意为买断/年度制（非订阅制），TrustMRR 从 Stripe API 直读的近 30 天已验证收入为 "
            "$4,037（页面 last synced 2026-11-29T23:36:07.445Z）。MRR 快照 $475、16 subs 只作辅助，"
            "非经常性收入；累计 $12,980 为历史总和。页面另有 snapshot 行 $4,056，"
            "与表格 $4,037 不一致，取表格值。故选 last_30d。"
        ),
        "corrections.0.claim": "候选资料 headline 曾称 'MRR $542' 为收入（采集快照口径，现已刷新）",
        "corrections.0.truth": (
            "页面现值近 30 天收入 $4,037（last synced 11-29T23:36:07Z），MRR $475 为快照值，"
            "非经常性收入；页面 snapshot 行 $4,056 与表格不一致，取表格值"
        ),
        "note": (
            "人工快照刷新（2026-11-30，页面 last synced 11-29T23:36:07Z）。"
            "StoreRadar 是法国单人运营的 Shopify 店铺线索数据产品，"
            "一次性售价 $149 或年度 $399，近 30 天已验证收入 $4,037（原采集快照 $4,454）。"
        ),
        "updated_at": AT,
    },
    "studizy": {
        "caliber_reason": (
            "候选资料 headline 与 metric_note 均标注 MRR 口径；页面现值 Current MRR $10,144"
            "（last synced 2026-11-30T07:00:13.608Z，RevenueCat API 直读），1,984 活跃订阅，"
            "订阅制（月 $9.99/年 $34.99）。近 30 天收入 $18,978 只作辅助，"
            "MRR 增速 +20.5% vs 收入增速 +8.4%，选 mrr 并带时点。"
        ),
        "note": (
            "人工快照刷新（2026-11-30，页面 last synced 11-30T07:00:13Z）。"
            "比利时独立开发者运营的 AI 学习工具，订阅制（月 $9.99/年 $34.99），"
            "MRR $10,144、1,984 活跃订阅（原采集快照 $10,117 / 1,983 subs）。"
        ),
        "updated_at": AT,
    },
    "bridgly": {
        "caliber_reason": (
            "该业务为按量付费（Pay as you go）的非订阅制生意，TrustMRR 从 Stripe API 直读的"
            "近 30 天已验证收入为 $815（页面 last synced 2026-11-30T11:45:27.061Z），"
            "非经常性收入，故选用 last_30d 口径。MRR 恒为 0，不能套用 MRR。"
        ),
        "corrections.0.truth": (
            "近 30 天收入 $815（页面 last synced 11-30T11:45:27Z，按量付费业务，"
            "收入来自一次性/用量计费，非订阅经常性收入）"
        ),
        "note": (
            "人工快照刷新（2026-11-30，页面 last synced 11-30T11:45:27Z）。"
            "Bridgly 是英国创始人 Deepak Sangle 一人运营的按量付费社交媒体数据 API 工具，"
            "近 30 天已验证收入 $815（原采集快照 $790）。"
        ),
        "updated_at": AT,
    },
}

TARGETS = tuple(CAND_PATCH)


def _diff_paths(a, b, prefix=""):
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


def _set_path(obj, path, value):
    parts = path.split(".")
    cur = obj
    for p in parts[:-1]:
        cur = cur[int(p)] if p.isdigit() else cur[p]
    last = parts[-1]
    if last.isdigit():
        cur[int(last)] = value
    else:
        cur[last] = value


def _load_ver():
    raw = open(VER_PATH, "rb").read()
    obj = json.loads(raw.decode("utf-8"))
    rebuilt = json.dumps(obj, ensure_ascii=False, indent=2).replace("\n", "\r\n").encode("utf-8")
    if rebuilt != raw:
        raise SystemExit("草稿 round-trip 不一致（%d vs %d），拒绝写盘" % (len(raw), len(rebuilt)))
    return obj, len(raw)


def _save_ver(obj):
    atomicio.write_text(VER_PATH, json.dumps(obj, ensure_ascii=False, indent=2).replace("\n", "\r\n"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--verify-only", metavar="BACKUP_DIR")
    args = ap.parse_args()

    all_cands = C.load_candidates(CAND_PATH)
    by_id = {c.get("id"): c for c in all_cands}
    if any(t not in by_id for t in TARGETS):
        raise SystemExit("候选池缺少目标 id")

    if args.verify_only:
        cb = json.load(open(os.path.join(args.verify_only, CAND_BAK), encoding="utf-8"))
        vb = json.load(open(os.path.join(args.verify_only, VER_BAK), encoding="utf-8"))
        c_old = {c.get("id"): c for c in cb}
        v_now, _ = _load_ver()
        for cid in TARGETS:
            cdiff = _diff_paths(c_old[cid], by_id[cid])
            vdiff = _diff_paths(vb[cid], v_now[cid])
            want_c = sorted(CAND_PATCH[cid])
            want_v = sorted(VER_PATCH[cid])
            print(cid, "candidate:", len(cdiff), "verification:", len(vdiff))
            if cdiff != want_c or vdiff != want_v:
                print("  got C:", cdiff, "\n  want C:", want_c)
                print("  got V:", vdiff, "\n  want V:", want_v)
                raise SystemExit("FAIL：%s 差异路径不符" % cid)
        print("candidate format:", C.check(CAND_PATH))
        _, n = _load_ver()
        print("verification CRLF bytes:", n)
        return 0

    v_old, vbytes = _load_ver()
    c_new_all = copy.deepcopy(all_cands)
    v_new = copy.deepcopy(v_old)
    for cid in TARGETS:
        c_new = next(c for c in c_new_all if c["id"] == cid)
        for path, val in CAND_PATCH[cid].items():
            _set_path(c_new, path, val)
        cdiff = _diff_paths(by_id[cid], c_new)
        if cdiff != sorted(CAND_PATCH[cid]):
            raise SystemExit("FAIL：%s 候选改动不符：%s" % (cid, cdiff))
        d = v_new[cid]
        for path, val in VER_PATCH[cid].items():
            _set_path(d, path, val)
        vdiff = _diff_paths(v_old[cid], d)
        if vdiff != sorted(VER_PATCH[cid]):
            raise SystemExit("FAIL：%s 草稿改动不符：%s" % (cid, vdiff))
        if d.get("caliber") != c_new["metrics"]["caliber"]:
            raise SystemExit("FAIL：%s 候选/草稿 caliber 不一致" % cid)
        print(cid, "candidate", len(cdiff), "fields | verification", len(vdiff), "fields")

    if not args.apply:
        print("[dry-run] 未写盘")
        return 0

    bak = os.path.join(ROOT, "tmp")
    os.makedirs(bak, exist_ok=True)
    shutil.copy2(CAND_PATH, os.path.join(bak, CAND_BAK))
    shutil.copy2(VER_PATH, os.path.join(bak, VER_BAK))
    print("backup:", os.path.join(bak, CAND_BAK), os.path.join(bak, VER_BAK))

    for cid in TARGETS:
        C.upsert_candidate(next(c for c in c_new_all if c["id"] == cid), path=CAND_PATH)
    _save_ver(v_new)

    c_after = {c.get("id"): c for c in C.load_candidates(CAND_PATH)}
    v_after, vbytes2 = _load_ver()
    for cid in TARGETS:
        if _diff_paths(by_id[cid], c_after[cid]) != sorted(CAND_PATCH[cid]):
            raise SystemExit("FAIL：%s 候选写后差异异常" % cid)
        if _diff_paths(v_old[cid], v_after[cid]) != sorted(VER_PATCH[cid]):
            raise SystemExit("FAIL：%s 草稿写后差异异常" % cid)
    print("OK：三条写盘完成；verification bytes %d -> %d (CRLF 保留)" % (vbytes, vbytes2))
    print("candidate format:", C.check(CAND_PATH))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
