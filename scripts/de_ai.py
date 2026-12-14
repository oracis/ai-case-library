#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LLM 扩写后的「去 AI 味」步骤（2026-12-13 用户：「llm 扩写的，需要后面加一步，去 ai 味」）。

定位：这是扩写之后的**增强步骤**，不是必须步骤——失败/守卫不过就回退原文，
绝不把已经合格的厚稿搞没。复用项目对 AI 味的既有认知：
  · `draft_case_text.BAN_PHRASES` —— 空话套话词表；
  · `make_article.py` —— 「表单式前缀 / 等长编号骨架 / 缺第一人称在场感」是骨架级 AI 味；
  · `platform_tone` —— 各平台调性（随笔/工程向）单一源。

🚨 确定性守卫（不交给模型自觉）：
  1. 数字锁死：改写后的数字必须仍全部来自 case 素材（不编数字），且保留率 ≥ 80%
     （防止模型把「17 个订阅」润色成「少量订阅」，把事实密度润掉）；
  2. 来源元叙述：meta_scrub 单一源复检，命中即改掉；
  3. 厚度：改写后正文仍须 ≥ MIN_THICK_CHARS（删套话变薄则回退原文）；
  4. 结构：bodies 数量/顺序与输入一致，每节非空；
  5. 🚨 调性体检：改写后的成稿过 `platform_tone.tone_issues()`（平台硬禁忌：
     知乎导流、腾讯云商业拆解体裁、博客园转义 `$`、标题带金额/超长等）。
     采用「只拦新增」口径——改写**引入**了原文没有的调性问题才回退原文；
     原文已有的问题不归去AI味背锅（发布侧 publish_guard 另有闸）。任一不过 → 回退原文（step 失败不阻断发布）。
"""
import re

import ai_verify as A                    # noqa: E402  免 key LLM（与扩写同一链路）
import draft_case_text as DCT            # noqa: E402  空话词表 / 数字抽取单一源
import platform_tone as TONE             # noqa: E402  调性单一源

# 空话套话（复用 draft_case_text.BAN_PHRASES + 扩写常见的 AI 套语）
# 注意：「首先/其次/最后/不仅/而且/一方面」是正常中文连接词，不算 AI 味——
# 一刀切会误伤正常行文，也让观测指标失真。只收真正的空洞套话与填表腔。
AI_PHRASES = tuple(DCT.BAN_PHRASES) + (
    "值得注意的是", "显而易见", "总的来说", "综上所述", "总而言之",
    "不难看出", "由此可见", "这告诉我们", "这就是", "深度拆解", "保姆级",
    "换句话说", "赋能", "一站式", "抓手", "闭环思维", "底层逻辑",
)

SYSTEM = """你是一个中文科技案例库的文字编辑，专门把稿子里的「AI 味」改掉。

你会收到一篇稿子的各节正文。逐节改写，遵守：

【必须原样保留，一个字都不许改】
1. 所有数字：金额、百分比、日期、数量、订阅数——照抄原样，不许删、改、换算，
   也不许把阿拉伯数字写成中文数字（$301 不能写成「三百零一美元」）。
2. 所有事实判断、结论、专有名词、产品名。

【必须去掉的 AI 味】
1. 空话套话：赋能、一站式、颠覆、抓手、闭环、底层逻辑、深度拆解、保姆级、神器、
   前景广阔、增长迅猛、极具潜力、显著提升、解决痛点、面向广泛用户、有机增长、
   值得注意的是、显而易见、总的来说、综上所述、不难看出、由此可见。
2. 排比堆砌和过度对仗：连续几句结构一样、长度一样；「不是 X 是 Y」反复用。
3. 表单式前缀：「一句话：」「它是什么：」「怎么做：」「总结：」这类填表腔。
4. 空洞收尾：每节末尾「这就是…」「这告诉我们…」「由此可见…」。
5. 段落节奏：让句子长短错落——有的短句干脆，有的长句展开，别每句都一个长度一个腔调。

【文风】
平实、具体、有判断，像工程师在博客里记录观察，不像营销文案也不像教科书。
保留原稿指定的平台调性（第一人称随笔 / 工程分析等）。能删就删，别用新套话替换旧套话。

输出严格 JSON，不要任何额外文字：
{
  "bodies": ["第一节改后正文", "第二节改后正文", ...]
}
bodies 数组长度和顺序必须与输入完全一致；每个字符串是该节改后的正文（不含小标题）。
"""


def ai_smell(text):
    """返回 AI 味套话命中列表（去重保序）。空=干净。用于观测改进效果。"""
    out = []
    for p in AI_PHRASES:
        if p in (text or "") and p not in out:
            out.append(p)
    return out


def user_prompt(platform, bodies, headings):
    pr = TONE.profile(platform)
    parts = []
    for h, b in zip(headings, bodies):
        parts.append("【节】%s\n%s" % (h, b))
    return (
        "【平台】%s\n【文风】%s\n\n"
        "【各节正文（逐节改写，保持数组顺序与长度）】\n%s\n\n"
        "只输出 JSON：{\"bodies\":[...]}，每个字符串对应上面一节。"
        % (platform, pr.get("voice", ""), "\n\n".join(parts))
    )


def _parse(raw, n):
    obj = A.extract_json(raw)
    bodies = obj.get("bodies") if isinstance(obj, dict) else None
    if not isinstance(bodies, list) or len(bodies) != n:
        return None
    bodies = [str(x or "").strip() for x in bodies]
    return bodies if all(bodies) else None


def de_ai(platform, case, bodies, llm=None, min_chars=2000):
    """对扩写后的各节正文做去 AI 味改写。返回 (new_bodies, info)。

    `new_bodies` 为 None 表示失败/守卫不过，调用方应回退原文。
    """
    import gen_platform_md as GM
    import meta_scrub as MS
    fn = llm or A.llm
    headings = [re.sub(r"\{.*?\}", "", h).strip() for h, _ in TONE.profile(platform)["sections"]]
    before = ai_smell("\n".join(bodies))
    before_nums = DCT.extract_numbers("\n".join(bodies))
    try:
        raw = fn([{"role": "system", "content": SYSTEM},
                  {"role": "user", "content": user_prompt(platform, bodies, headings)}],
                 temperature=0.5, max_tokens=9000)
    except Exception as e:
        return None, {"deai": "skip", "reason": "LLM 调用失败：%s" % e}
    new = _parse(raw, len(bodies))
    if new is None:
        return None, {"deai": "skip", "reason": "输出 bodies 格式不符"}
    # ① 来源元叙述复检（单一源，碰见就改掉）
    new = [MS.scrub(b)[0] for b in new]
    joined = "\n".join(new)
    # ② 数字守卫：不编新数字 + 保留率 ≥ 80%
    ghosts = DCT.extract_numbers(joined) - set(before_nums)
    # 允许素材里本来就有的数字（改写可能从素材补一个数字回来）
    from_case = set(MS_allowed(case))
    ghosts = ghosts - from_case
    if ghosts:
        return None, {"deai": "skip", "reason": "去AI味改写了数字：%s"
                      % sorted(ghosts)[:5]}
    after_nums = DCT.extract_numbers(joined)
    if before_nums and len(after_nums) < len(before_nums) * 0.8:
        return None, {"deai": "skip", "reason": "数字保留率不足 %d/%d"
                      % (len(after_nums), len(before_nums))}
    # ③ 厚度守卫：删套话后仍须够厚
    n = GM.body_char_count(assemble_for_count(platform, new))
    if n < min_chars:
        return None, {"deai": "skip", "reason": "去AI味后正文仅 %d 字 <%d" % (n, min_chars)}
    # ④ 调性体检：改写后成稿过平台硬禁忌（tone_issues 单一源）。
    #    采用「只拦新增」：改写引入了原文没有的调性问题才回退；原文自带的
    #    问题不归去AI味背锅（发布侧 publish_guard 另有闸）。
    title = GM.make_title(case, money=True, platform=platform)
    tone_before = TONE.tone_issues(platform, title,
                                   assemble_for_count(platform, bodies, title))
    tone_after = TONE.tone_issues(platform, title,
                                  assemble_for_count(platform, new, title))
    new_issues = [x for x in tone_after if x not in tone_before]
    if new_issues:
        return None, {"deai": "skip", "reason": "调性体检不通过（新增）：%s"
                      % "、".join(new_issues),
                      "tone_before": tone_before, "tone_after": tone_after}
    after = ai_smell(joined)
    return new, {"deai": "ok", "smell_before": before, "smell_after": after,
                 "tone_before": tone_before, "tone_after": tone_after}


def MS_allowed(case):
    """case 里出现过的数字集合（数字守卫用，与 gen_thick.check_numbers 同源）。"""
    import json
    return DCT.extract_numbers(json.dumps(case, ensure_ascii=False, default=str))


def assemble_for_count(platform, bodies, title="t"):
    """拼一个带标题/小标题的最小 markdown，用于数字数与调性体检。"""
    pr = TONE.profile(platform)
    lines = ["# %s" % title, ""]
    for (h, _k), b in zip(pr["sections"], bodies):
        lines += ["## %s" % re.sub(r"\{.*?\}", "", h).strip(), "", b, ""]
    return "\n".join(lines)


if __name__ == "__main__":
    # 冒烟：python -X utf8 scripts/de_ai.py
    import json
    demo = ["具体的工程取舍与边界条件。" * 30 for _ in range(4)]
    new, info = de_ai("cnblogs", {}, demo)
    print(json.dumps(info, ensure_ascii=False))
