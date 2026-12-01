#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按当前库重跑《43 个可复制的 AI 产品》HTML 母版（2026-11-30）。

复用 `scripts/make_repro31.py` 的全部筛选 / 卡片 / 风险逻辑与 CSS，只做三件事：
  1. 补 12 条新增 case 的 TIER / ANGLE / HOOK 手工映射（**不编收入数字**）；
  2. 封面 / 页脚数字动态化（案例池、四维全绿、Stripe 直读、反例、日期）；
  3. 输出到新目录 `out/repro43/`，**不覆盖原 31 条版**。

判据与 31 条版完全一致：replicability 四维（tech/distribution/capital/timing）
全部 >= 3；入选后按分层（A/B/C）+ 四维总分 + MRR 排序展示，不按收入筛选。
经济口径沿用原脚本：金额直接读 metrics，不换算、不再计算、不年化。

用法::
    python scripts/_oneoff/make_repro43_20261130.py
"""
import datetime
import html
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import make_repro31 as M  # noqa: E402
import case_store as CS  # noqa: E402

OUT_DIR = os.path.join(ROOT, "out", "repro43")
FILENAME = "43个可复制的AI产品.html"
COUNT = 43

# ---------------------------------------------------------------- 补映射
# 分层口径与原 TIER 一致：A <$10k/月个人可抄 / B $10k–$100k / C >$100k 或无法核验
M.TIER.update({
    "campfire": "C",  # 页面自述 MRR 规模大、partial，归 C 做参照
    "a-decent-text-to-image-model-trained-for-20k-apache-2-0-weights": "C",  # 未披露
    "citron-app": "A",
    "dropapost": "A",
    "stat-ai": "B",
    "conductor": "B",
    "changelogfy": "A",
    "ryn-vpn": "A",
    "build-concierge": "C",  # 页面自述规模大、partial
    "fyxer": "C",            # 未披露，只有第三方转述 ARR
    "rosie": "C",            # 未披露，只有第三方转述 ARR
    "sandra-ai": "C",        # 未披露，caliber=annual 不是当期
})

# 抄的切口：编辑判断，不写收入数字
M.ANGLE.update({
    "campfire": "把月结天数这种客户内部已有的痛苦指标当 ROI，卖替代而不是卖功能",
    "a-decent-text-to-image-model-trained-for-20k-apache-2-0-weights": "小团队从底层训练模型，卖开放权重而不是成品工具",
    "citron-app": "把短视频里的菜谱变成可搜索、可下单的清单，多语言是壁垒",
    "dropapost": "多品牌多平台全法语的组合，做通用工具不肯做的本地化",
    "stat-ai": "只做赛前要看的那一条结论，用周订阅接住临时需求",
    "conductor": "卖的不是 API，是把 QuickBooks 集成一次接好",
    "changelogfy": "反馈、排期、更新日志闭环，从产品经理社区切入",
    "ryn-vpn": "技术不是壁垒，本地化服务器与渠道才是",
    "build-concierge": "卖「活被干了」而不是「数据被看见了」，垂直行业才肯付钱",
    "fyxer": "主动限制 AI 权限，只起草不代发，把信任成本砍掉",
    "rosie": "定价低到不用开会，注册到上线只要几分钟",
    "sandra-ai": "把漏接电话换算成具体金额，再谈产品",
})

# 为什么值得看一眼：一句话，不含收入数字
M.HOOK.update({
    "campfire": "替代 NetSuite 这类产品，客户搜的是「替换」——需求是搜索型的，获客靠意图而不是教育。",
    "a-decent-text-to-image-model-trained-for-20k-apache-2-0-weights":
        "素材只有官网一页，连定价和收入都没有——留着它，是为了让「四维全绿」的边界看得见：不是每一条都能抄出钱。",
    "citron-app": "短视频菜谱赛道拥挤，多语言和购物清单是它把流量变留存的那一刀。",
    "dropapost": "形态最容易被抄，护城河全在法语客户与代理商渠道上。",
    "stat-ai": "收入结构健康，但变现挂在体育分析上——国内没有合法下注场景，不能直接搬。",
    "conductor": "卖的不是接口，是把 QuickBooks 集成做完的那件事。",
    "changelogfy": "产品形态成熟但市场偏小，客户数说明替代方案不少。",
    "ryn-vpn": "红海品类，技术成熟，法规和渠道才是真门槛。",
    "build-concierge": "没给工地老板再加一个 dashboard，而是把电话接起来、工单开出来。",
    "fyxer": "在「AI 会不会乱说话」是最大障碍的品类里，主动交出控制权反而最安全。",
    "rosie": "定价就是获客：把「要不要试试」的决策成本压到接近零。",
    "sandra-ai": "不卖 AI，卖「你因为漏接电话亏掉的钱」。",
})

# ---------------------------------------------------------------- 展示层口径纠正
# 母版 revenue_block() 只看 metrics.mrr / last_30d_revenue，不看 caliber / note /
# arr / annual_revenue / REV_OVERRIDE 里的年化数，于是有两类错：
#   A. 把非 MRR 的数标成「月经常性收入」；
#   B. 库里明明有 ARR / 年营收，却显示「未披露」。
# 这里只在**展示层**纠正标签、不动库数据（口径裁定归代码）。每条数值/标签逐条对过
# case.ydtgo.top/case/<id>.html 的「关键数字」栏 + metrics.note（2026-11-30 全量 43 条扫描）：
#   · ryn-vpn         caliber=last_30d：公开页主指标近 30 天 $6,641，$5,371 是 MRR
#   · build-concierge caliber=arr：公开页主指标 ARR $2.0M，$166,964 是 ARR÷12 折算
#   · campfire       #262 发现 / #264 回源改库：howtomakemi.com/cases/campfire/
#                     现写「月收入 ¥28万 · ARR ÷ 12」⇒ ¥336万 = ARR≈$500K，不是月收入。
#                     库 caliber 已 mrr→arr、metrics.mrr→arr、note 已改写；
#                     仍只是聚合站转述、无一手链接 ⇒ verification 维持 partial。
#   · genius-ai      metrics.arr=$200M（官方通稿），$70 亿是支付流水不是收入
#   · nitra          metrics.arr=$33M（2025），$150M 只是 2026 目标
#   · fyxer/rosie    metrics.arr 是第三方转述的 ARR，不能当当期收入
#   · sandra-ai      metrics.annual_revenue 是估算年营收，月 run rate 是折算值
#   · uplinked-b-v   挂牌 $28K ÷ 收入 $2.4K ≈ 11.7x，与所称 1.0x 不符 → 不采信
DISPLAY_FIX = {
    "ryn-vpn": ("近 30 天 $6,641", "流水（非经常性）"),
    "build-concierge": ("ARR $2.0M", "年化运行率 · 月均 $166,964 折算，不是独立 MRR"),
    "campfire": ("ARR ≈$500K（¥336万）", "年化运行率 · 页面『月收入 ¥28万』实为 ARR÷12，聚合站转述"),
    "genius-ai": ("ARR 约 $200M", "年化收入（官方通稿）；$70 亿支付流水不是收入"),
    "nitra": ("ARR $33M（2025）", "年化运行率；2026 目标 $150M 未计入"),
    "fyxer": ("ARR ≈$17.0M（2025-08）", "年化运行率 · 聚合站转述，非当期收入"),
    "rosie": ("ARR ≈$1.0M（2025-08）", "年化运行率 · 第三方记录经聚合站转述"),
    "sandra-ai": ("2025 年营收 ≈$440K", "年度营收 · GetLatka 估算，非 MRR；月折算不是观测值"),
    "uplinked-b-v": ("未采信", "挂牌收入 $2.4K 与售价 $28K、倍数 1.0x 不自洽"),
}
_orig_revenue_block = M.revenue_block


def _revenue_block_fixed(c):
    cid = c.get("id")
    if cid in DISPLAY_FIX:
        return DISPLAY_FIX[cid]
    rev, label = _orig_revenue_block(c)
    # 未来新入库的年化案例：母版仍会报「未披露」，这里兜底但不编数字。
    if rev == "未披露":
        m = c.get("metrics") or {}
        if m.get("arr"):
            return "ARR " + M.money(m["arr"]), "年化运行率（非当期收入）"
        if m.get("annual_revenue"):
            return "年营收 " + M.money(m["annual_revenue"]), "年度营收（非 MRR）"
    return rev, label


M.revenue_block = _revenue_block_fixed

# 四维是 5 分制 4 维（满分 20）：官网公开页写「合计 14/20」。
# 母版 make_repro31.py:268 写死 `/16`，历史 31 条版里 Stan 18/16、Nitra 17/16
# 就已超分（11-30 同批修产物），43 条里 stan 18、nitra/campfire 17 同样。
# 只在展示层改分母，不动判据（仍每维 ≥3）。
_orig_card = M.card


def _card_fixed(c, idx):
    return re.sub(r"四维 (\d+)/16", r"四维 \1/20", _orig_card(c, idx))


M.card = _card_fixed

# CSS 从母版源码提取（唯一来源，避免两份 CSS 漂移）；f-string 的 {{ }} 还原为 { }
_src = open(M.__file__, encoding="utf-8").read()
CSS = re.search(r"<style>\n(.*?)\n</style>", _src, re.S).group(1)
CSS = CSS.replace("{{", "{").replace("}}", "}")


def build():
    data = CS.load_cases()
    cases = data["cases"] if isinstance(data, dict) else data
    dims = [k for k, _ in M.DIMS]
    picked = [
        c for c in cases
        if isinstance(c.get("replicability"), dict)
        and all(isinstance(c["replicability"].get(k), (int, float))
                and c["replicability"][k] >= 3 for k in dims)
    ]
    if len(picked) != COUNT:
        raise SystemExit("库已变化：四维全绿 %d 条 != 预期 %d 条，请人工复核后再生成"
                         % (len(picked), COUNT))
    picked.sort(key=lambda c: (-sum(c["replicability"][k] for k in dims),
                               -((c.get("metrics") or {}).get("mrr") or 0)))

    disp = [c for c in picked if c.get("id") != "meerkats-ai"]
    counter = [c for c in picked if c.get("id") == "meerkats-ai"]
    order = {"A": 0, "B": 1, "C": 2}
    disp.sort(key=lambda c: (
        order[M.TIER.get(c["id"], "C")],
        -sum(c["replicability"][k] for k in dims),
        -((c.get("metrics") or {}).get("mrr") or 0),
    ))
    num_of = {id(c): i for i, c in enumerate(disp, 1)}
    tiers = {"A": [], "B": [], "C": []}
    for c in disp:
        tiers[M.TIER.get(c.get("id"), "C")].append(c)

    rows = []
    for i, c in enumerate(disp, 1):
        rev, _ = M.revenue_block(c)
        r = c.get("replicability") or {}
        rows.append(
            "<tr><td class='c'>%d</td><td class='nm'>%s</td><td>%s</td><td class='rv'>%s</td>"
            "<td class='c'>%d</td><td>%s</td><td>%s</td></tr>" % (
                i, html.escape(M.clean_name(c.get("name"))),
                html.escape(c.get("category") or ""), html.escape(rev),
                sum(r.get(k, 0) for k in dims),
                html.escape(M.SHORT_V.get(c.get("verification"), "—")),
                html.escape(M.ANGLE.get(c.get("id"), ""))[:26],
            )
        )

    tier_meta = {
        "A": ("A 层 · 个人或两人就能起步",
              "收入量级在 $10,000/月以下，四维全绿。这一层是给「一个人 + 一个周末上线 MVP」"
              "看的：不需要融资、不需要团队，失败成本是一次周末。"),
        "B": ("B 层 · 需要小团队或持续投入",
              "$10,000–$100,000/月。模式已验证，但要做出来需要产品化投入（多端、支付、客服），"
              "建议先当副业跑通再决定要不要全职。"),
        "C": ("C 层 · 只做参照，不要模仿",
              "体量在 $100,000/月以上，或收入无法核验。这一层的价值是**定天花板和校准认知**："
              "看清「平台级」和「小生意」之间差的是什么。"),
    }

    def section(key):
        title, intro = tier_meta[key]
        body = "".join(M.card(c, num_of[id(c)]) for c in tiers[key])
        return ("<div class=\"tier\"><span class=\"tier-key\">%s</span><h2>%s</h2>"
                "<p>%s</p></div>\n%s" % (key, html.escape(title), intro, body))

    sA, sB, sC = section("A"), section("B"), section("C")

    counter_html = ""
    if counter:
        c = counter[0]
        corr = (c.get("corrections") or [{}])[0]
        rev, rev_label = M.revenue_block(c)
        total = sum((c.get("replicability") or {}).get(k, 0) for k in dims)
        vtxt, vcls = M.VERIFICATION.get(c.get("verification"), ("未知", "v-partial"))
        counter_html = f"""
<div class="tier"><span class="tier-key">!</span><h2>反例 · 一条我们特意留下的假数字</h2>
<p>这份东西如果只告诉你「什么能抄」，价值有限；它真正稀缺的地方是**告诉你什么不能信**。下面这条四维评分同样全绿，但我们核实不了它的收入——留着它，是因为它就是市面上大多数「月入 X 万」帖子的原型。</p></div>
<section class="card counter">
  <div class="card-head">
    <div class="num">{COUNT}</div>
    <div class="head-main"><h3>{html.escape(M.clean_name(c.get('name')))}</h3><div class="meta">营销工具 · 核验 {html.escape(vtxt)} · 四维 {total}/20</div></div>
    <div class="rev"><div class="rev-num">{html.escape(rev)}</div><div class="rev-label">流传的 MRR<span class="badge {vcls}">{html.escape(vtxt)}</span></div></div>
  </div>
  <p class="what">{html.escape(M.trim(c.get('what_it_does'), 220))}</p>
  <div class="risk"><b>核实结果</b> {html.escape(corr.get('truth') or '')}</div>
  <p class="what"><b>它教给你的事</b>：一个模式可以是对的，一个数字可以是查不到的，这两件事经常同时发生。判断一个案例值不值得信，只看一件事——**有没有支付网关的直读证据**。</p>
</section>"""

    stamp = datetime.date.today().isoformat()
    n_pool = len(cases)
    n_pick = len(picked)
    n_stripe = sum(1 for c in picked if c.get("verification") == "stripe")

    doc = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>{COUNT} 个可复制的 AI 产品</title>
<style>
{CSS}
</style></head>
<body><div class="page">

<div class="cover">
  <div class="kicker">万物解释者 · 案例库</div>
  <h1>{COUNT} 个可复制的<br>AI 产品</h1>
  <div class="rule"></div>
  <h2>从 {n_pool} 条海外真实案例里，筛出「技术、分发、资本、时机」<br>四项全部达标的 {n_pick} 条。<br>每条都带支付网关直读的收入，或者明确标注它没有。</h2>
  <div class="facts">
    <div><b>{n_pool}</b>条案例池</div>
    <div><b>{n_pick}</b>条四维全绿</div>
    <div><b>{n_stripe}</b>条 Stripe 直读</div>
    <div><b>{len(counter)}</b>条反例</div>
  </div>
</div>

<h2 class="sec">怎么用这份东西</h2>
<p class="lede">市面上的「月入十万」拆解，绝大多数有一个共同问题：数字没法验。这份东西反过来——先告诉你哪条能验、哪条不能，再谈能不能抄。</p>
<div class="note">
<b>四维评分</b>：技术（你能不能做出来，3 = 一个人一周内可跑通）· 分发（你能不能把货卖出去，3 = 不依赖人脉和投放预算）· 资本（需要多少钱起步，3 = 千元级）· 时机（窗口还在不在，3 = 现在进场不算晚）。<br>
<b>筛选口径</b>：四维全部 ≥ 3。不按收入排序，不按名气排序，不手工挑——条件写死，跑出来的就是这 {n_pick} 条。<br>
<b>收入口径</b>：MRR 是月经常性收入，近 30 天是流水（含一次性与用量），ARR 是年化运行率。<b>三者不能互换</b>，这份文件里每条都标了它用的是哪一种。<br>
<b>币种</b>：全文金额一律美元原值，<b>不做换算</b>——换算了就没法拿它去对着支付网关核。只给三个量级参照（按 $1 ≈ ¥7.2 粗算，仅表达量级）：$500/月 ≈ ¥3,600/月 · $1 万/月 ≈ ¥7.2 万/月 · $10 万/月 ≈ ¥72 万/月。<br>
<b>数据截止</b>：{stamp}。指标是采信时的快照，产品会涨会跌，别拿三个月后的现实来对这份快照。
</div>

<h2 class="sec">速查表</h2>
<table class="q">
<colgroup><col style="width:4%"><col style="width:16%"><col style="width:10%"><col style="width:16%"><col style="width:6%"><col style="width:11%"><col style="width:37%"></colgroup>
<tr><th>#</th><th>产品</th><th>类目</th><th>收入</th><th>四维</th><th>核验</th><th>抄的切口</th></tr>
{''.join(rows)}
</table>

{sA}
{sB}
{sC}
{counter_html}

<footer>
数据来源：万物解释者案例库（{n_pool} 条），收入数据经 TrustMRR 支付网关直读或官方披露，采信时间见各条标注。<br>
本文件为判读性资料，不构成投资建议；案例中的收入数字描述的是「别人做到了什么」，不代表「你也能做到」。<br>
版本 2.0 · {stamp} · 仅供购买者本人阅读
</footer>
</div></body></html>"""

    doc = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", doc)
    os.makedirs(OUT_DIR, exist_ok=True)
    p = os.path.join(OUT_DIR, FILENAME)
    with open(p, "w", encoding="utf-8") as f:
        f.write(doc)
    print("OK ->", p)
    print("案例池 %d / 四维全绿 %d / 正式卡片 %d / 反例 %d / Stripe 直读 %d"
          % (n_pool, n_pick, len(disp), len(counter), n_stripe))
    print("分层 A/B/C =", len(tiers["A"]), len(tiers["B"]), len(tiers["C"]))


if __name__ == "__main__":
    build()
