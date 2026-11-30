#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按 S3 二次裁定回退 orki / vsub 的 MRR 口径（承接 #272/#273）。

原文证据（2026-11-30 重拉）：
  ai-keyboard-orki — Pricing model 明写 weekly from $2.99 / monthly $9.99 /
    annual from $29.99 / lifetime from $24.99 → 有周/月/年订阅，非订阅制说法不成立；
    「MRR and paid subscription counts use daily subscription reports」→ MRR 直读。
  vsub — Startup Insights 无 Pricing model 段，Tech Stack 列 PayPal 但无按量计费
    证据 → AI「按用量/模板计费」是推断；卖家「PayPal processed almost $2M」是自报。

候选池 metrics.caliber / headline 原本就是 mrr / MRR 门面，**不改**；
只改 metric_note（写清回退理由、平台估值口径、自报收入不可当收入）。
草稿同步 caliber / caliber_reason / corrections[0].truth / note / updated_at；
vsub 因人工裁定与 AI 判定不一致，caliber_consistent_ai true→false（留痕），
orki 原本已是 false，保留。bonus 里的 pricing_confirmed 是 AI 原始打分，
刻意不改，改在 note 里点明它不成立。

🚨 两份文件换行不同：候选池 LF / 无尾换行（candidate_store），
草稿 CRLF / 无尾换行（写前验证 round-trip 逐字节相等）。

用法：
    python scripts/_oneoff/revert_orki_vsub_caliber_20261130.py
    python scripts/_oneoff/revert_orki_vsub_caliber_20261130.py --apply
    python scripts/_oneoff/revert_orki_vsub_caliber_20261130.py --verify-only BACKUP_DIR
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
CAND_BAK = "candidates_orki_vsub_caliber_20261130.bak.json"
VER_BAK = "verifications_orki_vsub_caliber_20261130.bak.json"
AT = "2026-11-30 22:35"

CAND_NOTE = {
    "ai-keyboard-orki": (
        "展示口径：Current MRR $1,053（2026-11-30 同步，TrustMRR 从 App Store API key 直读；"
        "原文明确「MRR and paid subscription counts use daily subscription reports」，"
        "排除 free trials / billing retry / grace periods）。付费订阅 135 户，"
        "定价 Free with in-app purchases：weekly from $2.99、monthly $9.99、"
        "annual from $29.99、lifetime from $24.99 —— 有周/月/年订阅，不是非订阅制。"
        "近 30 天收入 $853（-3.5%），最近完整月 10 月 $896（环比 +8.7%），"
        "历史可用 $15,020。"
        "⚠ AI 预核按「核心是应用内购买、非订阅制」改成 last_30d $853，"
        "与 Pricing model 原文相悖，已回退 mrr 口径。"
        "⚠ 挂牌 $24,800 / 2.4x 是按近 30 天收入年化算的"
        "（$24,800÷$10,236=2.42x），与 MRR 展示口径不同，两者不互为证据；"
        "要价不等于收入。旧 note 的缓存漂移说明已随本次核对删除。"
    ),
    "vsub": (
        "展示口径：Current MRR $14,214（2026-11-30 同步，TrustMRR 从 Lemon Squeezy API key 直读）。"
        "付费订阅 180 户，隐含每订阅约 $79/月；原文 Startup Insights 无 Pricing model 段，"
        "Tech Stack 虽列 PayPal 但未提供按量计费证据，不推断计费方式。"
        "近 30 天收入 $30,592（+26.9%）、累计 $290,782；MRR 增速 -33.7%，"
        "与收入增速背离，讲增长须带口径与时点。"
        "⚠ AI 预核以「按用量/模板计费、非纯订阅」为由改成 last_30d，依据不足，"
        "已回退 mrr；AI 曾勾 pricing_confirmed 亦不成立（原文无定价段）。"
        "卖家消息「PayPal processed almost $2M」为自报、未被 TrustMRR 直读计入，"
        "不得当收入。⚠ 挂牌 $500,000 / 1.4x 按近 30 天收入年化算"
        "（$500,000÷$367,104=1.36x），与 MRR 展示口径不同。"
    ),
}

VER_REASON = {
    "ai-keyboard-orki": (
        "回退 MRR 口径。原文 Pricing model 明写 weekly from $2.99 / monthly $9.99 / "
        "annual from $29.99 / lifetime from $24.99，有周/月/年订阅，"
        "AI「非订阅制、核心是应用内购买」的前提不成立；且原文明确 "
        "「MRR and paid subscription counts use daily subscription reports」，"
        "$1,053 是支付侧日报直读而非推算。近 30 天 $853 只作辅助，讲增长用 MRR 0.0% 并带时点。"
    ),
    "vsub": (
        "回退 MRR 口径。原文 Startup Insights 没有 Pricing model 段，"
        "Tech Stack 列 PayPal 只说明收款渠道，没有「按用量/模板计费」的证据，"
        "AI 据推断改 last_30d 不成立；$14,214 是 Lemon Squeezy API 直读、"
        "且有 180 个 active subscriptions 支撑。近 30 天 $30,592 与 MRR 增速背离"
        "（-33.7% vs +26.9%），只作辅助并带时点；卖家 PayPal 近 $2M 是自报未直读，不得当收入。"
    ),
}

VER_TRUTH = {
    "ai-keyboard-orki": (
        "该应用是免费 + 应用内购买，但原文定价含周/月/年订阅，属订阅制；"
        "MRR $1,053 由每日订阅报告直读，不是「非订阅制推算」。近 30 天 $853 只作辅助口径。"
    ),
    "vsub": (
        "原文无 Pricing model 段，不能断言「按用量/模板计费、非纯订阅」；"
        "MRR $14,214 有 180 订阅与 Lemon Squeezy API 直读支撑。"
        "近 30 天 $30,592 更高但增速背离，卖家自报 PayPal 近 $2M 不计入。"
    ),
}

VER_NOTE = {
    "ai-keyboard-orki": (
        "人工口径裁定（2026-11-30，承接 S3 二次回源）。Orki 是 iPhone/iPad 的 AI 键盘，"
        "定价 Free with in-app purchases（周 $2.99 / 月 $9.99 / 年 $29.99 / 终身 $24.99 起），"
        "135 付费订阅，MRR $1,053 由每日订阅报告直读。近 30 天收入 $853 只作辅助，"
        "挂牌 $24,800 要价不等于收入。AI 预核按「非订阅制」改 last_30d 已回退。"
    ),
    "vsub": (
        "人工口径裁定（2026-11-30，承接 S3 二次回源）。Vsub 是越南单人 Bootstrap 的 AI 视频工具，"
        "180 付费订阅，MRR $14,214 由 Lemon Squeezy API 直读。近 30 天收入 $30,592 只作辅助，"
        "增速与 MRR 背离须带时点；卖家自报 PayPal 近 $2M 未被直读计入。"
        "AI 预核按「按量计费」改 last_30d 已回退，其 pricing_confirmed 标记不成立。"
    ),
}

TARGETS = ("ai-keyboard-orki", "vsub")
CAND_PATHS = ["metrics.metric_note"]
VER_BASE = ["caliber", "caliber_reason", "corrections.0.truth", "note", "updated_at"]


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


def _load_ver():
    raw = open(VER_PATH, "rb").read()
    obj = json.loads(raw.decode("utf-8"))
    rebuilt = json.dumps(obj, ensure_ascii=False, indent=2).replace("\n", "\r\n").encode("utf-8")
    if rebuilt != raw:
        raise SystemExit("草稿 round-trip 不一致（%d vs %d），拒绝写盘" % (len(raw), len(rebuilt)))
    return obj, len(raw)


def _save_ver(obj):
    atomicio.write_text(VER_PATH, json.dumps(obj, ensure_ascii=False, indent=2).replace("\n", "\r\n"))


def _expected_ver(cid):
    # _diff_paths 按字典序遍历，预期集合必须同序
    return sorted(VER_BASE + (["caliber_consistent_ai"] if cid == "vsub" else []))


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
            print(cid, "candidate:", cdiff, "| verification:", vdiff)
            if cdiff != CAND_PATHS or vdiff != _expected_ver(cid):
                raise SystemExit("FAIL：%s 差异路径不符" % cid)
            if by_id[cid]["metrics"]["caliber"] != "mrr":
                raise SystemExit("FAIL：%s 候选 caliber 不是 mrr" % cid)
        print("candidate format:", C.check(CAND_PATH))
        _, n = _load_ver()
        print("verification CRLF bytes:", n)
        return 0

    v_old, vbytes = _load_ver()
    c_new_all = copy.deepcopy(all_cands)
    v_new = copy.deepcopy(v_old)
    for cid in TARGETS:
        c_new = next(c for c in c_new_all if c["id"] == cid)
        c_new["metrics"]["metric_note"] = CAND_NOTE[cid]
        if _diff_paths(by_id[cid], c_new) != CAND_PATHS:
            raise SystemExit("FAIL：%s 候选改动超范围" % cid)
        if by_id[cid]["metrics"]["caliber"] != "mrr":
            raise SystemExit("FAIL：%s 候选 caliber 原本不是 mrr，停止" % cid)
        d = v_new[cid]
        d["caliber"] = "mrr"
        d["caliber_reason"] = VER_REASON[cid]
        d["corrections"][0]["truth"] = VER_TRUTH[cid]
        d["note"] = VER_NOTE[cid]
        d["updated_at"] = AT
        if cid == "vsub":
            if d.get("caliber_consistent_ai") is not True:
                raise SystemExit("FAIL：vsub consistent_ai 原本不是 true")
            d["caliber_consistent_ai"] = False
        else:
            if d.get("caliber_consistent_ai") is not False:
                raise SystemExit("FAIL：orki consistent_ai 原本不是 false")
        if _diff_paths(v_old[cid], d) != _expected_ver(cid):
            raise SystemExit("FAIL：%s 草稿改动超范围" % cid)
        print(cid, "caliber last_30d -> mrr | consistent_ai:",
              d["caliber_consistent_ai"])

    if not args.apply:
        print("[dry-run] 未写盘")
        return 0

    bak = os.path.join(ROOT, "tmp")
    os.makedirs(bak, exist_ok=True)
    shutil.copy2(CAND_PATH, os.path.join(bak, CAND_BAK))
    shutil.copy2(VER_PATH, os.path.join(bak, VER_BAK))
    print("backup:", os.path.join(bak, CAND_BAK), os.path.join(bak, VER_BAK))

    # 单条 upsert 逐条走锁，避免浅合并洗掉同字典其他字段
    for cid in TARGETS:
        C.upsert_candidate(next(c for c in c_new_all if c["id"] == cid), path=CAND_PATH)
    _save_ver(v_new)

    c_after = {c.get("id"): c for c in C.load_candidates(CAND_PATH)}
    v_after, vbytes2 = _load_ver()
    for cid in TARGETS:
        if _diff_paths(by_id[cid], c_after[cid]) != CAND_PATHS:
            raise SystemExit("FAIL：%s 候选写后差异异常" % cid)
        if _diff_paths(v_old[cid], v_after[cid]) != _expected_ver(cid):
            raise SystemExit("FAIL：%s 草稿写后差异异常" % cid)
    print("OK：两条写盘完成，仅目标叶子字段变化；verification bytes %d -> %d (CRLF 保留)"
          % (vbytes, vbytes2))
    print("candidate format:", C.check(CAND_PATH))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
