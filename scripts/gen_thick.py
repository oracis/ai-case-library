#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""薄稿自动扩写成厚稿（2026-12-13 用户：「没精力写稿，就调用大模型自动扩充，人工不参与」）。

背景：gen_platform_md.render() 是纯数据驱动，615 个 case 输出中位数 708 字、
无一过 2000 —— 过去只能靠人工深度改写。本模块接项目现成的免 key LLM 链路
（ai_verify.llm，多端点降级），把 render() 的骨架按平台调性扩写到 2000+ 字，
全程无人参与。

🚨 三道守卫（缺一不可，全部确定性代码判，不交给模型自觉）：
  1. 数字守卫：扩写正文里的每个数字都必须来自 case 素材（复用 draft_case_text
     的抽数口径）—— 不许编数字，这是「每个数字都核过」的底线。
  2. 用户硬红线：快照时点 / 支付网关直读 / 是快照而不是现值 / verification= /
     数据时点 / 自编日期断言 —— 命中即判废稿重生成（用户明确「这类话都不要
     出现在文章里」）。
  3. 措辞 scrub：复用 draft_case_text.SCRUB_RULES 洗掉「已验证收入」等强断言，
     洗完再过一遍红线复检。
扩写完仍要过 gen_platform_md.guard_thickness() 的最终字数闸才落盘。

不调 LLM 的纯离线路径由 gen_platform_md --no-llm 保留（薄稿照旧拒绝）。
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import platform_tone as TONE        # noqa: E402  平台调性单一源
import ai_verify as A               # noqa: E402  免 key LLM 链路（延迟到调用时才真连）
import draft_case_text as DCT       # noqa: E402  数字抽取 / 措辞 scrub 单一源

MIN_EACH = 520          # 每个 section 正文的最小字数（4 节 → 2000+）
MAX_ATTEMPTS = 2        # 不够厚 / 踩红线时最多重试次数

# 🚨 平台调性模板的 closing 有几条自带「数字是带时点的快照，不是现值」（cnblogs）、
#    「数字是快照，引用带时点」（aliyun）——正文是模型写的、干净，但拼上模板收尾
#    后整篇就踩了用户硬红线（端到端落盘实测抓到）。这些是存量模板文字，不在这轮改
#    platform_tone 的范围，所以在组装时对踩线的 closing 换成等价的安全收尾：意思不变
#    （数字以公开记录为准、引用前回源核），但不出现来源/快照元叙述。
SAFE_CLOSING = "以上是这个案例的形态与边界，具体数字以公开记录为准，引用前建议回源核对。"

SYSTEM = """你是一个小型海外互联网生意案例库的撰稿人，按指定平台的调性把一个案例改写成一篇够厚的中文正文。

【铁律，违反任何一条都是废稿】
1. 只用【素材】里的事实。素材里没有的（创始人姓名、团队人数、融资、成立时间、
   用户数、内部技术实现）一律写「未公开」，绝不用你的先验知识补。
2. 绝不编数字。正文里出现的每一个数字，都必须能在【素材】里逐字找到。
   不要做除法、乘 12 年化、估算百分比；客单价素材给了就原样引用，没给就写「未公开」。
3. 绝不写数据来源/时点的说明段。下面这些词和句式一个都不许出现：
   「快照时点」「支付网关直读」「直读数据为」「是快照而不是现值」「数据时点」
   「verification=」「截至某年月日」「收入由支付网关」。数字是什么口径（MRR / 近 30 天
   收入 / 累计 / 档案自述）直接陈述即可，不要解释它是怎么来的、是不是快照。
4. 不写空话套话：「前景广阔」「增长迅猛」「极具潜力」「赋能」「一站式」「颠覆」
   「解决痛点」「面向广泛用户」「有机增长」一律不许出现。
5. 每一节都要有实质判断：一个来自素材的具体事实 + 一句「为什么这个事实会导出这个结果」
   的机制解释。只把素材复述一遍不算。
6. 全部输出简体中文。不要 markdown 代码块，不要解释，只输出要求的 JSON。

【输出格式】严格 JSON，不要任何额外文字：
{
  "bodies": ["第一节正文", "第二节正文", "第三节正文", "第四节正文"]
}
bodies 数组长度、顺序必须与【各节标题】一一对应；每个字符串是**该节的正文**（不要在里面
重复写小标题）。每个字符串至少 550 个汉字，写得具体、有判断、有机制解释，不要靠重复凑字。
"""


def source_text(case):
    """把 case 的真实字段摊成一张素材卡——只给事实，不给来源断言。

    刻意不写「快照/直读/verification」这些标签（历史坑：模型会照抄进正文），
    口径用中性说法（「当前 MRR」「近 30 天收入」「累计」）。
    """
    def g(k):
        v = case.get(k)
        return v if v not in (None, "", 0) else "未公开"

    lines = [
        "产品名：%s" % g("name"),
        "一句话定位：%s" % g("one_liner"),
        "它做什么：%s" % g("what_it_does"),
        "怎么赚钱：%s" % g("how_it_makes_money"),
        "核心判断：%s" % g("verdict"),
    ]
    m = case.get("metrics") or {}
    for k, label in (("headline", "主指标"), ("growth", "增长"),
                     ("subscriptions", "订阅数"), ("customers", "客户数")):
        if m.get(k) not in (None, "", 0):
            lines.append("%s：%s" % (label, m[k]))
    for k, label in (("why_it_works", "为什么能成立"), ("playbook", "可复用的做法"),
                     ("uncertain", "尚未公开的关键事实")):
        v = case.get(k)
        if isinstance(v, list) and v:
            lines.append("%s：" % label)
            lines += ["- %s" % x for x in v if x]
    return "\n".join(lines)


def allowed_numbers(case):
    """素材里出现过的数字集合（与 draft_case_text.extract_numbers 同口径）。"""
    return DCT.extract_numbers(json.dumps(case, ensure_ascii=False, default=str))


def user_prompt(platform, case, headings, thin_body, attempt, prev_n):
    pr = TONE.profile(platform)
    secs = "\n".join("%d. %s" % (i + 1, h) for i, h in enumerate(headings))
    extra = ""
    if attempt > 1:
        extra = ("\n⚠ 上一次扩写正文只有 %d 字，不够厚。这次每个 section 写满 "
                 "600 字以上，用更多具体事实和机制解释，不要重复同一句话。" % prev_n)
    return (
        "【平台】%s（%s）\n"
        "【文风】%s\n"
        "【素材】\n%s\n\n"
        "【各节标题（bodies 必须按此顺序、此长度）】\n%s\n\n"
        "【纯数据骨架（仅作结构参考，不要照抄它，要写厚）】\n%s\n%s"
        % (platform, pr.get("label", platform), pr.get("voice", ""),
           source_text(case), secs, thin_body[:800], extra)
    )


def _parse_bodies(raw, n_sections):
    obj = A.extract_json(raw)
    bodies = obj.get("bodies") if isinstance(obj, dict) else None
    if not isinstance(bodies, list):
        return None
    bodies = [str(x or "").strip() for x in bodies]
    if len(bodies) != n_sections or any(not b for b in bodies):
        return None
    return bodies


def _scrub(text):
    """复用 draft_case_text 的确定性措辞清洗，再复检硬红线。"""
    # SCRUB_RULES 是 (pattern, repl) 列表，逐条替换
    for pat, repl in DCT.SCRUB_RULES:
        text = re.sub(pat, repl, text)
    return text


def check_hard_red(text):
    """命中用户硬红线返回证据串，干净返回 None。

    判据委托 meta_scrub 单一源（2026-12-13 改）：不再各写一套 HARD_RED。
    """
    import meta_scrub as MS
    hits = MS.scan(text)
    return hits[0] if hits else None


def check_numbers(text, case):
    """扩写正文出现素材里没有的数字 → 返回凭空数字列表；干净返回空列表。"""
    allowed = allowed_numbers(case)
    got = DCT.extract_numbers(text)
    return sorted(v for v in got
                  if not any(abs(v - a) < 0.011 for a in allowed))


def assemble(platform, case, bodies):
    """用平台调性模板 + LLM 扩写的各节正文，拼成完整 markdown。

    opening / 标题 / 小标题 / closing 全部来自 TONE 单一源（调性不交给模型），
    只有正文 sections 用模型扩写的结果。
    """
    pr = TONE.profile(platform)
    ctx = {
        "name": case.get("name") or case.get("id"),
        "verdict": (case.get("verdict") or case.get("one_liner") or "").strip(),
        "what": str(case.get("what_it_does") or case.get("one_liner") or ""),
        "what_short": re.split(r"[。！？]", str(case.get("what_it_does") or ""))[0][:60],
        "money": str(case.get("how_it_makes_money") or ""),
        "metric": str((case.get("metrics") or {}).get("headline") or "未公开可核验的收入数字"),
        "playbook": str(case.get("playbook") or ""),
        "why": str(case.get("why_it_works") or case.get("verdict") or ""),
    }
    # 标题用 gen_platform_md.make_title（已过平台上限/破折号/金额闸）
    import gen_platform_md as GM
    lines = ["# %s" % GM.make_title(case, money=True, platform=platform), ""]
    lines += [pr["opening"].format(**ctx), ""]
    for (heading, _key), body in zip(pr["sections"], bodies):
        lines += ["## %s" % re.sub(r"\{.*?\}", "", heading).strip(), "", body, ""]
    closing = pr["closing"].format(**ctx)
    if check_hard_red(closing):      # 模板收尾自带红线词 → 换安全收尾
        closing = SAFE_CLOSING
    lines += [closing, ""]
    txt = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip() + "\n"
    if platform == "csdn":
        txt = GM.webfix(txt)
    return txt


def tone_report(platform, case, md):
    """对最终成稿做调性体检，返回 (issues, html_comment)。

    结果写成仅写稿人可见的 HTML 注释（沿用草稿里「核对用来源」注释的惯例），
    不污染正文：body_char_count 剥注释、meta_scrub.scan 忽略注释，
    所以不影响厚度闸、不触发红线闸。
    """
    import gen_platform_md as GM
    title = GM.make_title(case, money=True, platform=platform)
    issues = TONE.tone_issues(platform, title, md)
    if issues:
        detail = "；".join(issues)
        comment = "<!-- 调性体检：命中 %d 项（%s） -->" % (len(issues), detail)
    else:
        comment = "<!-- 调性体检：通过（%s，硬禁忌 0 项） -->" % platform
    return issues, comment


def expand_with_llm(platform, case, thin_md, llm=None):
    """把薄稿按平台调性扩写成厚稿。返回 (thick_md, info)；失败 thick_md=None。

    `llm` 可注入（单测用）；默认用 ai_verify.llm（延迟绑定，便于 mock）。
    """
    import gen_platform_md as GM
    fn = llm or A.llm
    pr = TONE.profile(platform)
    headings = [re.sub(r"\{.*?\}", "", h).strip() for h, _ in pr["sections"]]
    thin_body = re.sub(r"^\s*#{1,6}\s+.*$", "", thin_md or "", flags=re.M)
    prev_n = 0
    for attempt in range(1, MAX_ATTEMPTS + 1):
        prompt = user_prompt(platform, case, headings, thin_body, attempt, prev_n)
        try:
            raw = fn([{"role": "system", "content": SYSTEM},
                      {"role": "user", "content": prompt}],
                     temperature=0.35, max_tokens=9000)
        except Exception as e:
            return None, {"error": "LLM 调用失败：%s" % e, "attempt": attempt}
        bodies = _parse_bodies(raw, len(headings))
        if bodies is None:
            return None, {"error": "LLM 输出格式不符（bodies 数量/内容不对）",
                          "attempt": attempt}
        # ① 措辞 scrub（确定性，draft_case_text.SCRUB_RULES）
        bodies = [_scrub(b) for b in bodies]
        # ② 用户硬红线：碰见就改掉（单一源 meta_scrub.scrub），不是废稿重试。
        #    数字守卫（③）仍独立——编数字不能被"改措辞"掩盖，必须重试。
        import meta_scrub as MS
        scrubbed = []
        scrub_hits = 0
        for b in bodies:
            cb, h = MS.scrub(b)
            scrubbed.append(cb)
            scrub_hits += h
        bodies = scrubbed
        joined = "\n".join(bodies)
        # ③ 数字守卫（编数字即废稿重试）
        ghosts = check_numbers(joined, case)
        if ghosts:
            if attempt == MAX_ATTEMPTS:
                return None, {"error": "扩写正文出现素材里没有的数字：%s"
                              % ", ".join("%g" % g for g in ghosts[:6]),
                              "attempt": attempt}
            prev_n = GM.body_char_count(joined)
            continue
        # ④ 先验扩写字数（不够就重试，别浪费去AI味那次调用）
        md0 = assemble(platform, case, bodies)
        n0 = GM.body_char_count(md0)
        if n0 < GM.MIN_THICK_CHARS:
            prev_n = n0
            if attempt == MAX_ATTEMPTS:
                return None, {"error": "扩写后正文仅 %d 字 < %d" % (n0, GM.MIN_THICK_CHARS),
                              "attempt": attempt, "chars": n0}
            continue
        # ⑤ 去 AI 味（第二次 LLM 调用，文风润色；守卫失败自动回退原文）。
        #    这是增强步骤——不能把已合格的厚稿搞没，所以 de_ai 返回 None 时用原 bodies。
        deai_info = {}
        try:
            import de_ai as DA
            new_bodies, deai_info = DA.de_ai(platform, case, bodies, llm=fn,
                                             min_chars=GM.MIN_THICK_CHARS)
            if new_bodies:
                md_candidate = assemble(platform, case, new_bodies)
                if GM.body_char_count(md_candidate) >= GM.MIN_THICK_CHARS:
                    bodies = new_bodies                 # 去AI味后仍够厚 → 采用
                else:
                    deai_info = {"deai": "skip", "reason": "去AI味后变薄，回退原文"}
        except Exception as e:                       # 去AI味模块异常也不阻断
            deai_info = {"deai": "skip", "reason": "模块异常：%s" % e}
        md = assemble(platform, case, bodies)
        # ⑥ 成稿全文兜底：模板 opening/closing 万一有红线词，统一走 meta_scrub 改掉
        md, h2 = MS.scrub(md)
        scrub_hits += h2
        n = GM.body_char_count(md)
        if n < GM.MIN_THICK_CHARS:                    # meta_scrub 删字后仍须够厚
            prev_n = n
            if attempt == MAX_ATTEMPTS:
                return None, {"error": "清洗后正文仅 %d 字 < %d" % (n, GM.MIN_THICK_CHARS),
                              "attempt": attempt, "chars": n}
            continue
        # ⑦ 调性体检结果写进成稿：标题旁 + 文末各附一份 HTML 注释
        #    （走 GM.ensure_tone_comments 单一源，幂等复位，不重复）。
        #    仅写稿人可见，不污染正文、不影响字数/红线闸。
        issues, _cmt = tone_report(platform, case, md)
        md = GM.ensure_tone_comments(platform, case, md)
        return md, {"ok": True, "chars": n, "attempt": attempt,
                    "scrubbed": scrub_hits, "deai": deai_info.get("deai", "skip"),
                    "tone_issues": issues,
                    "endpoint": dict(A.LAST_ENDPOINT)}
    return None, {"error": "扩写未收敛", "attempt": MAX_ATTEMPTS}


if __name__ == "__main__":
    # 手动冒烟：python -X utf8 scripts/gen_thick.py <case_id> <platform>
    cid = sys.argv[1] if len(sys.argv) > 1 else "advanced-gsc-mcp"
    plat = sys.argv[2] if len(sys.argv) > 2 else "cnblogs"
    import gen_platform_md as GM
    c = GM.load_cases().get(cid)
    if not c:
        print("未知 case:", cid)
        sys.exit(2)
    md, info = expand_with_llm(plat, c, GM.render(plat, c))
    print("INFO:", json.dumps(info, ensure_ascii=False))
    if md:
        print("字数:", GM.body_char_count(md))
        print(md[:500])
