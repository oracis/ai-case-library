#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""一次性：修正 2026-12-01 入库 10 条草稿的两处口径问题。

1) polifly：台账 metric_note 明确裁定「页面 Current MRR $326,619 偏高机制未说明，
   只作平台展示快照注记，不作为当前稳定经常性收入引用」；门面口径应为近 30 天
   收入 $72,286。草稿却把 MRR $326,619 当门面，还写了基于它算的客单价 $113.02。
   → 改 one_liner / what_it_does / how_it_makes_money / why_it_works 里的相关表述，
     保留 $72,286 / $72,073 / 2,890 / $39 / 71.5% / 413.8% / 65% 等素材数字。
2) vsub：why_it_works 里模型自算「转化率约 0.036%」（500000 自述用户 ÷ 180 订阅），
   触发守卫「出现素材里没有的数字 0.04」。→ 删掉自算数字，保留定性表述。

只改 tmp/draft_text.json 这两个草稿的指定字段，不动其他 8 条、不动暂存元字段
（_problems / _needs_human 由 revalidate 重算）。带备份 + 写后回读 + 幂等。
"""
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import atomicio  # noqa: E402

DRAFTS = os.path.join(ROOT, "tmp", "draft_text.json")

POLIFLY = {
    "one_liner": "Polifly 靠 AI 分析预测市场，近 30 天收入 $72,286，2890 个活跃订阅，成立不到一年。",
    "what_it_does": (
        "Polifly 是一个面向预测市场交易者的 AI 分析工具，2026 年 4 月 21 日上线。"
        "产品提供边缘检测、鲸鱼追踪、跟单交易和每日推荐。档案自述团队规模 2-5 人，"
        "融资方式为自筹。当前活跃订阅数为 2890，近 30 天收入 $72,286。"
        "页面另展示 Current MRR $326,619，与订阅数和近 30 天收入均差距较大，"
        "原文未说明偏高机制，只作平台展示快照注记，不作稳定经常性收入引用。"
    ),
    "how_it_makes_money": (
        "采用首周 $1、之后 $39/月的定价策略。近 30 天收入 $72,286，"
        "累计收入 $244,849；页面标注挂牌 $2,000,000、倍数 2.3x，"
        "按近 30 天收入年化精算约 2.31x，要价不等于收入。"
    ),
}

POLIFLY_WHY = [
    "首周 $1 的低价策略（档案自述定价）降低了交易者的尝试门槛，使 2890 个活跃订阅能在短时间内积累。",
    "近 30 天收入增速 71.5% 与页面展示的 MRR 增速 413.8% 存在口径差异，前者更适合作为增长口径；MRR 偏高机制原文未说明，不推断成因。",
    "毛利率 65%（TrustMRR 缓存快照）表明 AI 分析工具的边际成本较低。",
]

POLIFLY_PLAYBOOK = [
    "用首周 $1 的超低价作为获客钩子，快速积累初始用户基数。",
    "将 AI 分析结果包装成具体的交易信号（如每日推荐、鲸鱼追踪），而非抽象的数据看板。",
    "保持高毛利率（65%），把公开数据的整理与解读做成可付费的信号产品。",
]

VSUB_WHY_FIX = (
    "档案自述用户数 500,000，活跃订阅数仅 180——两者口径不同（前者为累计注册、"
    "后者为付费订阅），不能相除当作转化率，只说明免费入口与付费转化之间存在巨大漏斗。"
)


def main():
    apply = "--go" in sys.argv
    data = atomicio.read_json(DRAFTS)

    p = data.get("polifly")
    v = data.get("vsub")
    if not p or not v:
        raise SystemExit("polifly / vsub not found in draft store")

    changed = []
    for k, val in POLIFLY.items():
        if p.get(k) != val:
            changed.append("polifly.%s" % k)
    if p.get("why_it_works") != POLIFLY_WHY:
        changed.append("polifly.why_it_works")
    if p.get("playbook") != POLIFLY_PLAYBOOK:
        changed.append("polifly.playbook")
    vsub_target = None
    for i, line in enumerate(v.get("why_it_works") or []):
        if "0.036%" in line or "转化率约" in line:
            vsub_target = i
            break
    if vsub_target is None and "0.036%" not in json.dumps(v, ensure_ascii=False):
        print("vsub already clean (no computed conversion rate)")
    else:
        changed.append("vsub.why_it_works[%s]" % vsub_target)

    print("fields to change:", changed)
    if not changed:
        print("ALREADY CORRECT — nothing to do")
        return
    if not apply:
        print("DRY RUN")
        return

    bak = DRAFTS + ".bak-caliber-20261201"
    shutil.copy2(DRAFTS, bak)
    print("backup ->", bak)

    p.update(POLIFLY)
    p["why_it_works"] = list(POLIFLY_WHY)
    p["playbook"] = list(POLIFLY_PLAYBOOK)
    if vsub_target is not None:
        v["why_it_works"][vsub_target] = VSUB_WHY_FIX

    atomicio.write_json(DRAFTS, data, indent=1)

    # 回读
    after = atomicio.read_json(DRAFTS)
    assert after["polifly"]["one_liner"] == POLIFLY["one_liner"]
    assert after["polifly"]["why_it_works"] == POLIFLY_WHY
    assert "0.036%" not in json.dumps(after["vsub"], ensure_ascii=False)
    assert len(after) == len(data)
    print("OK: %d drafts unchanged count, polifly+vsub fixed" % len(after))


if __name__ == "__main__":
    main()
