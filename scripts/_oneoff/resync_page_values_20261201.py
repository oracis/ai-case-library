#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 storeradar / studizy / bridgly 从 S3 裁定值回退到当前页面值（用户裁定 2026-12-01）。

背景：S3 深核（11-30）时 WebFetch 读到的一组值（$4,037/$475/16、$10,144/1,984、
$815/$835）已写进候选池与草稿。12-01 入库前用三条通道（curl 直连 / WebFetch /
fetch_tm_md 新抓 summary.json）复核，全部拿到另一组值，且页面 `Revenue last synced`
明确标注。用户裁定「刷新到当前页面值」，故按当前页面所载值同步回来，并带页面时点。

当前页面值（三通道一致，2026-12-01 复核）：
  storeradar — d30 $4,454 / MRR $542 / 18 subs / 累计 $13,397 /
               收入增速 +79.7% / MRR 增速 +156.4% / last synced 2026-11-30T11:36:07.517Z /
               挂牌 $120,000 / 页面标注 2.2x（表格与 snapshot 行一致，无矛盾）
  studizy    — MRR $10,117 / d30 $19,469 / 1,983 subs / 累计 $186,383 /
               MRR 增速 +21.8% / 收入增速 +11.8% / last synced 2026-11-29T21:13:26.939Z /
               挂牌 $500,000 / 页面标注 2.1x
  bridgly    — d30 $790 / 累计 $810 / MRR $0 / 0 subs / 收入增速 +7800.0% /
               last synced 2026-11-30T05:45:23.638Z

🚨 本脚本只改候选池与草稿的数字/口径注记/时点；正文草稿 tmp/draft_text.json 的数字
   本就是从刚抓的 .md 写出（已是当前页面值），只需单独修 storeradar 的门面口径。
候选池 LF / 无尾换行（candidate_store），草稿 CRLF / 无尾换行（写前验 round-trip）。

用法：
    python scripts/_oneoff/resync_page_values_20261201.py
    python scripts/_oneoff/resync_page_values_20261201.py --apply
    python scripts/_oneoff/resync_page_values_20261201.py --verify-only BACKUP_DIR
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
CAND_BAK = "candidates_resync_page_20261201.bak.json"
VER_BAK = "verifications_resync_page_20261201.bak.json"
AT = "2026-12-01 00:59"

CAND_PATCH = {
    "storeradar": {
        "trade.revenue": "$4,454",
        "trade.multiple": "2.2x",
        "metrics.mrr": 542.0,
        "metrics.last_30d_revenue": 4454.0,
        "metrics.all_time": 13397.0,
        "metrics.subscriptions": 18,
        "metrics.revenue_growth_30d": 79.7,
        "metrics.headline": "近 30 天收入 $4,454，TrustMRR 核对（非订阅制，MRR $542）",
        "metrics.metric_note": (
            "展示口径：近 30 天已验证收入 $4,454（页面 last synced 2026-11-30T11:36:07.517Z，"
            "Stripe API key 直读；定价 `149$ once or 399$ for a year`，一次性/年费制，非订阅）。"
            "表格 `Last 30 days | $4,454` 与 `Last 30 days revenue snapshot: $4,454` 一致。"
            "MRR 快照 $542、18 subs 只作辅助，不能当经常性收入。累计 $13,397；"
            "MRR 增速 +156.4%、收入增速 +79.7%，讲增长须带口径与时点。"
            "挂牌 $120,000，页面标注 2.2x ≈ $120,000÷($4,454×12)=2.25x，"
            "按近 30 天收入年化算，要价不等于收入。2026-12-01 三通道（直连/WebFetch/新抓档案）"
            "复核一致，按当前页面值回退此前裁定值（$4,037/$475/16 subs），"
            "data_freshness 同步为页面 last synced。"
        ),
        "data_freshness": "2026-11-30T11:36:07.517Z",
    },
    "studizy": {
        "trade.revenue": "$19,469",
        "trade.multiple": "2.1x",
        "metrics.mrr": 10117.0,
        "metrics.last_30d_revenue": 19469.0,
        "metrics.all_time": 186383.0,
        "metrics.subscriptions": 1983,
        "metrics.growth_30d": 21.8,
        "metrics.mrr_growth_30d": 21.8,
        "metrics.revenue_growth_30d": 11.8,
        "metrics.headline": "MRR $10,117，TrustMRR 核对",
        "metrics.metric_note": (
            "展示口径：Current MRR $10,117（页面 last synced 2026-11-29T21:13:26.939Z，"
            "RevenueCat API key 直读），1,983 活跃订阅，定价 34.99/year 9.99/month，订阅制。"
            "近 30 天收入 $19,469、累计 $186,383 只作辅助；MRR 增速 +21.8%、"
            "收入增速 +11.8%，讲增长用 MRR 并带时点。挂牌 $500,000，页面标注 2.1x ≈ "
            "$500,000÷($19,469×12)=2.14x，按近 30 天收入年化算，要价不等于收入。"
            "2026-12-01 三通道（直连/WebFetch/新抓档案）复核一致，按当前页面值回退"
            "此前裁定值（$10,144/$18,978/1,984 subs），data_freshness 同步为页面 last synced。"
        ),
        "data_freshness": "2026-11-29T21:13:26.939Z",
    },
    "bridgly": {
        "metrics.last_30d_revenue": 790.0,
        "metrics.all_time": 810.0,
        "metrics.revenue_growth_30d": 7800.0,
        "metrics.headline": "近 30 天收入 $790，TrustMRR 核对（非订阅制，MRR 恒 0）",
        "metrics.metric_note": (
            "展示口径：近 30 天已验证收入 $790（页面 last synced 2026-11-30T05:45:23.638Z，"
            "Stripe API key 直读；按量付费 `Pay as you go: $2.00/1,000 credits`，"
            "非订阅制，MRR $0.00、0 subs）。累计 $810；收入增速 +7800.0% 来自一次性入账，"
            "不能当增长讲。近 30 天 $790 含用量与一次性收入，别当经常性收入引用。"
            "2026-12-01 三通道（直连/WebFetch/新抓档案）复核一致，"
            "按当前页面值回退此前裁定值（$815/$835），data_freshness 同步为页面 last synced。"
        ),
        "data_freshness": "2026-11-30T05:45:23.638Z",
    },
}

VER_PATCH = {
    "storeradar": {
        "caliber_reason": (
            "该生意为买断/年度制（非订阅制），TrustMRR 从 Stripe API 直读的近 30 天已验证收入为 "
            "$4,454（页面 last synced 2026-11-30T11:36:07.517Z）。MRR 快照 $542、18 subs 只作辅助，"
            "非经常性收入；累计 $13,397 为历史总和。表格与 snapshot 行均为 $4,454，无矛盾。"
            "故选 last_30d。"
        ),
        "corrections.0.claim": "候选资料 headline 曾按 MRR 口径表述收入",
        "corrections.0.truth": (
            "近 30 天收入 $4,454（last synced 11-30T11:36:07Z），MRR $542 为快照值，"
            "非经常性收入；定价为一次性 $149 / 年费 $399"
        ),
        "note": (
            "2026-12-01 三通道复核回退到当前页面值（页面 last synced 11-30T11:36:07Z）。"
            "StoreRadar 是法国单人运营的 Shopify 店铺线索数据产品，"
            "一次性售价 $149 或年度 $399，近 30 天已验证收入 $4,454。"
        ),
        "updated_at": AT,
    },
    "studizy": {
        "caliber_reason": (
            "候选资料 headline 与 metric_note 均标注 MRR 口径；当前页面 Current MRR $10,117"
            "（last synced 2026-11-29T21:13:26.939Z，RevenueCat API 直读），1,983 活跃订阅，"
            "订阅制（月 $9.99/年 $34.99）。近 30 天收入 $19,469 只作辅助，"
            "MRR 增速 +21.8% vs 收入增速 +11.8%，选 mrr 并带时点。"
        ),
        "note": (
            "2026-12-01 三通道复核回退到当前页面值（页面 last synced 11-29T21:13:26Z）。"
            "比利时独立开发者运营的 AI 学习工具，订阅制（月 $9.99/年 $34.99），"
            "MRR $10,117、1,983 活跃订阅。"
        ),
        "updated_at": AT,
    },
    "bridgly": {
        "caliber_reason": (
            "该业务为按量付费（Pay as you go）的非订阅制生意，TrustMRR 从 Stripe API 直读的"
            "近 30 天已验证收入为 $790（页面 last synced 2026-11-30T05:45:23.638Z），"
            "非经常性收入，故选用 last_30d 口径。MRR 恒为 0，不能套用 MRR。"
        ),
        "corrections.0.truth": (
            "近 30 天收入 $790（页面 last synced 11-30T05:45:23Z，按量付费业务，"
            "收入来自一次性/用量计费，非订阅经常性收入）"
        ),
        "note": (
            "2026-12-01 三通道复核回退到当前页面值（页面 last synced 11-30T05:45:23Z）。"
            "Bridgly 是英国创始人 Deepak Sangle 一人运营的按量付费社交媒体数据 API 工具，"
            "近 30 天已验证收入 $790。"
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
