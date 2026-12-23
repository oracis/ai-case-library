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

# 🚨 2026-12-18 写稿提速（huashu-flash）：单次扩写直接写成定稿，把「去 AI 味」
#    约束合并进第一次调用。旧链路每平台固定 2 次串行 LLM（扩写 + de_ai 去味），
#    实测 249s/5 平台；合并后每平台 1 次调用（仅当确定性套话扫描命中时才补调
#    de_ai 兜底），配合平台并行目标 10 倍。SYSTEM（旧）保持原样供
#    CASE_LIB_GEN_FAST=0 回退；SYSTEM_FAST 的尺寸/去味规则与 de_ai 单一源一致。
SYSTEM_FAST = """你是中文商业案例专栏作者。根据【素材】写成 4 节长文，每节 700-800 个汉字，内容具体、有事实有判断。
只用【素材】里的事实与数字，素材没提的写「未公开」；不写数据来源、快照或时点说明，不写套话空话。
只输出一个 JSON 对象：{"bodies":["第1节正文","第2节正文","第3节正文","第4节正文"]}，不要解释、不要代码块、不要先列提纲。"""


def fast_mode():
    """写稿单次调用模式开关：默认开；`CASE_LIB_GEN_FAST=0` 回退旧两次调用链路。"""
    return os.environ.get("CASE_LIB_GEN_FAST", "1").strip() != "0"


# 按节并行模式（默认 fast 路径，2026-12-18 huashu-flash 提速）：
# 实测整篇 4 节一次调用输出长度不稳（1100~4700 字，单次 10~94s），
# 改成每节 1 次短调用、20 路并发：总墙钟 25s 左右、5 平台全过、字数 2400~3000。
SECTION_SYSTEM = (
    "你是中文商业案例专栏作者。根据素材写文章的指定一节，每节 600-700 个汉字，"
    "内容具体、有事实有判断。只用素材里的事实与数字，素材没提的写「未公开」；"
    "不写数据来源、快照或时点说明。不写套话空话（前景广阔、增长迅猛、赋能、一站式、"
    "颠覆、有机增长、底层逻辑、值得注意的是、总的来说、综上所述、由此可见）。"
    "只输出一个 JSON 对象：{\"body\":\"这一节的正文\"}，不要解释、不要代码块。"
)
MIN_SECTION = 150           # 单节低于此字数视为废节重试；末次≥80 先收下交总闸兜底
SECTION_MAX_ATTEMPTS = 2    # 单节最多试 2 次（只重试坏节，不整篇重来）
SECTION_WORKERS = 4         # 单平台内并行节数
# 单节 600~700 字正常只耗 350~560 completion tokens（实测 1007 字=556 token）。
# 2026-12-18 实测 Sage-A1.5 偶发空白洪泛退化，原 3000 上限会让一次空转烧 45~52s；
# 降到 1500 仍留 2 倍余量，退化时白烧时间减半（配合 ai_verify 退化不加预算重试）。
SECTION_MAX_TOKENS = 1500


def _clean_section(text):
    t = (text or "").strip()
    t = re.sub(r"^```(?:json|markdown|md)?\s*", "", t)
    t = re.sub(r"\s*```$", "", t).strip()
    if not t:
        return ""
    if t[0] in "{[":
        return ""                        # 疑似坏 JSON，别把结构塞进正文
    lines = t.splitlines()
    while lines and re.match(r"^\s*#{1,6}\s*", lines[0]):
        lines.pop(0)
    return "\n".join(lines).strip()


def _parse_section(raw):
    """解析单节返回：兼容 {"body"} / {"content"} / {"bodies":[..]} / 裸 markdown。"""
    obj = _json_obj(raw)
    if isinstance(obj, dict):
        for k in ("body", "content", "text", "正文", "section"):
            v = obj.get(k)
            if isinstance(v, str) and v.strip():
                return _clean_section(v)
        b = obj.get("bodies")
        if isinstance(b, list):
            for x in b:
                if str(x or "").strip():
                    return _clean_section(str(x))
        s = obj.get("sections")
        if isinstance(s, list) and s:
            x = s[0]
            if isinstance(x, dict):
                x = x.get("content") or x.get("body") or x.get("text") or ""
            return _clean_section(str(x or ""))
    elif isinstance(obj, str) and obj.strip():
        return _clean_section(obj)
    if isinstance(raw, str) and raw.strip():
        return _clean_section(raw)
    return ""


def _safe_scrub(text):
    """meta_scrub 单一源 + 写盘前破损守卫（2026-12-23）：改写引入残句则回退原文。

    返回 (new_text, hits, reason)。与 publish_one._scrub_pack_before_publish /
    meta_scrub.scrub_file 同口径：`hits=0` 且 `reason` 非空表示被守卫拦下，
    原文原样保留，绝不把「（。」「TrustMRR 的，」这类病句带进成稿。
    """
    import meta_scrub as MS
    new, hits = MS.scrub(text)
    if not hits:
        return text, 0, ""
    safe, reason = MS.scrub_result_safe(text, new)
    if not safe:
        return text, 0, reason
    return new, hits, ""


def section_prompt(platform, case, headings, idx, attempt=1, prev_n=0,
                   bad_nums=None, bad_words=None):
    heads = "\n".join("%d. %s" % (i + 1, h) for i, h in enumerate(headings))
    p = ("【素材】\n%s\n\n【全文四节标题】\n%s\n\n现在只写第 %d 节：%s\n"
         "要求：600-700 个汉字，4-5 个自然段；直接写正文，不要重复小标题。"
         % (source_text(case), heads, idx + 1, headings[idx]))
    if attempt > 1 and bad_nums:
        p += ("\n⚠ 上一节出现了素材里没有的数字：%s。这次删掉这些数字，只用【素材】里"
              "原样出现的数字字符串，不做除法、换算、估算。"
              % ", ".join("%g" % g for g in bad_nums[:6]))
    elif attempt > 1 and bad_words:
        p += ("\n⚠ 上一节出现了禁用词：%s。这次不要用这些词，直接陈述事实。"
              % "、".join(bad_words[:4]))
    elif attempt > 1:
        p += ("\n⚠ 上一节只有 %d 字，太短。这次写满 650 个汉字以上（4-5 段），"
              "用具体事实和机制解释展开，不要重复。" % prev_n)
    return p


def _gen_one_section(platform, case, headings, idx, fn, force_short=0):
    """生成单节：解析→scrub→硬红线→数字守卫→字数下限→套话检查，坏则只重试本节。"""
    import gen_platform_md as GM
    calls = 0
    prev_n = force_short or 0
    bad_nums = None
    bad_words = None
    last_err = "格式不符"
    for attempt in range(1, SECTION_MAX_ATTEMPTS + 1):
        pa = attempt + 1 if (force_short and attempt == 1) else attempt
        prompt = section_prompt(platform, case, headings, idx, pa, prev_n,
                                bad_nums, bad_words)
        try:
            calls += 1
            raw = fn([{"role": "system", "content": SECTION_SYSTEM},
                      {"role": "user", "content": prompt}],
                     temperature=0.4, max_tokens=SECTION_MAX_TOKENS)
        except Exception as e:
            return None, {"error": "LLM 调用失败：%s" % e, "calls": calls}
        body = _parse_section(raw)
        if not body:
            last_err = "格式不符"
            prev_n, bad_nums, bad_words = 0, None, None
            continue
        body = _scrub(body)
        body, _h, _sr = _safe_scrub(body)
        ghosts = check_numbers(body, case)
        if ghosts:
            last_err = "出现素材里没有的数字"
            prev_n = GM.body_char_count("## h\n" + body)
            bad_nums, bad_words = ghosts, None
            continue
        n = GM.body_char_count("## h\n" + body)
        if n < MIN_SECTION:
            if attempt < SECTION_MAX_ATTEMPTS or n < 80:
                last_err = "仅 %d 字" % n
                prev_n, bad_nums, bad_words = n, None, None
                continue
            # 末次仍偏短但 >=80 字：先收下，整篇厚度闸与补写轮兜底
        words = needs_deai(body)
        if words and attempt < SECTION_MAX_ATTEMPTS:
            last_err = "套话"
            prev_n, bad_nums, bad_words = n, None, words
            continue
        return body, {"calls": calls, "words": words}
    return None, {"error": last_err, "calls": calls}


def _expand_sections(platform, case, headings, fn):
    """按节并行扩写（fast 默认路径）。返回 (md, info)。"""
    import gen_platform_md as GM
    from concurrent.futures import ThreadPoolExecutor
    n_sec = len(headings)
    bodies = [None] * n_sec
    infos = [None] * n_sec
    total_calls = 0

    def run_round(targets, force=False):
        nonlocal total_calls
        def job(i):
            fs = (GM.body_char_count("## h\n" + bodies[i])
                  if (force and bodies[i]) else 0)
            return _gen_one_section(platform, case, headings, i, fn, force_short=fs)
        with ThreadPoolExecutor(max_workers=min(SECTION_WORKERS, len(targets))) as ex:
            futs = {i: ex.submit(job, i) for i in targets}
            for i, fu in futs.items():
                b, inf = fu.result()
                total_calls += (inf or {}).get("calls", 0)
                if b is not None:
                    bodies[i] = b
                infos[i] = inf
        return targets

    def failed():
        for i in range(n_sec):
            if bodies[i] is None:
                inf = infos[i] or {}
                return i, inf.get("error", "失败")
        return None

    run_round(list(range(n_sec)))
    bad = failed()
    if bad:
        i, err = bad
        return None, {"error": "第 %d 节扩写失败：%s" % (i + 1, err), "calls": total_calls}
    md = assemble(platform, case, bodies)
    md, scrub_hits, _sr = _safe_scrub(md)
    n = GM.body_char_count(md)
    if n < GM.MIN_THICK_CHARS:
        # 挑出偏短的节，只重写这些节一次（仍并行），凑不够就如实失败
        short = [i for i in range(n_sec)
                 if GM.body_char_count("## h\n" + bodies[i]) < 480]
        if short:
            run_round(short, force=True)
            bad = failed()
            if bad:
                i, err = bad
                return None, {"error": "第 %d 节补写失败：%s" % (i + 1, err),
                              "calls": total_calls}
            md = assemble(platform, case, bodies)
            md, h2, _sr = _safe_scrub(md)
            scrub_hits += h2
            n = GM.body_char_count(md)
    if n < GM.MIN_THICK_CHARS:
        return None, {"error": "扩写后正文仅 %d 字 < %d" % (n, GM.MIN_THICK_CHARS),
                      "attempt": 1, "chars": n, "calls": total_calls}
    # 去 AI 味：按节扩写已带禁用词约束；个别节仍残留时整体走 de_ai 兜底（罕见）。
    joined = "\n".join(bodies)
    words = needs_deai(joined)
    deai_info = {"deai": "skip", "reason": "按节扩写已含去AI味约束，无套话命中"}
    if words:
        try:
            import de_ai as DA
            total_calls += 1
            new_bodies, deai_info = DA.de_ai(platform, case, bodies, llm=fn,
                                             min_chars=GM.MIN_THICK_CHARS)
            if new_bodies:
                md_c = assemble(platform, case, new_bodies)
                if GM.body_char_count(md_c) >= GM.MIN_THICK_CHARS:
                    bodies = new_bodies
                    md = md_c
                    md, h2, _sr = _safe_scrub(md)
                    scrub_hits += h2
                    n = GM.body_char_count(md)
        except Exception as e:
            deai_info = {"deai": "skip", "reason": "模块异常：%s" % e}
    issues, _cmt = tone_report(platform, case, md)
    md = GM.ensure_tone_comments(platform, case, md)
    ep = A.last_endpoint() if hasattr(A, "last_endpoint") else dict(A.LAST_ENDPOINT)
    return md, {"ok": True, "chars": n, "attempt": 1, "scrubbed": scrub_hits,
                "deai": deai_info.get("deai", "skip"),
                "deai_reason": deai_info.get("reason", ""),
                "tone_issues": issues, "calls": total_calls, "fast": True,
                "endpoint": ep}


# fast 模式是否需要补调 de_ai 的触发词：只用明确套话/营销词，剔除
# 「这就是」「换句话说」这类正常中文连接表达（否则每篇都会命中、又变回两次调用）。
# 与 de_ai.AI_PHRASES 同源（复用 DCT.BAN_PHRASES），仅收窄触发面。
_DEAI_TRIGGERS = tuple(DCT.BAN_PHRASES) + (
    "值得注意的是", "显而易见", "总的来说", "综上所述", "总而言之",
    "不难看出", "由此可见", "这告诉我们", "深度拆解", "保姆级",
    "抓手", "闭环思维", "底层逻辑",
)


def needs_deai(text):
    """fast 模式：正文是否命中需要二次去AI味的套话（确定性）。"""
    return [p for p in _DEAI_TRIGGERS if p in (text or "")]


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


def user_prompt(platform, case, headings, thin_body, attempt, prev_n, fast=False,
                bad_nums=None):
    pr = TONE.profile(platform)
    secs = "\n".join("%d. %s" % (i + 1, h) for i, h in enumerate(headings))
    extra = ""
    if attempt > 1 and bad_nums:
        extra = ("\n⚠ 上一次扩写出现了素材里没有的数字：%s。这次一律删掉这些数字，"
                 "只能用【素材】里原样出现的数字字符串；不做除法、换算、估算、"
                 "倍数或比例，不确定就写「未公开」。" % ", ".join("%g" % g for g in bad_nums[:8]))
    elif attempt > 1:
        if fast:
            extra = ("\n⚠ 上一次扩写不合格（正文字数不足或格式不对）。这次每节写 "
                     "650-760 个汉字（四节合计 2600-3000 字），写具体事实和机制解释，"
                     "不要先列提纲，严格只输出一个合法 JSON 对象（bodies 数组恰好 4 项）。")
        else:
            extra = ("\n⚠ 上一次扩写正文只有 %d 字，不够厚。这次每个 section 写满 "
                     "600 字以上，用更多具体事实和机制解释，不要重复同一句话。" % prev_n)
    if fast:
        # 精简指令：实测长规则清单/平台文风/骨架会把输出压到每节 250-350 字；
        # 极简提示词单次可出 2400-3300 字。调性由 assemble 的平台模板承担。
        return (
            "【素材】\n%s\n\n【各节标题】\n%s\n\n"
            "四个小标题依次为：%s。直接写正文，每节 700-800 个汉字，"
            "四节合计不少于 2800 字。%s"
            % (source_text(case), secs, "、".join(headings), extra)
        )
    fast_rule = ""
    return (
        "【平台】%s（%s）\n"
        "【文风】%s\n"
        "【素材】\n%s\n\n"
        "【各节标题（bodies 必须按此顺序、此长度）】\n%s\n%s\n"
        "【纯数据骨架（仅作结构参考，不要照抄它，要写厚）】\n%s\n%s"
        % (platform, pr.get("label", platform), pr.get("voice", ""),
           source_text(case), secs, fast_rule, thin_body[:800], extra)
    )


def _json_obj(raw):
    try:
        return A.extract_json(raw)
    except Exception:
        pass
    txt = re.sub(r"```(?:json)?", "", raw or "")
    s, e = txt.find("{"), txt.rfind("}")
    if s >= 0 and e > s:
        try:
            return json.loads(txt[s:e + 1], strict=False)
        except Exception:
            return None
    return None


def _flatten_text(raw):
    """把模型返回的任何外壳（JSON / arguments.content / sections）摊成纯文本。"""
    parts = [raw or ""]
    obj = _json_obj(raw)
    if obj is not None:
        stack = [obj]
        while stack:
            o = stack.pop()
            if isinstance(o, str):
                parts.append(o)
            elif isinstance(o, dict):
                stack.extend(o.values())
            elif isinstance(o, list):
                stack.extend(o)
    return "\n".join(p for p in parts if p)


def _split_markdown(text, headings):
    """按给定的各节标题把 markdown/纯文本切成 n 节正文；缺节返回 None。"""
    lines = (text or "").splitlines()
    hs = [re.sub(r"^\s*#+\s*", "", h).strip() for h in headings]
    hits = []
    for i, ln in enumerate(lines):
        s = re.sub(r"^\s*#+\s*", "", ln).strip().strip("*").strip().strip('"').strip(",")
        for j, h in enumerate(hs):
            if h and (s == h or (s.endswith(h) and len(s) <= len(h) + 8)):
                hits.append((i, j))
                break
    seen = {}
    for k, (i, j) in enumerate(hits):
        end = hits[k + 1][0] if k + 1 < len(hits) else len(lines)
        body = "\n".join(lines[i + 1:end]).strip()
        if j not in seen or len(body) > len(seen[j]):
            seen[j] = body
    bodies = [seen.get(j, "").strip() for j in range(len(headings))]
    if any(not b for b in bodies):
        return None
    return bodies


def _parse_bodies(raw, n_sections, headings=None):
    """解析各节正文。模型实测会漂格式，按「越结构化越先试」容错：
    1) {"bodies":[...]}（契约格式，单测/主路径）
    2) {"sections":[{"heading":..,"content":..}, ...]} / 列表 / 多一层 arguments.content
    3) markdown：正文里带 `## 标题`（或纯文本标题行）按标题切
    只有缺节/空节才返回 None（交给上层重试）。
    """
    obj = _json_obj(raw)
    cand = None
    if isinstance(obj, dict):
        if isinstance(obj.get("bodies"), list):
            cand = obj["bodies"]
        elif isinstance(obj.get("sections"), list):
            cand = obj["sections"]
    elif isinstance(obj, list):
        cand = obj
    if isinstance(cand, list):
        bodies = []
        for x in cand:
            if isinstance(x, dict):
                x = (x.get("content") or x.get("body") or x.get("text")
                     or x.get("正文") or "")
                if isinstance(x, list):
                    x = "\n\n".join(str(p) for p in x)
            bodies.append(str(x or "").strip())
        # 模型偶尔把最后一节拆成「正文 + 一小段尾巴」多出 1-2 个短元素，合回末节
        if (len(bodies) > n_sections
                and all(len(b) < 300 for b in bodies[n_sections:])):
            bodies = bodies[:n_sections - 1] + [
                "\n\n".join(x for x in bodies[n_sections - 1:] if x)]
        if len(bodies) == n_sections and not any(not b for b in bodies):
            return bodies
    if headings:
        return _split_markdown(_flatten_text(raw), headings)
    return None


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
    默认 fast_mode()：单次扩写已含去 AI 味约束，仅当确定性套话扫描命中时才补调
    de_ai；`CASE_LIB_GEN_FAST=0` 走旧的固定两次调用链路（A/B 与回滚用）。
    """
    import gen_platform_md as GM
    fn = llm or A.llm
    pr = TONE.profile(platform)
    headings = [re.sub(r"\{.*?\}", "", h).strip() for h, _ in pr["sections"]]
    thin_body = re.sub(r"^\s*#{1,6}\s+.*$", "", thin_md or "", flags=re.M)
    if llm is None and fast_mode():
        # 默认生产路径：按节并行（20 路短调用）。注入 llm 的单测走下方整篇路径。
        return _expand_sections(platform, case, headings, fn)
    prev_n = 0
    prev_ghosts = []
    fast = fast_mode()
    sys_prompt = SYSTEM_FAST if fast else SYSTEM
    calls = 0
    for attempt in range(1, MAX_ATTEMPTS + 1):
        prompt = user_prompt(platform, case, headings, thin_body, attempt, prev_n,
                             fast=fast, bad_nums=prev_ghosts if fast else None)
        try:
            calls += 1
            raw = fn([{"role": "system", "content": sys_prompt},
                      {"role": "user", "content": prompt}],
                     temperature=0.3 if fast else 0.35, max_tokens=9000)
        except Exception as e:
            return None, {"error": "LLM 调用失败：%s" % e, "attempt": attempt,
                          "calls": calls}
        bodies = _parse_bodies(raw, len(headings), headings)
        if bodies is None:
            if fast and attempt < MAX_ATTEMPTS:
                prev_n = 0
                prev_ghosts = []
                continue
            return None, {"error": "LLM 输出格式不符（bodies 数量/内容不对）",
                          "attempt": attempt, "calls": calls}
        # ① 措辞 scrub（确定性，draft_case_text.SCRUB_RULES）
        bodies = [_scrub(b) for b in bodies]
        # ② 用户硬红线：碰见就改掉（单一源 meta_scrub.scrub），不是废稿重试。
        #    数字守卫（③）仍独立——编数字不能被"改措辞"掩盖，必须重试。
        scrubbed = []
        scrub_hits = 0
        for b in bodies:
            cb, h, _sr = _safe_scrub(b)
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
                              "attempt": attempt, "calls": calls}
            prev_n = GM.body_char_count(joined)
            prev_ghosts = ghosts
            continue
        # ④ 先验扩写字数（不够就重试，别浪费去AI味那次调用）
        md0 = assemble(platform, case, bodies)
        n0 = GM.body_char_count(md0)
        if n0 < GM.MIN_THICK_CHARS:
            prev_n = n0
            if attempt == MAX_ATTEMPTS:
                return None, {"error": "扩写后正文仅 %d 字 < %d" % (n0, GM.MIN_THICK_CHARS),
                              "attempt": attempt, "chars": n0, "calls": calls}
            continue
        # ⑤ 去 AI 味：fast 模式已合并进第一次 SYSTEM；只有确定性套话扫描
        #    （de_ai.ai_smell 单一源）真的命中时才补调第二次 LLM 兜底。
        deai_info = {}
        need_deai = True
        if fast:
            try:
                smell = needs_deai(joined)
            except Exception:
                smell = []
            need_deai = bool(smell)
            if not need_deai:
                deai_info = {"deai": "skip",
                             "reason": "单次扩写已含去AI味约束，无套话命中"}
        if need_deai:
            #    这是增强步骤——不能把已合格的厚稿搞没，所以 de_ai 返回 None 时用原 bodies。
            try:
                import de_ai as DA
                calls += 1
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
        md, h2, _sr = _safe_scrub(md)
        scrub_hits += h2
        n = GM.body_char_count(md)
        if n < GM.MIN_THICK_CHARS:                    # meta_scrub 删字后仍须够厚
            prev_n = n
            if attempt == MAX_ATTEMPTS:
                return None, {"error": "清洗后正文仅 %d 字 < %d" % (n, GM.MIN_THICK_CHARS),
                              "attempt": attempt, "chars": n, "calls": calls}
            continue
        # ⑦ 调性体检结果写进成稿：标题旁 + 文末各附一份 HTML 注释
        #    （走 GM.ensure_tone_comments 单一源，幂等复位，不重复）。
        #    仅写稿人可见，不污染正文、不影响字数/红线闸。
        issues, _cmt = tone_report(platform, case, md)
        md = GM.ensure_tone_comments(platform, case, md)
        ep = A.last_endpoint() if hasattr(A, "last_endpoint") else dict(A.LAST_ENDPOINT)
        return md, {"ok": True, "chars": n, "attempt": attempt,
                    "scrubbed": scrub_hits, "deai": deai_info.get("deai", "skip"),
                    "deai_reason": deai_info.get("reason", ""),
                    "tone_issues": issues, "calls": calls, "fast": fast,
                    "endpoint": ep}
    return None, {"error": "扩写未收敛", "attempt": MAX_ATTEMPTS, "calls": calls}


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
