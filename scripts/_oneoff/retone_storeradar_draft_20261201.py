#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 storeradar 正文草稿的门面从 MRR 改为 last_30d（用户裁定 2026-12-01）。

草稿是 fetch_tm_md 新抓的 .md 写出，数字已是当前页面值（d30 $4,454 / MRR $542 /
18 subs / 累计 $13,397），但门面按 MRR 写，与候选池 caliber=last_30d 冲突。
本脚本只修措辞与门面，不造数字：把「每月 $542 MRR」换成「近 30 天 $4,454」，
MRR $542 降为辅助注记，并去掉「$30.11 客单价」这种由非订阅制 MRR 硬除出来的派生。

只写 tmp/draft_text.json（LF / indent=2 / 无尾换行），写前验 round-trip，
写后逐字段断言：除 storeradar 的 6 个正文字段外全等。

用法：
    python scripts/_oneoff/retone_storeradar_draft_20261201.py
    python scripts/_oneoff/retone_storeradar_draft_20261201.py --apply
    python scripts/_oneoff/retone_storeradar_draft_20261201.py --verify-only BACKUP_DIR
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

DRAFT = os.path.join(ROOT, "tmp", "draft_text.json")
BAK = "draft_text_storeradar_retone_20261201.bak.json"
CID = "storeradar"

PATCH = {
    "one_liner": (
        "StoreRadar 靠近 30 天 $4,454 已验证收入，向 B2B 客户提供 Shopify 店铺线索 CSV"
        "（一次性 $149 或年费 $399，非订阅制）。"
    ),
    "what_it_does": (
        "StoreRadar 是一个 Shopify 店铺线索数据产品，提供包含店铺信息的 CSV 文件。"
        "产品于 2025 年 5 月 1 日上线，由创始人 Storeradar 独立运营。"
        "页面 last synced 2026-11-30T11:36:07Z，近 30 天已验证收入 $4,454、累计 $13,397；"
        "MRR 快照 $542、活跃订阅 18 个只作辅助（定价为一次性/年费，非订阅制）。"
        "档案自述其目标用户为代理商、Shopify 应用开发者和自由职业者。"
    ),
    "how_it_makes_money": (
        "产品采用一次性买断与年度订阅混合的定价模式。档案自述定价为 $149 一次性购买或 $399 年度订阅，"
        "非订阅制。TrustMRR 另列 MRR 快照 $542 与 18 个活跃订阅，两者机械相除得 $30.11，"
        "但既为买断/年费制，该派生值不代表真实客单价，只作快照辅助。"
    ),
    "why_it_works": [
        "近 30 天已验证收入 $4,454、累计 $13,397，定价 $149 一次性或 $399 年度，"
        "机制在于：低价买断降低了代理商和自由职业者的尝试门槛，年费选项承接持续更新的需求。",
        "页面列有 18 个活跃订阅与 MRR 快照 $542，机制在于：B2B 线索产品的复购依赖数据更新，"
        "但该值为快照辅助，不能当经常性收入；门面仍以近 30 天 $4,454 为准。",
        "近 30 天收入增速 +79.7% 与 MRR 增速 +156.4% 并存，机制在于：两者口径不同，"
        "前者是滚动 30 天收入、后者是订阅快照折算，讲增长须带口径与时点。",
    ],
    "playbook": [
        "将一次性买断（$149）与年度订阅（$399）组合，用买断降低获客门槛，用年费锚定持续更新价值。",
        "以 CSV 为交付形态，强调“可筛选”和“随时升级”，将数据产品转化为可重复销售的线索库。",
        "针对代理商和自由职业者等 B2B 小团队，提供“随时升级”的灵活性，避免一次性付费导致的客户流失。",
    ],
}


def _load():
    raw = open(DRAFT, "rb").read()
    obj = json.loads(raw.decode("utf-8"))
    if json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8") != raw:
        raise SystemExit("draft round-trip 不一致，拒绝写盘")
    return obj


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--verify-only", metavar="BACKUP_DIR")
    args = ap.parse_args()

    old = _load()
    if CID not in old:
        raise SystemExit("draft 缺 storeradar")

    if args.verify_only:
        bak = json.load(open(os.path.join(args.verify_only, BAK), encoding="utf-8"))
        now = _load()
        for k in PATCH:
            if bak[CID][k] == now[CID][k]:
                raise SystemExit("FAIL：%s 未变化" % k)
        for cid in bak:
            if cid == CID:
                continue
            if json.dumps(bak[cid], sort_keys=True, ensure_ascii=False) != \
                    json.dumps(now[cid], sort_keys=True, ensure_ascii=False):
                raise SystemExit("FAIL：非目标条目 %s 被改" % cid)
        for k in set(bak[CID]) - set(PATCH):
            if json.dumps(bak[CID][k], sort_keys=True, ensure_ascii=False) != \
                    json.dumps(now[CID][k], sort_keys=True, ensure_ascii=False):
                raise SystemExit("FAIL：storeradar 非目标字段 %s 被改" % k)
        print("verify OK：仅 storeradar %d 个正文字段变化，其余全等" % len(PATCH))
        return 0

    new = copy.deepcopy(old)
    for k, v in PATCH.items():
        new[CID][k] = v
    if json.dumps(new, ensure_ascii=False, indent=2).encode("utf-8") == \
            json.dumps(old, ensure_ascii=False, indent=2).encode("utf-8"):
        raise SystemExit("无差异")

    if not args.apply:
        print("[dry-run] 仅 storeradar %d 个字段将改写" % len(PATCH))
        return 0

    os.makedirs(os.path.join(ROOT, "tmp"), exist_ok=True)
    shutil.copy2(DRAFT, os.path.join(ROOT, "tmp", BAK))
    atomicio.write_text(DRAFT, json.dumps(new, ensure_ascii=False, indent=2))
    after = _load()
    for k in PATCH:
        if after[CID][k] != PATCH[k]:
            raise SystemExit("FAIL：写后 %s 不符" % k)
    print("OK：storeradar 正文门面改 last_30d，备份 tmp/%s" % BAK)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
