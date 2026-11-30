#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读扫描《43 个可复制的 AI 产品》的金额口径（2026-11-30）。

判据：
  1. 展示金额必须能在该条 metrics（mrr / last_30d_revenue / arr / annual_revenue）
     或官网公开页「关键数字」/ metric_note 里逐字找到同值；
  2. 展示标签必须与可用证据同口径：MRR 只能来自 metrics.mrr；
     近 30 天只能来自 last_30d_revenue；ARR/年营收只能来自 arr/annual_revenue
     或 note 里明确写出的年化数；note 明说「撑不到 MRR / 折算值 / 非 MRR」时
     不许标 MRR；
  3. 「未披露」只允许在没有任何可用金额字段时出现；挂牌数字不自洽时必须写
     「未采信」并给出原因。

公开页是站内核对锚点（case.ydtgo.top/case/<id>.html），不是独立第三方证据；
金额绝对值仍以 case 库的 metrics / note 为准。

退出码：0 全部通过；1 发现待裁定项；2 证据缺失（公开页不存在或读不出主指标）。

用法::
    python scripts/_oneoff/audit_repro43_caliber_20261130.py
"""
import html
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "scripts", "_oneoff"))

import case_store as CS  # noqa: E402
import make_repro43_20261130 as G  # noqa: E402  (import 即打上展示层补丁)
import make_repro31 as M  # noqa: E402

DIMS = [k for k, _ in M.DIMS]
EXPECTED = 43


def public_main(cid):
    p = os.path.join(ROOT, "public", "case", cid + ".html")
    if not os.path.isfile(p):
        return None
    s = open(p, encoding="utf-8").read()
    m = re.search(r'<div class="k">主指标</div><div class="v mono">(.*?)</div>', s, re.S)
    if not m:
        return None
    return html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip()


def tokens(s):
    """$17.0M / $440K / $1,345 -> 17000000 / 440000 / 1345"""
    out = []
    for raw in re.findall(r"\$[\d,]+(?:\.\d+)?\s*[KMB]?", s or ""):
        t = raw.lstrip("$").replace(",", "").replace(" ", "")
        mult = {"K": 1e3, "M": 1e6, "B": 1e9}.get(t[-1].upper(), 1)
        if mult != 1:
            t = t[:-1]
        try:
            out.append(float(t) * mult)
        except ValueError:
            pass
    return out


def close(a, b):
    return abs(a - b) <= max(2.0, 0.03 * max(abs(a), abs(b)))


def check_one(c, main_txt):
    """返回 (rev, label, problems, info)；抽成函数便于负例注入验证。"""
    m = c.get("metrics") or {}
    note = m.get("metric_note") or ""
    rev, label = M.revenue_block(c)
    corrections = " ".join(str(x.get("truth") or "")
                           for x in (c.get("corrections") or []) if isinstance(x, dict))
    hay = " %s | %s | %s | %s " % (main_txt, note, m.get("headline") or "", corrections)
    numbers = [m[k] for k in ("mrr", "last_30d_revenue", "arr", "annual_revenue")
               if isinstance(m.get(k), (int, float)) and m[k]]
    problems = []

    # 1) 金额必须可溯源
    shown = tokens(rev)
    if shown and not all(any(close(v, ref) for ref in numbers + tokens(hay))
                         for v in shown):
        problems.append("金额 %s 在 metrics / 公开页 / note 都找不到同值" % rev)

    # 2) 标签与证据同口径
    contradiction = re.search(r"撑不到 MRR|不是独立观测的 MRR|非 MRR|折算值|不是独立 MRR", note)
    if rev.startswith("MRR"):
        if not m.get("mrr") or c.get("caliber") not in (None, "mrr"):
            problems.append("标 MRR 但 metrics.mrr / caliber=mrr 不成立")
        if m.get("caliber") not in (None, "mrr"):
            problems.append("标 MRR 但 metrics.caliber=%s" % m["caliber"])
        if contradiction:
            problems.append("note 明说不是 MRR：%s" % contradiction.group(0))
    elif rev.startswith("近 30 天"):
        if not m.get("last_30d_revenue"):
            problems.append("标近 30 天但没有 last_30d_revenue")
    elif "ARR" in rev or "年化" in rev or "营收" in rev:
        if not m.get("arr") and not m.get("annual_revenue") and not re.search(r"ARR|营收", hay):
            problems.append("标年化/营收但指标与 note 都没写")
    elif "口径待核" in rev:
        # campfire 类：公开页 headline 自己把月收入写成 MRR，必须只认 note 的核验结论。
        # ① 三条否定证据要齐；② 金额要由 note 的 ¥金额 + 汇率独立算出，不能只靠
        # metrics.mrr 自证（那是被否定的字段）；③ 标签不许出现肯定式 MRR/经常性收入。
        need = (r"口径待核", r"撑不到 MRR", r"未标统计时点",
                r"未定义[「\"]?经常性", r"仅见聚合站转述")
        missing_ev = [p for p in need if not re.search(p, note)]
        if missing_ev:
            problems.append("写口径待核但 note 缺证据：%s" % "、".join(missing_ev))
        yen = re.search(r"¥([\d,.]+)万", note)
        rate = re.search(r"汇率\s*([\d.]+)", note)
        derived = None
        if yen and rate:
            try:
                derived = float(yen.group(1).replace(",", "")) * 10000 / float(rate.group(1))
            except ValueError:
                pass
        if derived is None or not any(close(v, derived) for v in shown):
            problems.append("口径待核金额 %s 与 note 的 ¥金额÷汇率 %.0f 对不上" % (rev, derived or 0))
        banned = [p for p in ("MRR", "月经常性收入", "经常性收入") if p in label]
        if banned:
            problems.append("口径待核标签出现肯定式口径：%s" % "、".join(banned))
        if "转述" not in label or not re.search(r"未标时点|未定义经常性", label):
            problems.append("口径待核标签没写清转述/未标时点/未定义经常性")
    elif rev in ("未披露", "未采信"):
        if rev == "未披露" and numbers:
            problems.append("写未披露，但 metrics 有金额 %s" % numbers)
        if rev == "未采信" and not re.search(r"不自洽|不符|不能自洽", note + hay):
            problems.append("写未采信，但 note 没有不自洽理由")
    else:
        problems.append("无法识别的金额展示：%s" % rev)

    # 3) 公开页 headline 与库 caliber 不一致 ≠ 展示错；只记 INFO
    info = ""
    if main_txt.startswith("近 30 天") and rev.startswith("MRR"):
        info = " [INFO 公开页 headline 用近 30 天，库 caliber=mrr，展示按库口径]"
    elif main_txt.startswith(("ARR", "约 $", "$")) and rev in ("未披露", "未采信"):
        info = " [INFO 公开页 headline 有挂牌/年化数，本条按 note 不采信]"
    elif "口径待核" in rev and c.get("caliber") == "mrr":
        info = " [INFO 库 caliber=mrr，但 note 已否定 MRR，展示按 note 去标签]"
    elif c.get("id") == "campfire" and rev.startswith("ARR"):
        info = " [INFO 11-30 回源：来源页写『月收入 ¥28万 · ARR÷12』，库 note 仍记 ¥336万月收入，待回源]"
    return rev, label, problems, info


def main():
    data = CS.load_cases()
    cases = data["cases"] if isinstance(data, dict) else data
    picked = [c for c in cases
              if isinstance(c.get("replicability"), dict)
              and all(isinstance(c["replicability"].get(k), (int, float))
                      and c["replicability"][k] >= 3 for k in DIMS)]
    if len(picked) != EXPECTED:
        print("FAIL 四维全绿 %d 条 != 预期 %d 条，库已变化" % (len(picked), EXPECTED))
        return 2

    fails, missing = [], []
    for i, c in enumerate(picked, 1):
        cid = c.get("id")
        main_txt = public_main(cid)
        if main_txt is None:
            missing.append(cid)
            print("%2d %-46s NO-PUBLIC-PAGE" % (i, cid))
            continue
        rev, label, problems, info = check_one(c, main_txt)

        if problems:
            fails.append((cid, problems))
            flag = "FAIL"
        else:
            flag = "OK  "
        print("%2d %-46s %s %-28s %-32s%s" % (i, cid, flag, rev, label[:30], info))
        for p in problems:
            print("      ↳ " + p)

    print("\n汇总：通过 %d / FAIL %d / 缺公开页 %d" % (len(picked) - len(fails) - len(missing),
                                                  len(fails), len(missing)))
    if fails:
        print("FAIL 清单：" + ", ".join(x[0] for x in fails))
    if missing:
        print("缺公开页：" + ", ".join(missing))
    if missing:
        return 2
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
